import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from dense_reader import policy_writer, processing_queue as queue_module
from dense_reader.hosting import api, stack
from dense_reader.models import Block, NarrationUnit, SourceRef, SpikeDocument
from dense_reader.processing_queue import (
    Pipeline,
    QueueFailure,
    QueueSettings,
    approve_item,
    arxiv_id,
    claim_next,
    document_id_for,
    process_queue,
    record,
    reader_spent_usd,
    resolve_source,
)
from dense_reader.spend_ledger import SpendLedger
from fakes import FakeTable

OWNER = "owner-sub"
FRIEND = "friend-sub"


@pytest.fixture()
def owner(monkeypatch):
    monkeypatch.setenv("OWNER_SUB", OWNER)
    monkeypatch.setenv("READER_SUBS", FRIEND)
    monkeypatch.setenv("CONTENT_BUCKET", "unused")


class Catalog:
    """Just enough S3 for the API to read the library catalog."""

    exceptions = type("Exceptions", (), {"NoSuchKey": KeyError})

    def __init__(self, *documents) -> None:
        self.documents = [{"id": document_id, "title": title, "version": "abcdef0123456789"}
                          for document_id, title in documents]

    def get_object(self, Bucket, Key):  # noqa: N803 - boto3 names
        import io

        if Key != "library/catalog.json":
            raise KeyError(Key)
        return {"Body": io.BytesIO(json.dumps({"documents": self.documents}).encode())}


def call(table, route, *, body=None, item_id=None, sub=OWNER, s3=None):
    event = {"routeKey": route, "requestContext": {"authorizer": {"jwt": {"claims": {"sub": sub}}}}}
    if item_id is not None:
        event["pathParameters"] = {"itemId": item_id}
    if body is not None:
        event["body"] = json.dumps(body)
    response = api.handler(event, s3=s3 or Catalog(), table=table)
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
    # Numeric and local-network addresses would reach the owner's home network.
    "http://192.168.1.1/", "http://127.0.0.1:8080/", "http://169.254.169.254/latest", "http://[::ffff:127.0.0.1]/",
    "http://127.1/", "http://0x7f.1/", "http://router.lan/", "http://nas.local/x", "http://printer.home.arpa/",
])
def test_queue_refuses_addresses_it_cannot_capture(owner, url) -> None:
    status, body = call(FakeTable(), "POST /queue", body={"url": url})
    assert status == 400 and body["error"]


def test_readers_have_separate_queues_and_only_the_owner_approves(owner, monkeypatch) -> None:
    table = FakeTable()
    assert call(table, "GET /queue", sub="stranger")[0] == 403
    mine = call(table, "POST /queue", body={"url": "https://example.org/essay"}, sub=FRIEND)[1]["item"]
    assert "submitted_by" not in mine  # not shown to the page
    assert table.items[("QUEUE", f"ITEM#{mine['id']}")]["submitted_by"] == FRIEND

    # The owner neither sees nor touches the friend's source, and queues the same link separately.
    status, body = call(table, "GET /queue")
    assert body == {"items": [], "can_approve": True}
    assert call(table, "DELETE /queue/{itemId}", item_id=mine["id"])[0] == 404
    status, body = call(table, "POST /queue", body={"url": "https://example.org/essay"})
    assert status == 201 and body["item"]["id"] != mine["id"]
    status, body = call(table, "GET /queue", sub=FRIEND)
    assert [item["id"] for item in body["items"]] == [mine["id"]] and body["can_approve"] is False

    # Only the owner approves speech above a limit.
    table.items[("QUEUE", f"ITEM#{mine['id']}")].update(status="needs_approval", estimate_usd=3.5)
    assert call(table, "PATCH /queue/{itemId}", item_id=mine["id"], body={"action": "approve"}, sub=FRIEND)[0] == 403
    assert table.items[("QUEUE", f"ITEM#{mine['id']}")]["status"] == "needs_approval"

    # An invited reader has at most three sources waiting; the owner has no such limit.
    for number in range(2):
        assert call(table, "POST /queue", body={"url": f"https://example.org/{number}"}, sub=FRIEND)[0] == 201
    status, body = call(table, "POST /queue", body={"url": "https://example.org/more"}, sub=FRIEND)
    assert status == 409 and "3 sources waiting" in body["error"]
    for number in range(4):
        assert call(table, "POST /queue", body={"url": f"https://example.org/owner-{number}"})[0] == 201
    monkeypatch.setenv("READER_QUEUE_LIMIT", "5")
    assert call(table, "POST /queue", body={"url": "https://example.org/more"}, sub=FRIEND)[0] == 201


def test_the_owner_approves_another_readers_source_in_the_reader(owner) -> None:
    table = FakeTable()
    waiting = call(table, "POST /queue", body={"url": "https://example.org/long"}, sub=FRIEND)[1]["item"]
    queued = call(table, "POST /queue", body={"url": "https://example.org/short"}, sub=FRIEND)[1]["item"]
    table.items[("QUEUE", f"ITEM#{waiting['id']}")].update(
        status="needs_approval", estimate_usd=Decimal("2.5"),
        message="Speech would cost about $2.50, above your $2.00 per-document limit; the owner can approve it")
    own = call(table, "POST /queue", body={"url": "https://example.org/owners"})[1]["item"]

    # The owner sees the friend's source only while it waits for approval, marked as another reader's.
    status, body = call(table, "GET /queue")
    assert [item["id"] for item in body["items"]] == [own["id"], waiting["id"]]
    other = body["items"][1]
    assert other["from_another_reader"] is True and other["estimate_usd"] == 2.5
    assert "from_another_reader" not in body["items"][0] and "submitted_by" not in other
    # The friend still sees only their own sources, unmarked.
    friend_view = call(table, "GET /queue", sub=FRIEND)[1]["items"]
    assert {item["id"] for item in friend_view} == {waiting["id"], queued["id"]}
    assert not any("from_another_reader" in item for item in friend_view)

    # The owner may approve it, but not remove or retry it, nor approve one that is not waiting.
    assert call(table, "DELETE /queue/{itemId}", item_id=waiting["id"])[0] == 404
    assert call(table, "PATCH /queue/{itemId}", item_id=waiting["id"], body={"action": "retry"})[0] == 404
    assert call(table, "PATCH /queue/{itemId}", item_id=queued["id"], body={"action": "approve"})[0] == 409
    status, body = call(table, "PATCH /queue/{itemId}", item_id=waiting["id"], body={"action": "approve"})
    assert status == 200 and body["item"]["from_another_reader"] is True
    stored = table.items[("QUEUE", f"ITEM#{waiting['id']}")]
    assert stored["status"] == "queued" and stored["approved_usd"] == Decimal("2.5") and "message" not in stored
    assert stored["submitted_by"] == FRIEND  # still the friend's source and library
    assert [item["id"] for item in call(table, "GET /queue")[1]["items"]] == [own["id"]]


def test_a_source_another_reader_has_is_shared_at_once(owner) -> None:
    table = FakeTable()
    s3 = Catalog(("arxiv-2310-18512", "A Paper"))
    _queued(table, url="https://arxiv.org/abs/2310.18512v1", status="published", document_id="arxiv-2310-18512",
            title="A Paper", estimate_usd=Decimal("0.9"))

    # Another version of the same paper joins the friend's library without being prepared again.
    status, body = call(table, "POST /queue", body={"url": "https://arxiv.org/pdf/2310.18512v2"}, sub=FRIEND, s3=s3)
    assert status == 201
    item = body["item"]
    assert (item["status"], item["document_id"], item["title"]) == ("published", "arxiv-2310-18512", "A Paper")
    assert "no new cost" in item["message"] and "estimate_usd" not in item
    library = lambda sub: [entry["id"] for entry in call(table, "GET /library", sub=sub, s3=s3)[1]["documents"]]  # noqa: E731
    assert library(FRIEND) == library(OWNER) == ["arxiv-2310-18512"]

    # Asking again says it is already there; an unpublished document is not shared.
    status, body = call(table, "POST /queue", body={"url": "https://arxiv.org/abs/2310.18512"}, sub=FRIEND, s3=s3)
    assert status == 200 and body["duplicate"] and body["item"]["id"] == item["id"]
    status, body = call(table, "POST /queue", body={"url": "https://arxiv.org/abs/2310.18512"}, sub=FRIEND,
                        s3=Catalog())
    assert status == 201 and body["item"]["status"] == "queued"


def test_libraries_and_reading_state_belong_to_each_reader(owner) -> None:
    table = FakeTable()
    s3 = Catalog(("by-hand", "Published by hand"), ("friends", "Friend's paper"), ("shared", "Shared"))
    friends = _queued(table, url="https://example.org/f", status="published", document_id="friends",
                      submitted_by=FRIEND)
    _queued(table, url="https://example.org/s", status="published", document_id="shared", submitted_by=FRIEND)
    _queued(table, url="https://example.org/s", status="published", document_id="shared", reused_from=friends)
    _queued(table, url="https://example.org/h", status="published", document_id="by-hand", submitted_by=FRIEND,
            reused_from=friends)

    def library(sub):
        return [entry["id"] for entry in call(table, "GET /library", sub=sub, s3=s3)[1]["documents"]]

    # A document the friend shared from the owner's hand-published one stays in the owner's library.
    assert library(OWNER) == ["by-hand", "shared"]
    assert library(FRIEND) == ["by-hand", "friends", "shared"]

    def state(route, sub, document_id, body=None):
        event = {"routeKey": route, "requestContext": {"authorizer": {"jwt": {"claims": {"sub": sub}}}},
                 "pathParameters": {"documentId": document_id}}
        if body is not None:
            event["body"] = json.dumps(body)
        response = api.handler(event, s3=s3, table=table)
        return response["statusCode"], json.loads(response.get("body") or "null")

    anchor = {"version": "abcdef0123456789", "unit_id": "u1", "unit_index": 1, "block_id": "b1", "sentence": "S."}
    position = {**anchor, "mode": "manual", "device": "phone", "saved_at": "2030-01-01T00:00:00.000+00:00"}
    assert state("PUT /documents/{documentId}/position", FRIEND, "shared", {"position": position, "revision": 0})[0] == 200
    state("POST /documents/{documentId}/notes", FRIEND, "shared", {"kind": "research", "text": "Mine.", "anchor": anchor})
    # The owner reads the same document with a separate position and notes.
    assert state("GET /documents/{documentId}/position", OWNER, "shared")[1] == {"position": None, "revision": 0}
    assert state("GET /documents/{documentId}/notes", OWNER, "shared")[1] == {"notes": []}
    assert state("GET /documents/{documentId}/position", FRIEND, "shared")[1]["revision"] == 1
    assert ("USER#friend-sub#DOC#shared", "POSITION") in table.items
    # Neither can open, read, or annotate a document outside their library.
    for route in ["GET /documents/{documentId}/position", "GET /documents/{documentId}/notes"]:
        assert state(route, OWNER, "friends")[0] == 404
    assert state("POST /documents/{documentId}/notes", OWNER, "friends",
                 {"kind": "research", "text": "x", "anchor": anchor})[0] == 404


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
    with pytest.raises(Exception, match="Queue claim .* was taken over"):
        record(table, {**first, "claim_token": "not-this-claim"}, message="Not mine")

    # A claim abandoned for hours can be taken over, even by another run with
    # the same worker name. The old run cannot save progress or mark it published.
    later = datetime.now(UTC) + timedelta(hours=3)
    replacement = claim_next(table, "computer-1", now=later)
    assert replacement["id"] == f"{1:032x}"
    assert replacement["claim_token"] != first["claim_token"]
    with pytest.raises(Exception, match="Queue claim .* was taken over"):
        record(table, first, status="published")
    assert table.get_item(Key={"pk": "QUEUE", "sk": first["sk"]})["Item"]["status"] == "processing"
    record(table, replacement, message="New claim is working")


def test_superseded_worker_does_not_publish_after_synthesis(tmp_path) -> None:
    table = _ledger_table()
    item_id = _queued(table)

    class TakenOverPipeline(FakePipeline):
        def synthesize(self, document, run_dir, cap, queue_item_id):
            manifest = super().synthesize(document, run_dir, cap, queue_item_id)
            old_token = table.items[("QUEUE", f"ITEM#{queue_item_id}")]["claim_token"]
            later = datetime.now(UTC) + timedelta(hours=3)
            assert claim_next(table, "computer-1", now=later)["claim_token"] != old_token
            return manifest

    pipeline = TakenOverPipeline(tmp_path)
    # The replacement arrives after synthesis and before the publishing write.
    assert process_queue(table, pipeline, _settings(tmp_path), worker="computer-1", once=True,
                         log=lambda _: None) == 0
    assert pipeline.published == []
    assert table.items[("QUEUE", f"ITEM#{item_id}")]["status"] == "processing"


def test_progress_renews_a_claim_before_it_becomes_stale(monkeypatch) -> None:
    table = FakeTable()
    item_id = _queued(table)
    start = datetime(2026, 12, 8, tzinfo=UTC)
    claimed = claim_next(table, "computer-1", now=start)
    monkeypatch.setattr(queue_module, "_now", lambda: start + timedelta(hours=1, minutes=55))
    record(table, claimed, message="Still preparing")
    assert claim_next(table, "computer-2", now=start + timedelta(hours=3)) is None
    assert table.items[("QUEUE", f"ITEM#{item_id}")]["message"] == "Still preparing"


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

    def begin(self, item, root):
        pass

    def finish(self, item, root, *, published):
        return False

    def check_time(self, step):
        pass

    def resolve(self, item):
        return "html", item["url"]

    def capture(self, kind, url, root):
        if self.fail == "capture":
            raise RuntimeError("Capture failed: the site answered 403")
        return root / "source"

    def load(self, run_dir):
        return _document()

    def write_policy(self, document, *, queue_item_id, fragments=None, include_skip=True):
        return ({"skip": self.policy["skip"], "on_demand": [], "readings": dict(self.policy["readings"]),
                 "reading_author": "Claude (test)"}, {"reported_cost_usd": 0.01})

    def estimate(self, document, run_dir):
        return 25_000, self.cost, 0.0

    def synthesize(self, document, run_dir, cap, queue_item_id):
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

    def publish(self, run_dir, document_id, queue_item_id):
        self.published.append((run_dir, document_id))
        return {"version": "abc"}

    def published_documents(self):
        return {"essay": {"id": "essay", "title": "An Essay", "version": "abcdef0123456789"}}


def _queued(table, url="https://example.org/essay", **extra):
    item_id = f"{len(table.items) + 1:032x}"
    table.items[("QUEUE", f"ITEM#{item_id}")] = {"pk": "QUEUE", "sk": f"ITEM#{item_id}", "id": item_id, "url": url,
                                                 "kind": "web", "status": "queued", "submitted_at": "t",
                                                 "updated_at": "t", **extra}
    return item_id


def _settings(tmp_path, **changes):
    return QueueSettings(runs_dir=tmp_path / "queue", **changes)


def _ledger_table(allowance=10):
    """A state table holding a spend ledger, as the worker needs."""
    table = FakeTable()
    SpendLedger(table).create(spent_usd=0, allowance_usd=allowance)
    return table


def test_worker_prepares_voices_and_publishes_a_source(tmp_path) -> None:
    table = _ledger_table()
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
    table = _ledger_table()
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
    table = _ledger_table()
    failing = _queued(table, url="https://example.org/blocked")
    process_queue(table, FakePipeline(tmp_path, fail="capture"), _settings(tmp_path), worker="c", log=lambda _: None)
    item = table.items[("QUEUE", f"ITEM#{failing}")]
    assert item["status"] == "failed" and item["message"] == "Capture failed: the site answered 403"

    SpendLedger(table).charge(9.9)
    broke = _queued(table, url="https://example.org/other")
    process_queue(table, FakePipeline(tmp_path), _settings(tmp_path), worker="c", log=lambda _: None)
    item = table.items[("QUEUE", f"ITEM#{broke}")]
    assert item["status"] == "failed"
    assert item["message"] == ("Speech would cost about $0.40, but only $0.10 of the $10.00 spend allowance is left; "
                               "raise it with `dense-reader ledger allowance`, then retry")

    # Without a ledger in the table, nothing is spent and the source fails clearly.
    table = FakeTable()
    missing = _queued(table, url="https://example.org/third")
    process_queue(table, FakePipeline(tmp_path), _settings(tmp_path), worker="c", log=lambda _: None)
    assert "dense-reader ledger import" in table.items[("QUEUE", f"ITEM#{missing}")]["message"]


def test_worker_shares_a_document_another_reader_already_has(tmp_path) -> None:
    table = _ledger_table()
    # Both readers queued the same source before the computer ran; the first one is prepared.
    first = _queued(table, url="https://example.org/essay", submitted_by=FRIEND)
    second = _queued(table, url="https://example.org/essay")
    pipeline = FakePipeline(tmp_path)
    pipeline.published_documents = lambda: {item_id: {"id": item_id, "title": "An Essay"}
                                            for _, item_id in pipeline.published}
    assert process_queue(table, pipeline, _settings(tmp_path, owner_sub=OWNER), worker="c", log=lambda _: None) == 2
    prepared = table.items[("QUEUE", f"ITEM#{first}")]
    shared = table.items[("QUEUE", f"ITEM#{second}")]
    assert len(pipeline.published) == 1
    assert shared["status"] == "published" and shared["document_id"] == prepared["document_id"]
    assert shared["reused_from"] == first and "estimate_usd" not in shared and "no new cost" in shared["message"]


def test_invited_readers_have_their_own_limits_and_the_owner_approves(tmp_path) -> None:
    table = _ledger_table()
    settings = _settings(tmp_path, owner_sub=OWNER)
    expensive = _queued(table, url="https://example.org/long", submitted_by=FRIEND)
    process_queue(table, FakePipeline(tmp_path, cost=2.5), settings, worker="c", log=lambda _: None)
    item = table.items[("QUEUE", f"ITEM#{expensive}")]
    assert item["status"] == "needs_approval"
    assert item["message"] == "Speech would cost about $2.50, above your $2.00 per-document limit; the owner can approve it"

    # The friend's total counts published sources they prepared, not ones shared with them.
    _queued(table, url="https://example.org/a", submitted_by=FRIEND, status="published", estimate_usd=Decimal("3.0"))
    _queued(table, url="https://example.org/b", submitted_by=FRIEND, status="published", estimate_usd=Decimal("1.5"),
            reused_from="x")
    _queued(table, url="https://example.org/c", submitted_by=FRIEND, status="needs_approval", estimate_usd=Decimal("9"))
    within = _queued(table, url="https://example.org/d", submitted_by=FRIEND)
    process_queue(table, FakePipeline(tmp_path, cost=1.5), settings, worker="c", log=lambda _: None)
    assert table.items[("QUEUE", f"ITEM#{within}")]["status"] == "published"
    past = _queued(table, url="https://example.org/e", submitted_by=FRIEND)
    process_queue(table, FakePipeline(tmp_path, cost=1.5), settings, worker="c", log=lambda _: None)
    item = table.items[("QUEUE", f"ITEM#{past}")]
    assert item["status"] == "needs_approval"
    assert "only $0.50 of your $5.00 speech allowance is left; the owner can approve it" in item["message"]

    # The owner approves from the computer, which covers both limits.
    approved = approve_item(table, past)
    assert approved["status"] == "queued" and approved["approved_usd"] == Decimal("1.5") and "message" not in approved
    with pytest.raises(QueueFailure, match="not waiting for approval"):
        approve_item(table, past)
    pipeline = FakePipeline(tmp_path, cost=1.5)
    process_queue(table, pipeline, settings, worker="c", log=lambda _: None)
    assert table.items[("QUEUE", f"ITEM#{past}")]["status"] == "published" and pipeline.synthesized_caps == [2.0]

    # The owner's own sources keep the owner's cap and wording.
    owners = _queued(table, url="https://example.org/owner")
    process_queue(table, FakePipeline(tmp_path, cost=2.5), settings, worker="c", log=lambda _: None)
    assert table.items[("QUEUE", f"ITEM#{owners}")]["message"].endswith("per-document cap; approve to continue")

    # When the overall allowance runs out, an invited reader is told to ask the owner.
    SpendLedger(table).charge(9.9)
    late = _queued(table, url="https://example.org/late", submitted_by="third-reader")
    process_queue(table, FakePipeline(tmp_path), settings, worker="c", log=lambda _: None)
    assert "ask the owner to raise it" in table.items[("QUEUE", f"ITEM#{late}")]["message"]


def test_worker_fetches_only_public_addresses(tmp_path) -> None:
    from dense_reader import network_guard

    table = _ledger_table()
    item_id = _queued(table, url="https://example.org/essay", submitted_by=FRIEND)
    pipeline = FakePipeline(tmp_path)
    checked = []

    def capture(kind, url, root):
        checked.append(network_guard.active())
        raise network_guard.BlockedAddress("router.lan is a local-network name; sources must be on the public web")

    pipeline.capture = capture
    process_queue(table, pipeline, _settings(tmp_path, owner_sub=OWNER), worker="c", log=lambda _: None)
    item = table.items[("QUEUE", f"ITEM#{item_id}")]
    assert checked == [True] and item["status"] == "failed" and "local-network" in item["message"]
    assert not network_guard.active()


def test_missing_readings_are_requested_once_more(tmp_path) -> None:
    table = _ledger_table()
    item_id = _queued(table)
    pipeline = FakePipeline(tmp_path, policy={"skip": [], "readings": {}})
    requests = []
    original = pipeline.write_policy

    def write_policy(document, *, queue_item_id, fragments=None, include_skip=True):
        assert queue_item_id == item_id  # the item that pays for the request
        requests.append((fragments, include_skip))
        policy, report = original(document, queue_item_id=queue_item_id, fragments=fragments, include_skip=include_skip)
        if fragments:
            policy["readings"] = {fragment: "x sub i" for fragment in fragments}
        return policy, report

    pipeline.write_policy = write_policy
    process_queue(table, pipeline, _settings(tmp_path), worker="c", log=lambda _: None)
    assert table.items[("QUEUE", f"ITEM#{item_id}")]["status"] == "published"
    assert requests == [(None, True), (["\\(x_{i}\\)"], False)]


def test_a_retry_reuses_the_policy_written_for_the_same_text(tmp_path) -> None:
    table = _ledger_table()
    item_id = _queued(table)
    pipeline = FakePipeline(tmp_path)
    asked, write_policy, publish = [], pipeline.write_policy, pipeline.publish
    pipeline.write_policy = lambda document, **options: asked.append(document.slug) or write_policy(document, **options)

    def fail_publish(*args):
        raise OSError("publication interrupted")

    def run():
        table.items["QUEUE", f"ITEM#{item_id}"]["status"] = "queued"
        process_queue(table, pipeline, _settings(tmp_path), worker="c", log=lambda _: None)
        return table.items["QUEUE", f"ITEM#{item_id}"]["status"]

    pipeline.publish = fail_publish
    assert run() == "failed" and len(asked) == 1
    assert asked[0].startswith("an-essay-")  # the policy and the ledger name the document
    # A changed source needs a new policy; an unchanged one does not.
    changed = _document(("Intro", "We set \\(x_{i}\\) to two.", "New heading", "Smith 2020."))
    pipeline.policy["skip"] = []
    load, pipeline.load = pipeline.load, lambda run_dir: changed
    assert run() == "failed" and len(asked) == 2
    pipeline.publish = publish
    assert run() == "published" and len(asked) == 2
    pipeline.load = load
    assert run() == "published" and len(asked) == 3


def test_an_invited_reader_is_not_shown_the_ledger_when_the_allowance_runs_out(tmp_path) -> None:
    table = _ledger_table(allowance=1)
    settings = _settings(tmp_path, owner_sub=OWNER)
    pipeline = FakePipeline(tmp_path)
    pipeline.write_policy = lambda document, **options: SpendLedger(table).charge(5)
    ids = [_queued(table, url="https://example.org/a", submitted_by=FRIEND), _queued(table, url="https://example.org/b")]
    process_queue(table, pipeline, settings, worker="c", log=lambda _: None)
    friends, owners = (table.items["QUEUE", f"ITEM#{item_id}"] for item_id in ids)
    assert friends["status"] == owners["status"] == "failed"
    assert "ask the owner" in friends["message"] and "$" not in friends["message"]
    assert "would pass the $1.00 allowance" in owners["message"] and "ledger allowance" in owners["message"]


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
    assert policy["reading_author"] == "Claude (Anthropic, sonnet), via the processing queue"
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

    bedrock, _ = policy_writer.write_policy(document, model="us.openai.gpt-6-luna",
                                            provider="OpenAI on Amazon Bedrock", ask=ask)
    assert bedrock["reading_author"] == "OpenAI on Amazon Bedrock (us.openai.gpt-6-luna), via the processing queue"
    assert "Claude" not in bedrock["description"]


def test_a_section_that_opens_with_a_table_is_described_by_its_prose() -> None:
    # The first GPT-6 Luna trial skipped such a section: all it was told of was the table.
    document = _document()
    template = document.blocks[-1]
    document.blocks = [replace(template, id=f"b{number}", kind=kind, text=text) for number, (kind, text) in enumerate([
        ("heading", "C.2 Samples"), ("table", "Label Input Reward"),
        ("heading", "C.3 Strategies"), ("table", "Model A Model B"), ("paragraph", "The sender invents details."),
        ("heading", "Appendix D"),
    ])]
    assert policy_writer.headings_summary(document) == [
        {"heading": "C.2 Samples", "paragraphs": 1, "tables": 1, "opens_with": "Label Input Reward"},
        {"heading": "C.3 Strategies", "paragraphs": 2, "tables": 1, "opens_with": "The sender invents details."},
        {"heading": "Appendix D", "paragraphs": 0, "tables": 0, "opens_with": ""},
    ]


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


def test_hand_published_bundle_matches_in_api_and_worker(owner, tmp_path):
    import io

    class LegacyCatalog(Catalog):
        def get_object(self, Bucket, Key):
            if Key == "documents/by-hand/abcdef0123456789/bundle.json":
                return {"Body": io.BytesIO(b'{"source_url":"https://arxiv.org/html/2310.18512v1"}')}
            return super().get_object(Bucket, Key)

    s3 = LegacyCatalog(("by-hand", "Prepared manually"))
    url = "https://arxiv.org/pdf/2310.18512v2"
    table = FakeTable()
    status, response = call(table, "POST /queue", sub=FRIEND, s3=s3, body={"url": url})
    assert status == 201 and response["item"]["document_id"] == "by-hand"
    for sub in [OWNER, FRIEND]:
        assert call(table, "GET /library", sub=sub, s3=s3)[1]["documents"] == s3.documents

    table = _ledger_table()
    item_id = _queued(table, url=url, submitted_by=FRIEND)
    pipeline = FakePipeline(tmp_path)
    pipeline.published_documents = lambda: api.read_catalog(s3, "content", with_sources=True)
    process_queue(table, pipeline, _settings(tmp_path, owner_sub=OWNER), worker="c", once=True)
    assert table.items["QUEUE", f"ITEM#{item_id}"]["reused_from"] == "DOC#by-hand"
    assert not pipeline.synthesized_caps


def test_approval_keeps_the_full_estimate(tmp_path):
    table = _ledger_table()
    item_id = _queued(table, submitted_by=FRIEND)
    settings = _settings(tmp_path, owner_sub=OWNER)
    pipeline = FakePipeline(tmp_path, cost=2.000016)
    process_queue(table, pipeline, settings, worker="c", once=True)
    assert approve_item(table, item_id)["approved_usd"] == Decimal("2.000016")
    process_queue(table, pipeline, settings, worker="c", once=True)
    assert table.items["QUEUE", f"ITEM#{item_id}"]["status"] == "published"


def test_publication_retry_keeps_prior_speech_cost(tmp_path, owner):
    from types import SimpleNamespace
    from test_polly_document import FakePolly

    table = _ledger_table()
    item_id = _queued(table, submitted_by=FRIEND)
    settings = _settings(tmp_path, owner_sub=OWNER)
    pipeline = FakePipeline(tmp_path)
    polly = FakePolly()
    speech = Pipeline(SimpleNamespace(client=lambda service: polly), settings, SpendLedger(table))
    pipeline.estimate, pipeline.synthesize = speech.estimate, speech.synthesize
    def fail_publish(*args):
        raise OSError("publication interrupted")
    pipeline.publish = fail_publish
    process_queue(table, pipeline, settings, worker="c", once=True)
    assert table.items["QUEUE", f"ITEM#{item_id}"]["status"] == "failed"
    charge = SpendLedger(table).item_spent_usd(item_id)
    requests = len(polly.requests)
    assert charge > 0 and requests > 0
    assert call(table, "PATCH /queue/{itemId}", sub=FRIEND, item_id=item_id, body={"action": "retry"})[0] == 200
    pipeline.publish = lambda *args: None
    process_queue(table, pipeline, settings, worker="c", once=True)
    item = table.items["QUEUE", f"ITEM#{item_id}"]
    assert len(polly.requests) == requests
    assert item["status"] == "published" and float(item["estimate_usd"]) == charge
    assert reader_spent_usd([item], FRIEND, OWNER) == charge


def test_concurrent_add_and_retry_compete_for_one_slot(owner):
    table = FakeTable()
    for suffix in ["one", "two"]:
        _queued(table, url=f"https://example.org/{suffix}", submitted_by=FRIEND)
    failed = _queued(table, url="https://example.org/failed", submitted_by=FRIEND, status="failed")
    transact = table.transact_write_items

    def interleave(TransactItems):
        table.meta.client.transact_write_items = transact
        assert call(table, "PATCH /queue/{itemId}", sub=FRIEND, item_id=failed, body={"action": "retry"})[0] == 200
        return transact(TransactItems)

    table.transact_write_items = interleave
    assert call(table, "POST /queue", sub=FRIEND, body={"url": "https://example.org/new"})[0] == 409
    failed = _queued(table, url="https://example.org/again", submitted_by=FRIEND, status="failed")
    assert call(table, "PATCH /queue/{itemId}", sub=FRIEND, item_id=failed, body={"action": "retry"})[0] == 409
    assert sum(row.get("status") in api.QUEUE_ACTIVE for row in table.items.values()) == 3
