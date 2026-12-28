"""The cloud queue worker: Lambda's limits, what it leaves for the computer, and its package."""

import io
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from dense_reader import html_ingest, processing_queue
from dense_reader.hosting import deploy, queue_worker, stack, worker_package
from dense_reader.hosting.queue_worker import CloudPipeline, files_to_save
from dense_reader.processing_queue import Pipeline, QueueSettings, claim_next, process_queue
from dense_reader.spend_ledger import SpendLedger
from test_bedrock_model import FakeBedrock, _response
from test_polly_document import FakePolly
from test_processing_queue import FRIEND, OWNER, _document, _ledger_table, _queued


class FakeS3:
    """Objects by key, with the calls the worker makes."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_object(self, Bucket, Key, Body, **_):  # noqa: N803 - boto3 names
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):  # noqa: N803
        return {"Body": io.BytesIO(self.objects[Key])}

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        return SimpleNamespace(paginate=lambda Bucket, Prefix: [  # noqa: N803
            {"Contents": [{"Key": key} for key in sorted(self.objects) if key.startswith(Prefix)]}, {}])


class Cloud:
    """A fake AWS account and clock; ``run`` is one pass of the worker."""

    def __init__(self, monkeypatch, tmp_path, *, bedrock=None) -> None:
        self.table, self.s3, self.polly = _ledger_table(), FakeS3(), FakePolly()
        self.bedrock = bedrock or FakeBedrock(*[_response(request_id=f"ask-{number}") for number in range(20)])
        self.published, self.time, self.tmp = [], 900.0, tmp_path / "lambda-tmp"
        self.tmp.mkdir()
        clients = {"s3": self.s3, "polly": self.polly, "bedrock-runtime": self.bedrock}
        self.session = SimpleNamespace(client=lambda name, **_: clients[name],
                                       resource=lambda name: SimpleNamespace(Table=lambda table: self.table))
        monkeypatch.setattr(queue_worker.boto3, "Session", lambda: self.session)
        monkeypatch.setattr(queue_worker.tempfile, "gettempdir", lambda: str(self.tmp))
        for name, value in {"OWNER_SUB": OWNER, "READER_SUBS": "", "STATE_TABLE": "t", "CONTENT_BUCKET": "b"}.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(Pipeline, "resolve", lambda self, item: (
            "pdf" if item["url"].endswith(".pdf") else "html", item["url"]))
        monkeypatch.setattr(Pipeline, "published_documents", lambda self: {})
        monkeypatch.setattr(Pipeline, "publish",
                            lambda pipeline, run_dir, document_id, item_id: self.published.append(document_id))
        monkeypatch.setattr(html_ingest, "ingest_html", self.ingest)

    def ingest(self, url, slug, root):
        folder = root / slug
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "document.spike.json").write_text(json.dumps(_document().to_dict()), encoding="utf-8")
        return folder

    def run(self, seconds=900.0) -> dict:
        self.time = seconds
        return queue_worker.handler({}, SimpleNamespace(
            aws_request_id="pass", get_remaining_time_in_millis=lambda: self.time * 1000))

    def item(self, item_id) -> dict:
        return self.table.items["QUEUE", f"ITEM#{item_id}"]


@pytest.fixture()
def cloud(monkeypatch, tmp_path) -> Cloud:
    return Cloud(monkeypatch, tmp_path)


def test_a_pass_prepares_every_waiting_web_source(cloud, capsys) -> None:
    first = _queued(cloud.table, url="https://example.org/secret-one")
    second = _queued(cloud.table, url="https://example.org/secret-two")
    leftover = cloud.tmp / "dense-reader-queue" / "old-item" / "audio.wav"
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"from a pass that was cut off")

    assert cloud.run() == {"processed": 2}
    assert cloud.item(first)["status"] == cloud.item(second)["status"] == "published" and len(cloud.published) == 2
    # The AI step and the speech are both paid for by the item.
    cost = float(cloud.item(first)["estimate_usd"])
    assert cost == pytest.approx(SpendLedger(cloud.table).item_spent_usd(first))
    services = {entry["service"] for (_, sk), entry in cloud.table.items.items() if sk.startswith(f"LEDGER#ITEM#{first}#")}
    assert services == {"bedrock", "polly"}
    # Working files are kept in the bucket, without the audio the bundle already has; the disk is left empty.
    saved = {key.removeprefix(f"work/{first}/") for key in cloud.s3.objects if key.startswith(f"work/{first}/")}
    assert {"policy.json", "source/document.spike.json", "prepared/preparation.json"} <= saved
    assert not any(name.endswith(".wav") for name in saved)
    assert list((cloud.tmp / "dense-reader-queue").iterdir()) == []
    logged = capsys.readouterr().out
    assert first in logged and "example.org" not in logged and "secret" not in logged


def test_errors_reach_the_reader_but_not_the_logs(cloud, capsys, monkeypatch) -> None:
    def refuse(url, slug, root):
        raise RuntimeError(f"Client error '403' for url '{url}'")

    monkeypatch.setattr(html_ingest, "ingest_html", refuse)
    item_id = _queued(cloud.table, url="https://example.org/secret")
    cloud.run()
    assert cloud.item(item_id)["status"] == "failed" and "example.org/secret" in cloud.item(item_id)["message"]
    logged = capsys.readouterr().out
    assert "RuntimeError" in logged and "secret" not in logged


def test_pdfs_wait_for_the_computer_which_picks_them_up(cloud, tmp_path) -> None:
    pdf = _queued(cloud.table, url="https://example.org/paper.pdf")
    web = _queued(cloud.table, url="https://example.org/essay")
    cloud.run()
    item = cloud.item(pdf)
    assert (item["status"], item["needs_computer"], item["message"]) == (
        "queued", True, "PDFs are prepared on the owner's computer")
    assert cloud.item(web)["status"] == "published"  # it does not hold up the queue
    before = dict(item)
    assert cloud.run() == {"processed": 0} and cloud.item(pdf) == before  # later passes leave it alone
    assert claim_next(cloud.table, "computer-1")["id"] == pdf


def test_invited_readers_wait_until_the_owner_allows_them(cloud, monkeypatch) -> None:
    friends = _queued(cloud.table, submitted_by=FRIEND)
    assert cloud.run() == {"processed": 0} and cloud.item(friends)["status"] == "queued"
    monkeypatch.setenv("READER_SUBS", FRIEND)
    assert cloud.run() == {"processed": 1} and cloud.item(friends)["status"] == "published"


def test_a_source_that_runs_out_of_time_continues_without_paying_twice(cloud, monkeypatch) -> None:
    item_id = _queued(cloud.table)
    speak = cloud.polly.synthesize_speech

    def slow(**request):
        cloud.time -= 500  # so there is time for one request, but not for a second
        return speak(**request)

    monkeypatch.setattr(cloud.polly, "synthesize_speech", slow, raising=False)
    cloud.run(seconds=640)
    item = cloud.item(item_id)
    assert (item["status"], item["passes"], item["work_saved"]) == ("queued", 1, True)
    assert item["message"] == "Partly prepared; it continues shortly"
    assert len(cloud.polly.requests) == 1 and not cloud.published
    assert sum(key.endswith(".wav") for key in cloud.s3.objects) == 1

    monkeypatch.setattr(cloud.polly, "synthesize_speech", speak, raising=False)
    cloud.run()
    item = cloud.item(item_id)
    assert item["status"] == "published" and len(cloud.bedrock.requests) == 1
    texts = [request["Text"] for request in cloud.polly.requests]
    assert len(texts) == len(set(texts)) == 3  # nothing was voiced, or asked of the model, twice
    assert float(item["estimate_usd"]) == pytest.approx(SpendLedger(cloud.table).item_spent_usd(item_id))


def test_no_new_source_starts_late_in_a_pass(cloud, monkeypatch) -> None:
    first, second = _queued(cloud.table, url="https://example.org/1"), _queued(cloud.table, url="https://example.org/2")
    ingest = html_ingest.ingest_html

    def slow(*args):
        cloud.time -= 350
        return ingest(*args)

    monkeypatch.setattr(html_ingest, "ingest_html", slow)
    assert cloud.run() == {"processed": 1}
    assert cloud.item(first)["status"] == "published" and cloud.item(second)["status"] == "queued"
    assert cloud.run() == {"processed": 1} and cloud.item(second)["status"] == "published"


def test_a_source_that_never_finishes_is_left_for_the_computer(cloud, monkeypatch, tmp_path) -> None:
    item_id = _queued(cloud.table)
    ingest = html_ingest.ingest_html

    def slow(*args):  # leaves time to voice the source in each pass, but never to publish it
        cloud.time -= 650
        return ingest(*args)

    monkeypatch.setattr(html_ingest, "ingest_html", slow)
    for number in range(1, queue_worker.MAX_PASSES + 1):
        cloud.run()
        assert cloud.item(item_id)["passes"] == number and "needs_computer" not in cloud.item(item_id)
    cloud.run()
    item = cloud.item(item_id)
    assert item["status"] == "queued" and item["needs_computer"] is True and "takes too long" in item["message"]

    # The computer continues from the saved files: the same audio and policy, and no new speech.
    requests = len(cloud.polly.requests)
    settings = QueueSettings(runs_dir=tmp_path / "runs", model=queue_worker.LUNA_MODEL,
                             policy_provider=queue_worker.LUNA_PROVIDER, owner_sub=OWNER)
    computer = Pipeline(cloud.session, settings, SpendLedger(cloud.table), content_bucket="b")
    process_queue(cloud.table, computer, settings, worker="computer-1", log=lambda _: None)
    assert cloud.item(item_id)["status"] == "published" and len(cloud.polly.requests) == requests
    assert len(cloud.bedrock.requests) == 1
    assert (tmp_path / "runs" / item_id / "prepared" / "audio" / "manifest.json").is_file()


def test_a_pass_that_was_cut_off_counts_when_it_is_taken_over(cloud) -> None:
    item_id = _queued(cloud.table, status="processing", claimed_at="2026-01-01T00:00:00.000+00:00",
                      claim_token="old", passes=Decimal(queue_worker.MAX_PASSES - 1))
    cloud.run()
    assert cloud.item(item_id)["passes"] == queue_worker.MAX_PASSES and cloud.item(item_id)["needs_computer"] is True


def test_a_source_too_large_for_the_disk_is_left_before_any_speech(cloud, monkeypatch) -> None:
    monkeypatch.setattr(queue_worker.shutil, "disk_usage", lambda path: SimpleNamespace(free=1_000))
    item_id = _queued(cloud.table)
    cloud.run()
    assert cloud.item(item_id)["needs_computer"] is True and not cloud.polly.requests


def test_failing_to_save_working_files_does_not_lose_the_result(cloud, monkeypatch, capsys) -> None:
    def broken(**_):
        raise OSError("no")

    monkeypatch.setattr(cloud.s3, "put_object", broken, raising=False)
    item_id = _queued(cloud.table)
    cloud.run()
    assert cloud.item(item_id)["status"] == "published" and "Working files were not saved: OSError" in capsys.readouterr().out


def test_saved_files_leave_out_what_can_be_rebuilt(tmp_path) -> None:
    kept = ["policy.json", "source/source/source.html", "prepared/audio/manifest.json"]
    audio = ["prepared/audio/unit-00000-abc.wav"]
    rebuilt = ["prepared/audio/gap-2s.wav", "prepared/audio/sections/section-000-default-abc.wav",
               "prepared/audio/unit-00001-abc.partial"]
    for name in kept + audio + rebuilt + ["prepared/images/block-1.png"]:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    assert sorted(files_to_save(tmp_path, published=True)) == sorted(kept)
    assert sorted(files_to_save(tmp_path, published=False)) == sorted(kept + audio + ["prepared/images/block-1.png"])


@pytest.mark.parametrize("name", ["../../escape.txt", "/escape.txt", "C:/escape.txt", "a\\..\\escape.txt"])
def test_saved_files_cannot_be_restored_outside_the_run(cloud, tmp_path, name) -> None:
    cloud.s3.objects[f"work/item/{name}"] = b"x"
    pipeline = Pipeline(cloud.session, QueueSettings(), SpendLedger(cloud.table), content_bucket="b")
    with pytest.raises(processing_queue.QueueFailure, match="unsafe"):
        pipeline.begin({"id": "item", "work_saved": True}, tmp_path / "runs" / "item")
    assert not list(tmp_path.rglob("escape.txt")) and not (tmp_path / "runs").exists()


def test_the_worker_package_imports_without_the_desktop_tools(tmp_path) -> None:
    for name, data in worker_package.project_files().items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(data)
    check = """
import sys
class Refuse:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {"docling", "docling_core", "playwright", "rapidocr", "onnxruntime", "torch"}:
            raise ImportError(f"{name} is not in the worker package")
sys.meta_path.insert(0, Refuse())
sys.path.insert(0, sys.argv[1])
from dense_reader import bedrock_model, html_ingest
from dense_reader.hosting import bundle, queue_worker
assert queue_worker.__file__.startswith(sys.argv[1]), queue_worker.__file__
print("ok")
"""
    done = subprocess.run([sys.executable, "-c", check, str(tmp_path)], capture_output=True, text=True, cwd=tmp_path)
    assert done.stdout.strip() == "ok", done.stderr


def test_the_worker_zip_depends_only_on_its_contents() -> None:
    files = worker_package.project_files()
    assert worker_package.zip_files(files) == worker_package.zip_files(dict(reversed(files.items())))
    with pytest.raises(RuntimeError, match="250 MB"):
        worker_package.zip_files({"big": bytes(worker_package.UNZIPPED_LIMIT + 1)})


def test_the_worker_is_deployed_only_when_it_is_turned_on(monkeypatch, tmp_path) -> None:
    readers = {"99999999-8888-7777-6666-555555555555": "R1"}
    parameters = lambda choice: deploy.worker_parameters({"CloudWorker": choice, "Readers": readers}, "releases/w.zip")  # noqa: E731
    assert parameters("owner") == {"WorkerCodeKey": "releases/w.zip", "WorkerReaderSubs": "", "WorkerState": "ENABLED"}
    assert parameters("all")["WorkerReaderSubs"] == next(iter(readers)) and parameters("all")["WorkerState"] == "ENABLED"
    assert parameters("paused")["WorkerState"] == "DISABLED"

    changes, uploads = [], []
    outputs = {"DeployBucket": "code"}
    monkeypatch.setattr(deploy, "existing_outputs", lambda cloudformation: outputs)
    monkeypatch.setattr(deploy, "deploy_stack", lambda session, settings, **keys: changes.append(keys) or outputs)
    monkeypatch.setattr(deploy, "upload_api_code", lambda session, bucket: "releases/api.zip")
    monkeypatch.setattr(deploy, "upload_worker_code", lambda session, bucket: uploads.append(bucket) or "releases/w.zip")
    session = SimpleNamespace(client=lambda name, **_: None)
    quiet = lambda line: None  # noqa: E731
    deploy.deploy(session, {}, log=quiet)
    assert changes[-1]["worker_key"] == "" and not uploads  # an ordinary deploy needs no worker role
    deploy.deploy(session, {"CloudWorker": "owner"}, log=quiet)
    assert changes[-1]["worker_key"] == "releases/w.zip" and uploads == ["code"]
    outputs["QueueWorker"] = "dense-reader-dev-queue-worker"
    with pytest.raises(RuntimeError, match="paused"):
        deploy.deploy(session, {}, log=quiet)


def test_the_stacks_worker_matches_the_handler_and_the_role_grants() -> None:
    from test_hosting import ACCOUNT, _load_roles

    roles = _load_roles()
    template = stack.template()
    resources = template["Resources"]
    function = resources["WorkerFunction"]["Properties"]
    assert function["FunctionName"] == roles.WORKER_FUNCTION and function["Role"]["Fn::Sub"].endswith(f"/{roles.WORKER}")
    assert function["Handler"] == f"{queue_worker.__name__}.handler" and function["ReservedConcurrentExecutions"] == 1
    assert (function["Timeout"], function["EphemeralStorage"]["Size"]) == (900, 4096)
    assert {"CONTENT_BUCKET", "STATE_TABLE", "OWNER_SUB", "READER_SUBS"} == set(function["Environment"]["Variables"])
    assert resources["WorkerSchedule"]["Properties"]["Name"] == roles.WORKER_SCHEDULE
    assert resources["WorkerLogGroup"]["Properties"]["LogGroupName"] == f"/aws/lambda/{roles.WORKER_FUNCTION}"
    assert template["Parameters"]["WorkerCodeKey"]["Default"] == ""
    worker = [name for name, resource in resources.items() if resource.get("Condition") == "HasWorker"]
    assert sorted(worker) == ["WorkerFunction", "WorkerInvokePermission", "WorkerLogGroup", "WorkerSchedule", "WorkerStarts"]
    rules = resources["ContentBucket"]["Properties"]["LifecycleConfiguration"]["Rules"]
    assert [rule["ExpirationInDays"] for rule in rules if rule.get("Prefix") == processing_queue.WORK_PREFIX] == [180]
    grants = json.dumps(roles.identity_policies(ACCOUNT)[roles.WORKER])
    assert queue_worker.LUNA_MODEL in grants and f"/{processing_queue.WORK_PREFIX}*" in grants
