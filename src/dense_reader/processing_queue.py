"""Process sources queued from the reader, on the owner's computer or in AWS.

The reader adds links to the queue through the API (`hosting/api.py`); this module
is the other half. ``dense-reader process-queue`` on the computer, or a pass of the
cloud worker (`hosting/queue_worker.py`), claims the oldest waiting source from any
reader. If another queued source already became a published document
with the same source, it shares that document at no cost. Otherwise it:

1. captures it: an arXiv paper's HTML version when arXiv has one, else its PDF; a
   PDF link as a PDF; anything else as a web page. Every fetch is limited to
   public addresses (`network_guard.py`), since the link may come from a reader
   other than the owner;
2. has an AI model write the narration policy (`policy_writer.py`), unless an
   earlier attempt already saved one for the same text;
3. prepares narration, asking once more for any readings the model missed;
4. estimates the Polly cost, adds what the source has already cost, and stops for the owner's approval above the
   per-document cap (and, for an invited reader, above their own allowance), or
   fails if the spend ledger's overall allowance would be exceeded;
5. synthesizes speech, builds section tracks, and publishes the document.

Each step is reported on the queue item, so the reader can show progress. A
failure is recorded with a short message; the working folder stays under
``runs/queue/<item id>/`` for diagnosis. The cloud worker has limited time and no PDF
converter, so it can also stop part way (``OutOfTime``) and continue in its next
pass, or leave a source for the computer (``NeedsComputer``). Decisions: “Queue
sources from the reader and process them on the owner's computer”, “Let invited
readers use the hosted reader, starting with one friend”, and “Move the processing
queue into AWS, with GPT-6 Luna writing narration policies”.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

import httpx

from .hosting.api import arxiv_id, published_match, read_catalog, submitter
from .models import SpikeDocument
from .network_guard import open_response, public_only
from .player import write_player
from .polly_document import plan_cost_usd, plan_polly_document, synthesize_polly_document
from .prepare_document import DocumentPolicy, SkipRange, fetch_figures, prepare_document
from .report import write_document
from .section_tracks import build_section_tracks
from .policy_writer import load_policy, request_digest
from .spend_ledger import AllowanceExceeded, SpendLedger

QUEUE_KEY = "QUEUE"
STALE_AFTER = timedelta(hours=2)
USER_AGENT = "dense-reader/0.1 (personal reading tool)"
MESSAGE_CHARACTERS = 300
WORK_PREFIX = "work/"  # the cloud worker's saved working files, in the content bucket
COPY_THREADS = 8


@dataclass
class QueueSettings:
    runs_dir: Path = Path("runs/queue")
    max_document_usd: float = 2.0
    voice: str = "Joanna"
    region: str = "us-west-2"
    model: str = "sonnet"
    policy_provider: str | None = None  # None: Claude, through the claude command on the computer
    # Invited readers (anyone but the owner): a per-document limit and a total,
    # counted from the estimates of their published sources (decision 2026-11-18).
    owner_sub: str = ""
    reader_max_document_usd: float = 2.0
    reader_allowance_usd: float = 5.0
    # How often a source may run out of time or be abandoned before it is left for
    # the computer; None where runs have no time limit.
    max_passes: int | None = None
    # Whether progress lines may name the source and show its errors, which can hold
    # its address. The cloud worker's logs keep to item IDs.
    log_sources: bool = True

    def is_owner(self, item: dict) -> bool:
        return submitter(item, self.owner_sub) == self.owner_sub


@dataclass
class NeedsApproval(Exception):
    estimate_usd: float
    cap_usd: float
    detail: dict = field(default_factory=dict)
    # Why: "cap" (above the per-document limit) or "allowance" (past a reader's total).
    reason: str = "cap"
    left_usd: float = 0.0


class QueueFailure(RuntimeError):
    pass


ALLOWANCE_USED_UP = "The owner's spending allowance is used up for now; ask the owner to raise it, then retry"


class LostClaim(QueueFailure):
    """Another worker took over this queue item."""


class NeedsComputer(Exception):
    """The cloud worker cannot prepare this source; it waits for the owner's computer."""


class OutOfTime(Exception):
    """This run must stop before its time limit; a later pass continues the source."""


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def _stored(value):
    """DynamoDB needs Decimal rather than float."""
    if isinstance(value, float):
        return Decimal(str(value))
    return value


def queue_items(table) -> list[dict]:
    items, start = [], None
    while True:
        page = table.query(
            ConsistentRead=True,
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={":pk": QUEUE_KEY, ":prefix": "ITEM#"},
            **({"ExclusiveStartKey": start} if start else {}),
        )
        items.extend(page.get("Items", []))
        start = page.get("LastEvaluatedKey")
        if not start:
            return sorted(items, key=lambda item: item["id"])


def _conditional_failed(error: Exception) -> bool:
    response = getattr(error, "response", None) or {}
    return response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def claim_next(table, worker: str, now: datetime | None = None, *,
               skip: Callable[[dict], bool] = lambda item: False) -> dict | None:
    """Mark the oldest waiting source as processing by ``worker``; None when nothing waits.

    A source left processing for longer than STALE_AFTER (a crashed run) can be
    claimed again. ``skip`` names sources this worker leaves to another.
    """
    now = now or _now()
    stale = _iso(now - STALE_AFTER)
    for item in queue_items(table):
        waiting = item["status"] == "queued"
        abandoned = item["status"] == "processing" and str(item.get("claimed_at", "")) < stale
        if not (waiting or abandoned) or skip(item):
            continue
        claimed = {**item, "status": "processing", "claimed_by": worker,
                   "claim_token": uuid.uuid4().hex, "claimed_at": _iso(now),
                   "updated_at": _iso(now), "message": "Starting"}
        if abandoned:
            claimed["passes"] = int(item.get("passes", 0)) + 1
        try:
            table.put_item(
                Item=claimed,
                ConditionExpression="#s = :queued OR (#s = :processing AND claimed_at < :stale)",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":queued": "queued", ":processing": "processing", ":stale": stale},
            )
        except Exception as error:  # noqa: BLE001 - boto3 raises ClientError subclasses
            if _conditional_failed(error):
                continue
            raise
        return claimed
    return None


def record(table, item: dict, **changes) -> dict:
    """Save progress on a claimed source; refused if another run has taken it over."""
    now = _iso(_now())
    updated = {**item, **{name: _stored(value) for name, value in changes.items()}, "updated_at": now}
    if updated["status"] == "processing":
        updated["claimed_at"] = now  # each progress write renews the stale-claim clock
    updated = {name: value for name, value in updated.items() if value is not None}
    try:
        table.put_item(
            Item=updated,
            ConditionExpression="#s = :processing AND claim_token = :token",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":processing": "processing", ":token": item["claim_token"]},
        )
    except Exception as error:  # noqa: BLE001 - boto3 raises ClientError subclasses
        if _conditional_failed(error):
            raise LostClaim(f"Queue claim for {item['id']} was taken over") from error
        raise
    return updated


def approve_item(table, item_id: str) -> dict:
    """The owner's approval of speech above a limit, given from the computer, for any reader's source."""
    key = {"pk": QUEUE_KEY, "sk": f"ITEM#{item_id}"}
    item = table.get_item(Key=key).get("Item")
    if not item:
        raise QueueFailure(f"No queued source has the ID {item_id}")
    if item["status"] != "needs_approval":
        raise QueueFailure(f"That source is {item['status']}, not waiting for approval")
    updated = {**item, "status": "queued", "approved_usd": item.get("estimate_usd"), "updated_at": _iso(_now())}
    updated = {name: value for name, value in updated.items() if value is not None and name != "message"}
    table.put_item(Item=updated, ConditionExpression="#s = :expected", ExpressionAttributeNames={"#s": "status"},
                   ExpressionAttributeValues={":expected": "needs_approval"})
    return updated


def _head(url: str) -> tuple[int, str]:
    try:
        with open_response("HEAD", url, headers={"User-Agent": USER_AGENT}, timeout=30) as (response, _):
            return response.status_code, response.headers.get("Content-Type", "")
    except (httpx.RequestError, ValueError):
        return 0, ""


def resolve_source(url: str, kind: str, *, head=_head) -> tuple[str, str]:
    """Return how to capture a queued source: ("html" or "pdf", address)."""
    paper = arxiv_id(url) if kind == "arxiv" else None
    if paper:
        html = f"https://arxiv.org/html/{paper}"
        status, _ = head(html)
        return ("html", html) if status == 200 else ("pdf", f"https://arxiv.org/pdf/{paper}")
    if kind == "pdf" or urlsplit(url).path.lower().endswith(".pdf"):
        return "pdf", url
    _, content_type = head(url)
    return ("pdf", url) if content_type.lower().startswith("application/pdf") else ("html", url)


def document_id_for(item: dict, title: str) -> str:
    paper = arxiv_id(item["url"]) if item.get("kind") == "arxiv" else None
    if paper:
        return "arxiv-" + re.sub(r"[^a-z0-9]+", "-", paper.lower()).strip("-")
    words = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48].strip("-") or "document"
    return f"{words}-{hashlib.sha256(item['url'].encode('utf-8')).hexdigest()[:6]}"


def policy_object(payload: dict) -> DocumentPolicy:
    return DocumentPolicy(
        skip=[SkipRange(item["start"], item.get("end"), item["announcement"]) for item in payload.get("skip", [])],
        on_demand=list(payload.get("on_demand", [])),
        readings=dict(payload.get("readings", {})),
        reading_author=str(payload.get("reading_author", "")),
    )


def _missing_readings(error: ValueError) -> tuple[list[str], list[str]]:
    text = str(error)
    marker = "add readings to the policy file: "
    if marker not in text:
        return [], []
    details = json.loads(text.split(marker, 1)[1])
    return list(details.get("fragments", [])), list(details.get("units", []))


def prepare_with_policy(document: SpikeDocument, policy: dict, write_policy, progress) -> tuple[SpikeDocument, dict]:
    """Prepare narration, asking the model once more for readings it missed."""
    for attempt in range(2):
        try:
            return prepare_document(document, document_policy=policy_object(policy))
        except ValueError as error:
            fragments, units = _missing_readings(error)
            if attempt == 0 and fragments:
                progress(f"Asking for {len(fragments)} more readings")
                extra, _ = write_policy(document, fragments=fragments, include_skip=False)
                policy["readings"].update(extra["readings"])
                continue
            if units and not fragments:
                raise QueueFailure(
                    f"{len(units)} sentences contain LaTeX commands outside math markers; "
                    "this source needs preparation by hand"
                ) from error
            raise
    raise AssertionError("unreachable")


def process_item(item: dict, pipeline, settings: QueueSettings, progress, *, ledger: SpendLedger,
                 reader_spent_usd: float = 0.0) -> dict:
    """Run one claimed source through the pipeline; return the changes for a published item.

    ``reader_spent_usd`` is what the submitting reader's published sources were
    estimated to cost; it only limits readers other than the owner.
    """
    root = settings.runs_dir / item["id"]
    progress("Capturing the source")
    capture_kind, capture_url = pipeline.resolve(item)
    source_dir = pipeline.capture(capture_kind, capture_url, root)
    document = pipeline.load(source_dir)
    if not document.narration_units:
        raise QueueFailure("No readable text was found in the source")
    document_id = document_id_for(item, document.title)
    document.slug = document_id  # names the document in the policy and the spend ledger

    def write_policy(document, **options):
        return pipeline.write_policy(document, queue_item_id=item["id"], **options)

    # A retry of the same text reuses the policy it already paid for, which also keeps
    # the spoken text, and so the audio already paid for, unchanged.
    digest = request_digest(document, model=settings.model, provider=settings.policy_provider)
    policy, policy_report = load_policy(root / "policy.json", digest), {"reused": True}
    if policy is None:
        progress("Writing the narration policy")
        policy, policy_report = write_policy(document)
        policy["request_sha256"] = digest
    prepared, report = prepare_with_policy(document, policy, write_policy, progress)
    prepared.slug = document_id
    prepared_dir = root / "prepared"
    prepared_dir.mkdir(parents=True, exist_ok=True)
    (root / "policy.json").write_text(json.dumps(policy, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    report["figures_copied"] = fetch_figures(prepared, prepared_dir)
    report["policy"] = policy_report
    write_document(prepared, prepared_dir)
    (prepared_dir / "preparation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")

    characters, remaining_cost, cached_cost = pipeline.estimate(prepared, prepared_dir)
    # Older queue runs have untagged ledger entries. Adopt their existing cache
    # once, before the first tagged request, even when synthesis later fails.
    legacy_cost = float(item.get("legacy_cached_usd", cached_cost))
    incurred = round(legacy_cost + ledger.item_spent_usd(item["id"]), 6)
    cost = round(incurred + remaining_cost, 6)
    owner = settings.is_owner(item)
    limit = settings.max_document_usd if owner else settings.reader_max_document_usd
    approved = float(item.get("approved_usd") or 0)
    if cost > approved:  # the owner's approval covers both limits
        if cost > limit:
            raise NeedsApproval(cost, limit, {"characters": characters})
        left = round(settings.reader_allowance_usd - reader_spent_usd, 6)
        if not owner and cost > left:
            raise NeedsApproval(cost, limit, {"characters": characters}, reason="allowance", left_usd=max(left, 0.0))
    cap = max(limit, approved)
    spent, allowance = ledger.balance()
    if round(spent + remaining_cost, 6) > allowance:
        if not owner:
            raise QueueFailure(ALLOWANCE_USED_UP)
        raise QueueFailure(
            f"Speech would cost about ${remaining_cost:.2f}, but only ${max(allowance - spent, 0):.2f} of the "
            f"${allowance:.2f} spend allowance is left; raise it with `dense-reader ledger allowance`, then retry"
        )
    progress(f"Synthesizing speech, about ${remaining_cost:.2f}", legacy_cached_usd=legacy_cost)
    manifest = pipeline.synthesize(prepared, prepared_dir, max(0, round(cap - incurred, 6)), item["id"])
    pipeline.check_time("publishing")
    tracks = build_section_tracks(manifest, prepared_dir)
    write_player(prepared, manifest, prepared_dir, section_tracks=tracks)

    progress("Publishing")
    pipeline.publish(prepared_dir, document_id, item["id"])
    minutes = round(float(manifest.get("total_duration_seconds", 0)) / 60)
    return {
        "status": "published",
        "title": prepared.title,
        "document_id": document_id,
        "estimate_usd": cost,
        "message": f"Ready: about {minutes} minutes; speech cost about ${cost:.2f}",
    }


def _short(error: Exception) -> str:
    text = " ".join(str(error).split()) or type(error).__name__
    return text if len(text) <= MESSAGE_CHARACTERS else text[: MESSAGE_CHARACTERS - 1] + "…"


def _approval_message(wait: NeedsApproval, item: dict, settings: QueueSettings) -> str:
    cost = f"Speech would cost about ${wait.estimate_usd:.2f}"
    if wait.reason == "allowance":
        return (f"{cost}, but only ${wait.left_usd:.2f} of your ${settings.reader_allowance_usd:.2f} "
                "speech allowance is left; the owner can approve it")
    if settings.is_owner(item):
        return f"{cost}, above the ${wait.cap_usd:.2f} per-document cap; approve to continue"
    return f"{cost}, above your ${wait.cap_usd:.2f} per-document limit; the owner can approve it"


def reader_spent_usd(items: list[dict], reader: str, owner: str) -> float:
    """Estimated speech cost of a reader's published sources, not counting shared ones."""
    return sum(float(item.get("prior_speech_usd" if item.get("reused_from") else "estimate_usd") or 0)
               for item in items if submitter(item, owner) == reader and item["status"] == "published")


def process_queue(table, pipeline, settings: QueueSettings, *, worker: str, once: bool = False, log=print,
                  may_start: Callable[[], bool] = lambda: True,
                  skip: Callable[[dict], bool] = lambda item: False) -> int:
    """Process waiting sources until none are left (or one, with ``once``); return how many.

    ``may_start`` is asked before each source, so a run with a time limit can stop.
    """
    processed = 0
    ledger = SpendLedger(table)  # the spend ledger shares the queue's table and partition
    while may_start():
        item = claim_next(table, worker, skip=skip)
        if item is None:
            break
        log(f"Processing {item['url'] if settings.log_sources else item['id']}")
        current = item
        root = settings.runs_dir / item["id"]
        began = False

        def progress(message: str, **changes) -> None:
            nonlocal current
            current = record(table, current, message=message, **changes)
            log(f"  {message}")

        try:
            items = queue_items(table)
            changes = published_match(current["url"], items, pipeline.published_documents(), current_id=current["id"])
            if changes is None:
                passes = int(current.get("passes", 0))
                if settings.max_passes is not None and passes >= settings.max_passes:
                    raise NeedsComputer("This source takes too long to prepare in the cloud; "
                                        "it waits for the owner's computer")
                pipeline.begin(current, root)
                began = True
                spent = reader_spent_usd(items, submitter(current, settings.owner_sub), settings.owner_sub)
                # The link may come from someone other than the owner: fetch only public addresses.
                with public_only():
                    changes = process_item(current, pipeline, settings, progress, ledger=ledger,
                                           reader_spent_usd=spent)
            else:
                # Another publication may have appeared after this item's first paid attempt.
                prior = round(float(current.get("legacy_cached_usd", 0)) + ledger.item_spent_usd(current["id"]), 6)
                changes["estimate_usd"] = prior or None
                if prior:
                    changes["prior_speech_usd"] = prior
                    changes["message"] += f"; an earlier attempt used about ${prior:.2f}"
        except LostClaim:
            log("  Claim was taken over; leaving the item to the new worker")
            if once:
                return processed
            continue
        except NeedsApproval as wait:
            changes = {"status": "needs_approval", "estimate_usd": wait.estimate_usd,
                       "message": _approval_message(wait, current, settings)}
        except NeedsComputer as reason:
            changes = {"status": "queued", "needs_computer": True, "message": str(reason)}
        except OutOfTime:
            changes = {"status": "queued", "passes": int(current.get("passes", 0)) + 1,
                       "message": "Partly prepared; it continues shortly"}
        except AllowanceExceeded as error:
            changes = {"status": "failed", "message": ALLOWANCE_USED_UP if not settings.is_owner(current) else
                       f"{_short(error)}; raise it with `dense-reader ledger allowance`, then retry"}
        except Exception as error:  # noqa: BLE001 - every failure is reported on the item
            changes = {"status": "failed", "message": _short(error)}
            if not settings.log_sources:
                log(f"  {type(error).__name__}")
        if began:
            try:
                if pipeline.finish(current, root, published=changes["status"] == "published"):
                    changes["work_saved"] = True
            except Exception as error:  # noqa: BLE001 - the source's own result matters more
                log(f"  Working files were not saved: {type(error).__name__}")
        try:
            current = record(table, current, **changes)
        except LostClaim:
            log("  Claim was taken over before the result could be saved")
            if once:
                return processed
            continue
        log(f"  {current['status']}" + (f": {current.get('message', '')}" if settings.log_sources else ""))
        processed += 1
        if once:
            break
    return processed


def copy_all(copy: Callable[[str], None], names: list[str]) -> None:
    """Copy files a few at a time; the first failure is raised."""
    with ThreadPoolExecutor(COPY_THREADS) as pool:
        for _ in pool.map(copy, names):
            pass


class Pipeline:
    """The real steps, using the AWS session of the builder role or the cloud worker."""

    def __init__(self, session, settings: QueueSettings, ledger: SpendLedger, *,
                 content_bucket: str | None = None) -> None:
        self.session = session
        self.ledger = ledger
        self.settings = settings
        self._content_bucket = content_bucket

    def begin(self, item: dict, root: Path) -> None:
        """Bring back the working files a cloud pass saved for this source, if there are any."""
        if not item.get("work_saved"):
            return
        s3, bucket, prefix = self.session.client("s3"), self._bucket(), f"{WORK_PREFIX}{item['id']}/"
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
        names = [entry["Key"][len(prefix):] for page in pages for entry in page.get("Contents", [])]

        # Checked by name: on Windows, resolving a path while another thread creates its
        # folders can briefly give a different answer.
        if any(".." in PurePosixPath(name).parts or PurePosixPath(name).is_absolute() or PureWindowsPath(name).anchor
               or "\\" in name for name in names):
            raise QueueFailure("A saved working file has an unsafe name")

        def fetch(name: str) -> None:
            target = root / name
            if target.exists():
                return
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".partial")
            partial.write_bytes(s3.get_object(Bucket=bucket, Key=prefix + name)["Body"].read())
            partial.replace(target)

        copy_all(fetch, names)

    def finish(self, item: dict, root: Path, *, published: bool) -> bool:
        """Called once a source is done with, for now; whether its working files were saved elsewhere."""
        return False  # on the computer they stay in the runs folder

    def check_time(self, step: str) -> None:
        """Raise ``OutOfTime`` if too little time is left for ``step``; the computer has no limit."""

    def resolve(self, item: dict) -> tuple[str, str]:
        return resolve_source(item["url"], item.get("kind", "web"))

    def capture(self, kind: str, url: str, root: Path) -> Path:
        if kind == "pdf":
            from .cli import ingest_pdf  # brings in Docling, which only the computer has

            return ingest_pdf(url, "source", root)
        from .html_ingest import ingest_html

        return ingest_html(url, "source", root)

    def load(self, run_dir: Path) -> SpikeDocument:
        return SpikeDocument.from_dict(json.loads((run_dir / "document.spike.json").read_text(encoding="utf-8")))

    def write_policy(self, document: SpikeDocument, *, queue_item_id: str, fragments=None, include_skip: bool = True):
        from .policy_writer import ask_claude, write_policy

        ask = ask_claude
        if self.settings.policy_provider is not None:
            from .bedrock_model import BedrockAsk, bedrock_client

            ask = BedrockAsk(bedrock_client(self.session), self.ledger, document=document.slug,
                             queue_item_id=queue_item_id)
        return write_policy(document, model=self.settings.model, provider=self.settings.policy_provider,
                            fragments=fragments, include_skip=include_skip, ask=ask)

    def estimate(self, document: SpikeDocument, run_dir: Path) -> tuple[int, float, float]:
        plan = plan_polly_document(document, run_dir, region=self.settings.region, voice=self.settings.voice)
        characters, remaining = plan_cost_usd(plan)
        _, cached = plan_cost_usd(plan, cached=True)
        return characters, remaining, cached

    def synthesize(self, document: SpikeDocument, run_dir: Path, max_cost_usd: float, queue_item_id: str) -> dict:
        return synthesize_polly_document(
            document, run_dir, client=self.session.client("polly"), region=self.settings.region,
            voice=self.settings.voice, max_cost_usd=max_cost_usd, ledger=self.ledger, queue_item_id=queue_item_id,
            before_request=lambda: self.check_time("speech"),
        )

    def _bucket(self) -> str:
        from .hosting.deploy import stack_outputs

        if self._content_bucket is None:
            self._content_bucket = stack_outputs(self.session.client("cloudformation"))["ContentBucket"]
        return self._content_bucket

    def published_documents(self) -> dict[str, dict]:
        """The library catalog's documents by ID."""
        return read_catalog(self.session.client("s3"), self._bucket(), with_sources=True)

    def publish(self, run_dir: Path, document_id: str, queue_item_id: str) -> dict:
        from .hosting.bundle import build_bundle, publish_bundle

        bundle, files = build_bundle(run_dir, document_id)
        return publish_bundle(self.session.client("s3"), self._bucket(), bundle, files, queue_item_id=queue_item_id)
