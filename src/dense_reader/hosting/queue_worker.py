"""The cloud queue worker, deployed as the `dense-reader-dev-queue-worker` Lambda function.

A schedule starts a pass every five minutes. A pass prepares waiting sources one at
a time with the same code as `dense-reader process-queue` on the owner's computer
(`dense_reader.processing_queue`), and starts another only while enough of Lambda's
15 minutes remain. Decision 2026-12-08, “Move the processing queue into AWS, with
GPT-6 Luna writing narration policies”; design in docs/queue-without-the-computer.md.

What differs from the computer:

- PDFs are left for the computer, since the PDF converter is too large for this
  function, and so are sources too large for its disk or that repeatedly run out of
  time;
- a run that is nearly out of time stops before its next paid request, saves its
  working files under `work/<item id>/` in the content bucket, and continues in the
  next pass with the audio and policy it already has;
- working files are saved there after every source, for diagnosis. The bucket
  deletes them after 180 days. Lambda keeps `/tmp` between passes, so each pass
  starts by emptying its folder and each source's files are removed once saved;
- logs name item IDs, steps, and error types only, never a source's address.

Settings come from the stack: the owner's ID, and the invited readers whose
sources may be processed here (`READER_SUBS`, empty until the owner allows it).
Other readers' sources wait for the computer.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

import boto3

from ..bedrock_model import LUNA_MODEL, LUNA_PROVIDER
from ..models import SpikeDocument
from ..processing_queue import (
    WORK_PREFIX,
    NeedsComputer,
    OutOfTime,
    Pipeline,
    QueueSettings,
    copy_all,
    process_queue,
)
from ..spend_ledger import SpendLedger
from .api import submitter

# Seconds that must remain before each step. A 56-minute paper took 4 minutes 14
# seconds in all on the owner's computer, over a home connection.
NEXT_SOURCE_SECONDS = 600
STEP_SECONDS = {
    "speech": 150,  # to save this pass's audio, up to a few hundred MB
    "publishing": 300,  # to build section tracks and upload the bundle
}
MAX_PASSES = 4
# The four sources queued by 2026-12-28 used 3,700-7,400 bytes of disk per spoken character.
DISK_BYTES_PER_CHARACTER = 8_000


class CloudPipeline(Pipeline):
    """The queue's steps inside Lambda's limits."""

    def __init__(self, session, settings: QueueSettings, ledger: SpendLedger, *, content_bucket: str,
                 seconds_left: Callable[[], float]) -> None:
        super().__init__(session, settings, ledger, content_bucket=content_bucket)
        self.seconds_left = seconds_left

    def check_time(self, step: str) -> None:
        if self.seconds_left() < STEP_SECONDS[step]:
            raise OutOfTime(step)

    def capture(self, kind: str, url: str, root: Path) -> Path:
        if kind == "pdf":
            raise NeedsComputer("PDFs are prepared on the owner's computer")
        return super().capture(kind, url, root)

    def synthesize(self, document: SpikeDocument, run_dir: Path, max_cost_usd: float, queue_item_id: str) -> dict:
        characters = sum(len(unit.spoken_text) for unit in document.narration_units)
        if characters * DISK_BYTES_PER_CHARACTER > shutil.disk_usage(run_dir).free:
            raise NeedsComputer("This source is too long for the cloud worker; it waits for the owner's computer")
        return super().synthesize(document, run_dir, max_cost_usd, queue_item_id)

    def finish(self, item: dict, root: Path, *, published: bool) -> bool:
        """Save the working files, then free the disk for the next source."""
        try:
            names = files_to_save(root, published=published)
            s3, bucket = self.session.client("s3"), self._bucket()

            def save(name: str) -> None:
                s3.put_object(Bucket=bucket, Key=f"{WORK_PREFIX}{item['id']}/{name}", Body=(root / name).read_bytes())

            copy_all(save, names)
            return bool(names)
        finally:
            shutil.rmtree(root, ignore_errors=True)


def files_to_save(root: Path, *, published: bool) -> list[str]:
    """The working files worth keeping, relative to ``root``.

    Section tracks and gap files are rebuilt from the sentence audio, and a published
    source's audio and figures are in its bundle already.
    """
    names = []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if not path.is_file() or path.suffix == ".partial":
            continue
        if name.startswith(("prepared/audio/sections/", "prepared/audio/gap-")):
            continue
        if published and (path.suffix == ".wav" or name.startswith("prepared/images/")):
            continue
        names.append(name)
    return names


def allowed_readers() -> set[str]:
    """The readers whose sources this worker may process: the owner, and any the owner has allowed."""
    return {os.environ["OWNER_SUB"]} | {sub.strip() for sub in os.environ.get("READER_SUBS", "").split(",") if sub.strip()}


def handler(event: dict, context) -> dict:
    """One pass over the queue."""
    owner, readers = os.environ["OWNER_SUB"], allowed_readers()
    runs_dir = Path(tempfile.gettempdir()) / "dense-reader-queue"
    if runs_dir.exists():  # left by a pass that was cut off; failing to clear it must be visible
        shutil.rmtree(runs_dir)
    runs_dir.mkdir(parents=True)

    def seconds_left() -> float:
        return context.get_remaining_time_in_millis() / 1000

    session = boto3.Session()
    table = session.resource("dynamodb").Table(os.environ["STATE_TABLE"])
    settings = QueueSettings(runs_dir=runs_dir, model=LUNA_MODEL, policy_provider=LUNA_PROVIDER, owner_sub=owner,
                             max_passes=MAX_PASSES, log_sources=False)
    pipeline = CloudPipeline(session, settings, SpendLedger(table), content_bucket=os.environ["CONTENT_BUCKET"],
                             seconds_left=seconds_left)
    count = process_queue(
        table, pipeline, settings, worker=f"cloud-{context.aws_request_id}",
        may_start=lambda: seconds_left() > NEXT_SOURCE_SECONDS,
        skip=lambda item: bool(item.get("needs_computer")) or submitter(item, owner) not in readers,
    )
    return {"processed": count}
