"""Process sources queued from the reader, on the owner's computer.

The reader adds links to the queue through the API (`hosting/api.py`); this module
is the other half. ``dense-reader process-queue`` claims the oldest waiting source
from any reader. If another queued source already became a published document
with the same source, it shares that document at no cost. Otherwise it:

1. captures it: an arXiv paper's HTML version when arXiv has one, else its PDF; a
   PDF link as a PDF; anything else as a web page. Every fetch is limited to
   public addresses (`network_guard.py`), since the link may come from a reader
   other than the owner;
2. has Claude write the narration policy (`policy_writer.py`);
3. prepares narration, asking once more for any readings Claude missed;
4. estimates the Polly cost, and stops for the owner's approval above the
   per-document cap (and, for an invited reader, above their own allowance), or
   fails if the overall Polly allowance would be exceeded;
5. synthesizes speech, builds section tracks, and publishes the document.

Each step is reported on the queue item, so the reader can show progress. A
failure is recorded with a short message; the working folder stays under
``runs/queue/<item id>/`` for diagnosis. Decisions: “Queue sources from the reader
and process them on the owner's computer” and “Let invited readers use the hosted
reader, starting with one friend”.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from .hosting.api import arxiv_id, shared_item, source_key, submitter
from .models import SpikeDocument
from .network_guard import guard, guarded_opener, public_only
from .player import write_player
from .polly_document import ledger_total_usd, plan_cost_usd, plan_polly_document, synthesize_polly_document
from .prepare_document import DocumentPolicy, SkipRange, fetch_figures, prepare_document
from .report import write_document
from .section_tracks import build_section_tracks

QUEUE_KEY = "QUEUE"
STALE_AFTER = timedelta(hours=2)
USER_AGENT = "dense-reader/0.1 (personal reading tool)"
MESSAGE_CHARACTERS = 300


@dataclass
class QueueSettings:
    runs_dir: Path = Path("runs/queue")
    max_document_usd: float = 2.0
    allowance_usd: float = 10.0
    ledger: Path = Path("runs/polly-spend-ledger.jsonl")
    voice: str = "Joanna"
    region: str = "us-west-2"
    model: str = "sonnet"
    # Invited readers (anyone but the owner): a per-document limit and a total,
    # counted from the estimates of their published sources (decision 2026-11-18).
    owner_sub: str = ""
    reader_max_document_usd: float = 2.0
    reader_allowance_usd: float = 5.0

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


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def _stored(value):
    """DynamoDB needs Decimal rather than float."""
    if isinstance(value, float):
        return Decimal(str(round(value, 4)))
    return value


def queue_items(table) -> list[dict]:
    items, start = [], None
    while True:
        page = table.query(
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


def claim_next(table, worker: str, now: datetime | None = None) -> dict | None:
    """Mark the oldest waiting source as processing by ``worker``; None when nothing waits.

    A source left processing for longer than STALE_AFTER (a crashed run) can be
    claimed again.
    """
    now = now or _now()
    stale = _iso(now - STALE_AFTER)
    for item in queue_items(table):
        waiting = item["status"] == "queued"
        abandoned = item["status"] == "processing" and str(item.get("claimed_at", "")) < stale
        if not (waiting or abandoned):
            continue
        claimed = {**item, "status": "processing", "claimed_by": worker, "claimed_at": _iso(now),
                   "updated_at": _iso(now), "message": "Starting"}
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
    updated = {**item, **{name: _stored(value) for name, value in changes.items()}, "updated_at": _iso(_now())}
    updated = {name: value for name, value in updated.items() if value is not None}
    table.put_item(
        Item=updated,
        ConditionExpression="#s = :processing AND claimed_by = :me",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":processing": "processing", ":me": item["claimed_by"]},
    )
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
    guard(url)
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with guarded_opener().open(request, timeout=30) as response:
            return response.status, response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as error:
        return error.code, ""
    except (urllib.error.URLError, TimeoutError, ValueError):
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


def prepare_with_policy(document: SpikeDocument, policy: dict, pipeline, progress) -> tuple[SpikeDocument, dict]:
    """Prepare narration, asking Claude once more for readings it missed."""
    for attempt in range(2):
        try:
            return prepare_document(document, document_policy=policy_object(policy))
        except ValueError as error:
            fragments, units = _missing_readings(error)
            if attempt == 0 and fragments:
                progress(f"Asking for {len(fragments)} more readings")
                extra, _ = pipeline.write_policy(document, fragments=fragments, include_skip=False)
                policy["readings"].update(extra["readings"])
                continue
            if units and not fragments:
                raise QueueFailure(
                    f"{len(units)} sentences contain LaTeX commands outside math markers; "
                    "this source needs preparation by hand"
                ) from error
            raise
    raise AssertionError("unreachable")


def process_item(item: dict, pipeline, settings: QueueSettings, progress, *, reader_spent_usd: float = 0.0) -> dict:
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

    progress("Writing the narration policy")
    policy, policy_report = pipeline.write_policy(document)
    prepared, report = prepare_with_policy(document, policy, pipeline, progress)
    prepared.slug = document_id  # names the document in the Polly spend ledger
    prepared_dir = root / "prepared"
    prepared_dir.mkdir(parents=True, exist_ok=True)
    (root / "policy.json").write_text(json.dumps(policy, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    report["figures_copied"] = fetch_figures(prepared, prepared_dir)
    report["policy"] = policy_report
    write_document(prepared, prepared_dir)
    (prepared_dir / "preparation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")

    characters, cost = pipeline.estimate(prepared, prepared_dir)
    owner = settings.is_owner(item)
    limit = settings.max_document_usd if owner else settings.reader_max_document_usd
    approved = float(item.get("approved_usd") or 0)
    if cost > approved:  # the owner's approval covers both limits
        if cost > limit:
            raise NeedsApproval(cost, limit, {"characters": characters})
        left = settings.reader_allowance_usd - reader_spent_usd
        if not owner and cost > left:
            raise NeedsApproval(cost, limit, {"characters": characters}, reason="allowance", left_usd=max(left, 0.0))
    cap = max(limit, approved)
    spent = ledger_total_usd(settings.ledger)
    if spent + cost > settings.allowance_usd:
        if not owner:
            raise QueueFailure("The speech budget on the owner's computer is used up for now; "
                               "ask the owner to raise it, then retry")
        raise QueueFailure(
            f"Speech would cost about ${cost:.2f}, but only ${settings.allowance_usd - spent:.2f} of the "
            f"${settings.allowance_usd:.2f} Polly allowance is left; raise the allowance on the computer, then retry"
        )
    progress(f"Synthesizing speech, about ${cost:.2f}")
    manifest = pipeline.synthesize(prepared, prepared_dir, cap)
    tracks = build_section_tracks(manifest, prepared_dir)
    write_player(prepared, manifest, prepared_dir, section_tracks=tracks)

    progress("Publishing")
    pipeline.publish(prepared_dir, document_id)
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
    return sum(float(item.get("estimate_usd") or 0) for item in items
               if submitter(item, owner) == reader and item["status"] == "published" and not item.get("reused_from"))


def shared_document(item: dict, items: list[dict], pipeline) -> dict | None:
    """The changes that share an existing document with ``item``, if a queued source already became one."""
    key = source_key(item["url"])
    candidates = [other for other in items if other["id"] != item["id"] and other["status"] == "published"
                  and other.get("document_id") and source_key(other["url"]) == key]
    if not candidates:
        return None
    documents = pipeline.published_documents()
    for other in candidates:
        if other["document_id"] in documents:
            return shared_item(other, documents[other["document_id"]]["title"])
    return None


def process_queue(table, pipeline, settings: QueueSettings, *, worker: str, once: bool = False, log=print) -> int:
    """Process waiting sources until none are left (or one, with ``once``); return how many."""
    processed = 0
    while True:
        item = claim_next(table, worker)
        if item is None:
            return processed
        log(f"Processing {item['url']}")
        current = item

        def progress(message: str) -> None:
            nonlocal current
            current = record(table, current, message=message)
            log(f"  {message}")

        try:
            items = queue_items(table)
            changes = shared_document(current, items, pipeline)
            if changes is None:
                spent = reader_spent_usd(items, submitter(current, settings.owner_sub), settings.owner_sub)
                # The link may come from someone other than the owner: fetch only public addresses.
                with public_only():
                    changes = process_item(current, pipeline, settings, progress, reader_spent_usd=spent)
        except NeedsApproval as wait:
            changes = {"status": "needs_approval", "estimate_usd": wait.estimate_usd,
                       "message": _approval_message(wait, current, settings)}
        except Exception as error:  # noqa: BLE001 - every failure is reported on the item
            changes = {"status": "failed", "message": _short(error)}
        current = record(table, current, **changes)
        log(f"  {current['status']}: {current.get('message', '')}")
        processed += 1
        if once:
            return processed


class Pipeline:
    """The real steps, using the builder role's AWS session."""

    def __init__(self, session, settings: QueueSettings) -> None:
        self.session = session
        self.settings = settings
        self._content_bucket = None

    def resolve(self, item: dict) -> tuple[str, str]:
        return resolve_source(item["url"], item.get("kind", "web"))

    def capture(self, kind: str, url: str, root: Path) -> Path:
        from .cli import ingest_html, ingest_pdf

        return (ingest_pdf if kind == "pdf" else ingest_html)(url, "source", root)

    def load(self, run_dir: Path) -> SpikeDocument:
        return SpikeDocument.from_dict(json.loads((run_dir / "document.spike.json").read_text(encoding="utf-8")))

    def write_policy(self, document: SpikeDocument, *, fragments=None, include_skip: bool = True):
        from .policy_writer import write_policy

        return write_policy(document, model=self.settings.model, fragments=fragments, include_skip=include_skip)

    def estimate(self, document: SpikeDocument, run_dir: Path) -> tuple[int, float]:
        plan = plan_polly_document(document, run_dir, region=self.settings.region, voice=self.settings.voice)
        return plan_cost_usd(plan)

    def synthesize(self, document: SpikeDocument, run_dir: Path, max_cost_usd: float) -> dict:
        return synthesize_polly_document(
            document, run_dir, client=self.session.client("polly"), region=self.settings.region,
            voice=self.settings.voice, max_cost_usd=max_cost_usd, allowance_usd=self.settings.allowance_usd,
            ledger_path=self.settings.ledger,
        )

    def _bucket(self) -> str:
        from .hosting.deploy import stack_outputs

        if self._content_bucket is None:
            self._content_bucket = stack_outputs(self.session.client("cloudformation"))["ContentBucket"]
        return self._content_bucket

    def published_documents(self) -> dict[str, dict]:
        """The library catalog's documents by ID."""
        from botocore.exceptions import ClientError

        from .hosting.bundle import CATALOG_KEY

        try:
            body = self.session.client("s3").get_object(Bucket=self._bucket(), Key=CATALOG_KEY)["Body"].read()
        except ClientError as error:
            if error.response["Error"]["Code"] in {"NoSuchKey", "404"}:
                return {}
            raise
        return {entry["id"]: entry for entry in json.loads(body).get("documents", [])}

    def publish(self, run_dir: Path, document_id: str) -> dict:
        from .hosting.bundle import build_bundle, publish_bundle

        bundle, files = build_bundle(run_dir, document_id)
        return publish_bundle(self.session.client("s3"), self._bucket(), bundle, files)
