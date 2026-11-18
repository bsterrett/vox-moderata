import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from dense_reader import policy_writer
from dense_reader.hosting import api, stack
from dense_reader.models import Block, NarrationUnit, SourceRef, SpikeDocument
from dense_reader.processing_queue import (
    QueueSettings,
    arxiv_id,
    claim_next,
    document_id_for,
    process_queue,
    record,
    resolve_source,
)
from fakes import FakeTable

OWNER = "owner-sub"


@pytest.fixture()
def owner(monkeypatch):
    monkeypatch.setenv("OWNER_SUB", OWNER)
    monkeypatch.setenv("CONTENT_BUCKET", "unused")


def call(table, route, *, body=None, item_id=None, sub=OWNER):
    event = {"routeKey": route, "requestContext": {"authorizer": {"jwt": {"claims": {"sub": sub}}}}}
    if item_id is not None:
        event["pathParameters"] = {"itemId": item_id}
    if body is not None:
        event["body"] = json.dumps(body)
    response = api.handler(event, s3=object(), table=table)
    return response["statusCode"], json.loads(response["body"]) if "body" in response else None


def test_queue_routes_are_deployed() -> None:
    assert set(api.QUEUE_ROUTES) <= set(stack.API_ROUTES.values())


def test_reader_adds_lists_and_removes_sources(owner) -> None:
    table = FakeTable()
    assert call(table, "GET /queue", sub="someone-else")[0] == 403
    status, body = call(table, "POST /queue", body={"url": "https://arxiv.org/abs/2310.18512#section"})
    assert status == 201
    first = body["item"]
    assert first["url"] == "https://arxiv.org/abs/2310.18512"  # the fragment is dropped
    assert (first["kind"], first["status"]) == ("arxiv", "queued")

    # The same link is not queued twice while it waits.
    status, body = call(table, "POST /queue", body={"url": "https://arxiv.org/abs/2310.18512"})
    assert status == 200 and body["duplicate"] and body["item"]["id"] == first["id"]

    call(table, "POST /queue", body={"url": "https://example.org/paper.PDF"})
    call(table, "POST /queue", body={"url": "https://example.org/essay"})
    status, body = call(table, "GET /queue")
    assert [item["kind"] for item in body["items"]] == ["web", "pdf", "arxiv"]  # newest first

    assert call(table, "DELETE /queue/{itemId}", item_id=first["id"])[0] == 204
    assert len(call(table, "GET /queue")[1]["items"]) == 2
    assert call(table, "DELETE /queue/{itemId}", item_id=first["id"])[0] == 404
    assert call(table, "DELETE /queue/{itemId}", item_id="../x")[0] == 404


@pytest.mark.parametrize("url", [
    "ftp://example.org/file.pdf", "javascript:alert(1)", "https://localhost/x", "https://user:secret@example.org/",
    "https://example.org/a b", "https://example.org:99999/", "", "x" * 2001, None,
])
def test_queue_refuses_addresses_it_cannot_capture(owner, url) -> None:
    status, body = call(FakeTable(), "POST /queue", body={"url": url})
    assert status == 400 and body["error"]


def test_approve_retry_and_removal_follow_the_status(owner) -> None:
    table = FakeTable()
    item = call(table, "POST /queue", body={"url": "https://example.org/long-book"})[1]["item"]
    key = ("QUEUE", f"ITEM#{item['id']}")

    # Approval only applies to a source waiting for it, and lifts its cap to the estimate.
    assert call(table, "PATCH /queue/{itemId}", item_id=item["id"], body={"action": "approve"})[0] == 409
    table.items[key].update(status="needs_approval", estimate_usd=3.5, message="Speech would cost about $3.50")
    status, body = call(table, "PATCH /queue/{itemId}", item_id=item["id"], body={"action": "approve"})
    assert status == 200
    assert body["item"]["status"] == "queued" and body["item"]["approved_usd"] == 3.5
    assert "message" not in body["item"]

    # A failed source can be retried; one being processed cannot be removed.
    table.items[key].update(status="failed", message="Capture failed")
    assert call(table, "PATCH /queue/{itemId}", item_id=item["id"], body={"action": "retry"})[1]["item"]["status"] == "queued"
    table.items[key]["status"] = "processing"
    assert call(table, "DELETE /queue/{itemId}", item_id=item["id"])[0] == 409
    assert call(table, "PATCH /queue/{itemId}", item_id=item["id"], body={"action": "publish"})[0] == 400


def test_worker_claims_the_oldest_waiting_source_once() -> None:
    table = FakeTable()
    for number, status in enumerate(["published", "queued", "queued"]):
        item_id = f"{number:032x}"
        table.items[("QUEUE", f"ITEM#{item_id}")] = {"pk": "QUEUE", "sk": f"ITEM#{item_id}", "id": item_id,
                                                     "url": f"https://example.org/{number}", "kind": "web",
                                                     "status": status, "submitted_at": "t", "updated_at": "t"}
    first = claim_next(table, "computer-1")
    assert first["id"] == f"{1:032x}" and first["status"] == "processing"
    assert claim_next(table, "computer-2")["id"] == f"{2:032x}"
    assert claim_next(table, "computer-3") is None

    # Progress can only be recorded by the run that holds the claim.
    record(table, first, message="Capturing the source")
    with pytest.raises(Exception, match="ConditionalCheckFailed"):
        record(table, {**first, "claimed_by": "computer-9"}, message="Not mine")

    # A claim abandoned for hours can be taken over.
    later = datetime.now(UTC) + timedelta(hours=3)
    assert claim_next(table, "computer-4", now=later)["id"] == f"{1:032x}"


def test_sources_resolve_to_a_capture_method() -> None:
    assert arxiv_id("https://arxiv.org/abs/2310.18512v2") == "2310.18512"
    assert arxiv_id("https://arxiv.org/pdf/2310.18512.pdf") == "2310.18512"
    assert arxiv_id("https://arxiv.org/list/cs.AI/recent") is None
    available = lambda status: (lambda url: (status, ""))  # noqa: E731
    assert resolve_source("https://arxiv.org/abs/2310.18512", "arxiv", head=available(200)) == (
        "html", "https://arxiv.org/html/2310.18512")
    assert resolve_source("https://arxiv.org/abs/2310.18512", "arxiv", head=available(404)) == (
        "pdf", "https://arxiv.org/pdf/2310.18512")
    assert resolve_source("https://example.org/report", "web", head=lambda url: (200, "application/pdf")) == (
        "pdf", "https://example.org/report")
    assert resolve_source("https://example.org/essay", "web", head=lambda url: (200, "text/html")) == (
        "html", "https://example.org/essay")
    assert document_id_for({"url": "https://arxiv.org/abs/2310.18512", "kind": "arxiv"}, "Title") == "arxiv-2310-18512"
    web_id = document_id_for({"url": "https://example.org/essay", "kind": "web"}, "An Essay: On Things!")
    assert web_id.startswith("an-essay-on-things-") and api.DOCUMENT_ID.fullmatch(web_id)


def _document(texts=("Intro", "We set \\(x_{i}\\) to one.", "References", "Smith 2020.")) -> SpikeDocument:
    def source(index):
        return SourceRef(source_kind="html", source_url="https://example.org/essay", locator=f"/p[{index}]")

    kinds = ["heading", "paragraph", "heading", "paragraph"]
    blocks = [Block(id=f"b{i}", order=i, kind=kind, text=text, source=source(i))
              for i, (kind, text) in enumerate(zip(kinds, texts))]
    units = [NarrationUnit(id=f"u{i}", order=i, kind="heading" if block.kind == "heading" else "sentence",
                           text=block.text, spoken_text=block.text, block_id=block.id, source=source(i))
             for i, block in enumerate(blocks)]
    return SpikeDocument(slug="source", source_url="https://example.org/essay", resolved_url="https://example.org/essay",
                         title="An Essay", blocks=blocks, narration_units=units)


class FakePipeline:
    def __init__(self, tmp_path: Path, *, cost=0.4, policy=None, fail=None):
        self.tmp_path, self.cost, self.fail = tmp_path, cost, fail
        self.policy = policy or {"skip": [{"start": "References", "end": None, "announcement": "References, skipped."}],
                                 "readings": {"\\(x_{i}\\)": "x sub i"}}
        self.published = []
        self.synthesized_caps = []

    def resolve(self, item):
        return "html", item["url"]

    def capture(self, kind, url, root):
        if self.fail == "capture":
            raise RuntimeError("Capture failed: the site answered 403")
        return root / "source"

    def load(self, run_dir):
        return _document()

    def write_policy(self, document, *, fragments=None, include_skip=True):
        return ({"skip": self.policy["skip"], "on_demand": [], "readings": dict(self.policy["readings"]),
                 "reading_author": "Claude (test)"}, {"reported_cost_usd": 0.01})

    def estimate(self, document, run_dir):
        return 25_000, self.cost

    def synthesize(self, document, run_dir, cap):
        self.synthesized_caps.append(cap)
        units = [{"unit_id": unit.id, "audio_path": f"audio/{unit.id}.wav", "duration_seconds": 1.0,
                  "spoken_text": unit.spoken_text, "kind": unit.kind, "text": unit.text, "block_id": unit.block_id,
                  "source": {"source_kind": "html", "source_url": "https://example.org/essay", "locator": "/",
                             "attributes": unit.source.attributes}}
                 for unit in document.narration_units]
        audio = run_dir / "audio"
        audio.mkdir(parents=True, exist_ok=True)
        import wave
        for unit in units:
            with wave.open(str(run_dir / unit["audio_path"]), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(16000)
                handle.writeframes(b"\0\0" * 1600)
        return {"units": units, "total_duration_seconds": 600}

    def publish(self, run_dir, document_id):
        self.published.append((run_dir, document_id))
        return {"version": "abc"}


def _queued(table, url="https://example.org/essay", **extra):
    item_id = f"{len(table.items) + 1:032x}"
    table.items[("QUEUE", f"ITEM#{item_id}")] = {"pk": "QUEUE", "sk": f"ITEM#{item_id}", "id": item_id, "url": url,
                                                 "kind": "web", "status": "queued", "submitted_at": "t",
                                                 "updated_at": "t", **extra}
    return item_id


def _settings(tmp_path, **changes):
    return QueueSettings(runs_dir=tmp_path / "queue", ledger=tmp_path / "ledger.jsonl", **changes)


def test_worker_prepares_voices_and_publishes_a_source(tmp_path) -> None:
    table = FakeTable()
    item_id = _queued(table)
    pipeline = FakePipeline(tmp_path)
    messages = []
    assert process_queue(table, pipeline, _settings(tmp_path), worker="computer-1", log=messages.append) == 1
    item = table.items[("QUEUE", f"ITEM#{item_id}")]
    assert item["status"] == "published"
    assert item["title"] == "An Essay" and item["document_id"].startswith("an-essay-")
    assert item["message"] == "Ready: about 10 minutes; speech cost about $0.40"
    assert pipeline.published[0][1] == item["document_id"] and pipeline.synthesized_caps == [2.0]
    assert any("Writing the narration policy" in line for line in messages)

    prepared = json.loads((tmp_path / "queue" / item_id / "prepared" / "document.spike.json").read_text(encoding="utf-8"))
    spoken = [unit["spoken_text"] for unit in prepared["narration_units"]]
    assert "We set x sub i to one." in spoken and "References, skipped." in spoken
    assert "Smith 2020." not in spoken
    assert prepared["slug"] == item["document_id"]  # the spend ledger names the document
    assert json.loads((tmp_path / "queue" / item_id / "policy.json").read_text(encoding="utf-8"))["readings"]


def test_worker_waits_for_approval_above_the_cap_and_honours_it(tmp_path) -> None:
    table = FakeTable()
    item_id = _queued(table)
    pipeline = FakePipeline(tmp_path, cost=3.25)
    process_queue(table, pipeline, _settings(tmp_path), worker="computer-1", log=lambda _: None)
    item = table.items[("QUEUE", f"ITEM#{item_id}")]
    assert item["status"] == "needs_approval" and item["estimate_usd"] == 3.25
    assert "above the $2.00 per-document cap" in item["message"] and not pipeline.published

    item.update(status="queued", approved_usd=3.25)
    process_queue(table, pipeline, _settings(tmp_path), worker="computer-1", log=lambda _: None)
    assert table.items[("QUEUE", f"ITEM#{item_id}")]["status"] == "published"
    assert pipeline.synthesized_caps == [3.25]


def test_worker_reports_failures_and_the_allowance(tmp_path) -> None:
    table = FakeTable()
    failing = _queued(table, url="https://example.org/blocked")
    process_queue(table, FakePipeline(tmp_path, fail="capture"), _settings(tmp_path), worker="c", log=lambda _: None)
    item = table.items[("QUEUE", f"ITEM#{failing}")]
    assert item["status"] == "failed" and item["message"] == "Capture failed: the site answered 403"

    (tmp_path / "ledger.jsonl").write_text(json.dumps({"estimated_usd": 4.9}) + "\n", encoding="utf-8")
    broke = _queued(table, url="https://example.org/other")
    process_queue(table, FakePipeline(tmp_path), _settings(tmp_path), worker="c", log=lambda _: None)
    item = table.items[("QUEUE", f"ITEM#{broke}")]
    assert item["status"] == "failed" and "Polly allowance" in item["message"]


def test_missing_readings_are_requested_once_more(tmp_path) -> None:
    table = FakeTable()
    item_id = _queued(table)
    pipeline = FakePipeline(tmp_path, policy={"skip": [], "readings": {}})
    requests = []
    original = pipeline.write_policy

    def write_policy(document, *, fragments=None, include_skip=True):
        requests.append((fragments, include_skip))
        policy, report = original(document, fragments=fragments, include_skip=include_skip)
        if fragments:
            policy["readings"] = {fragment: "x sub i" for fragment in fragments}
        return policy, report

    pipeline.write_policy = write_policy
    process_queue(table, pipeline, _settings(tmp_path), worker="c", log=lambda _: None)
    assert table.items[("QUEUE", f"ITEM#{item_id}")]["status"] == "published"
    assert requests == [(None, True), (["\\(x_{i}\\)"], False)]


def test_policy_writer_keeps_only_valid_answers() -> None:
    document = _document()
    asked = []

    def ask(prompt, schema, *, model):
        asked.append((prompt, schema, model))
        return {
            "skip": [
                {"start": "References", "end": None, "announcement": "References, {entries} entries, skipped."},
                {"start": "Not a heading", "end": None, "announcement": "Skipped."},
                {"start": "References", "end": "Intro", "announcement": "Backwards."},
            ],
            "readings": [
                {"original": "\\(x_{i}\\)", "reading": "x sub i"},
                {"original": "\\(y\\)", "reading": "y"},  # not in the document
            ],
        }, 0.02

    policy, report = policy_writer.write_policy(document, model="sonnet", ask=ask)
    assert policy["skip"] == [{"start": "References", "end": None, "announcement": "References, {entries} entries, skipped."}]
    assert policy["readings"] == {"\\(x_{i}\\)": "x sub i"}
    assert "via the processing queue" in policy["reading_author"]
    assert report == {"model": "sonnet", "requests": 1, "reported_cost_usd": 0.02, "expressions": 1, "readings": 1,
                      "skipped_sections": 1}
    prompt, schema, model = asked[0]
    request = json.loads(prompt[prompt.index("{\"title\""):])
    assert request["latex_expressions"] == ["\\(x_{i}\\)"]
    assert [item["heading"] for item in request["headings"]] == ["Intro", "References"]
    assert set(schema["properties"]) == {"readings", "skip"}

    def careless(prompt, schema, *, model):
        return {"readings": [{"original": "\\(x_{i}\\)", "reading": "x_{i}"}], "skip": []}, 0.0

    assert policy_writer.write_policy(document, ask=careless)[0]["readings"] == {}  # LaTeX in a reading is refused


def test_policy_writer_runs_claude_without_tools(monkeypatch) -> None:
    captured = {}

    class Completed:
        returncode = 0
        stdout = json.dumps({"is_error": False, "structured_output": {"readings": []}, "total_cost_usd": 0.01})
        stderr = ""

    def run(command, **options):
        captured.update(command=command, options=options)
        return Completed()

    answer, cost = policy_writer.ask_claude("prompt", {"type": "object"}, model="sonnet", run=run, executable="claude")
    assert answer == {"readings": []} and cost == 0.01
    command = captured["command"]
    assert command[command.index("--tools") + 1] == ""
    assert "--safe-mode" in command and "--no-session-persistence" in command
    assert captured["options"]["input"] == "prompt"

    Completed.stdout = json.dumps({"is_error": True, "result": "overloaded"})
    with pytest.raises(policy_writer.PolicyError, match="overloaded"):
        policy_writer.ask_claude("prompt", {}, model="sonnet", run=run, executable="claude")


def test_decimal_estimates_survive_the_round_trip(owner) -> None:
    table = FakeTable()
    item = call(table, "POST /queue", body={"url": "https://example.org/x"})[1]["item"]
    table.items[("QUEUE", f"ITEM#{item['id']}")].update(status="needs_approval", estimate_usd=Decimal("2.75"))
    assert call(table, "GET /queue")[1]["items"][0]["estimate_usd"] == 2.75
