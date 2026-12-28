import importlib.util
import io
import json
import re
import sys
import wave
from pathlib import Path

import pytest

from dense_reader.hosting import api, stack
from dense_reader.hosting.bundle import build_bundle, publish_bundle
from dense_reader.hosting.deploy import api_package
from dense_reader.hosting.site import build_site, content_security_policy
from dense_reader.models import Block, NarrationUnit, SourceRef, SpikeDocument
from dense_reader.player import player_payload
from dense_reader.section_tracks import build_section_tracks
from fakes import FakeTable

OWNER = "11111111-2222-3333-4444-555555555555"
FRIEND = "99999999-8888-7777-6666-555555555555"
ACCOUNT = "123456789012"


class NoSuchKey(Exception):
    pass


class FakeS3:
    exceptions = type("Exceptions", (), {"NoSuchKey": NoSuchKey})

    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    def get_object(self, Bucket, Key):  # noqa: N803 - boto3 names
        if Key not in self.objects:
            raise NoSuchKey(Key)
        return {"Body": io.BytesIO(self.objects[Key])}

    def generate_presigned_url(self, operation, Params, ExpiresIn):  # noqa: N803
        return f"https://content.test/{Params['Key']}?expires={ExpiresIn}"


def _event(route: str, sub: str = OWNER, document_id: str | None = None) -> dict:
    event = {"routeKey": route, "requestContext": {"authorizer": {"jwt": {"claims": {"sub": sub}}}}}
    if document_id is not None:
        event["pathParameters"] = {"documentId": document_id}
    return event


@pytest.fixture()
def library(monkeypatch):
    monkeypatch.setenv("CONTENT_BUCKET", "content-bucket")
    monkeypatch.setenv("OWNER_SUB", OWNER)
    monkeypatch.delenv("READER_SUBS", raising=False)
    catalog = {"documents": [{"id": "paper", "title": "Paper", "version": "abcdef0123456789"}]}
    bundle = {"data_path": "player-data.json", "objects": [{"path": "player-data.json"}, {"path": "audio/a.wav"}]}
    return FakeS3({
        "library/catalog.json": json.dumps(catalog).encode(),
        "documents/paper/abcdef0123456789/bundle.json": json.dumps(bundle).encode(),
    })


def _body(response: dict) -> dict:
    assert response["headers"]["cache-control"] == "no-store"
    return json.loads(response["body"])


def test_api_serves_only_the_owner_and_invited_readers(library, monkeypatch) -> None:
    table = FakeTable()
    response = api.handler(_event("GET /library", sub=FRIEND), s3=library, table=table)
    assert response["statusCode"] == 403 and "no access" in _body(response)["error"]
    response = api.handler(_event("GET /library"), s3=library, table=table)
    assert _body(response) == {"reader_sub": OWNER, "documents": [{"id": "paper", "title": "Paper", "version": "abcdef0123456789"}]}

    # An invited reader starts with an empty library: the owner's documents stay the owner's.
    monkeypatch.setenv("READER_SUBS", f"{FRIEND}, ")
    assert _body(api.handler(_event("GET /library", sub=FRIEND), s3=library, table=table)) == {"reader_sub": FRIEND, "documents": []}
    response = api.handler(_event("GET /documents/{documentId}", sub=FRIEND, document_id="paper"), s3=library, table=table)
    assert response["statusCode"] == 404


def test_deploys_wait_for_the_owners_reading_state_to_be_copied() -> None:
    from dense_reader.hosting.deploy import unmigrated_documents

    table = FakeTable()
    table.items[("DOC#paper", "NOTE#01")] = {"pk": "DOC#paper", "sk": "NOTE#01"}
    table.items[("DOC#essay", "POSITION")] = {"pk": "DOC#essay", "sk": "POSITION"}
    assert unmigrated_documents(table, OWNER, ["paper", "essay", "fresh"]) == ["paper", "essay"]
    copied = api.state_key(OWNER, "paper")
    table.items[(copied, "NOTE#01")] = {"pk": copied, "sk": "NOTE#01"}
    assert unmigrated_documents(table, OWNER, ["paper", "essay", "fresh"]) == ["essay"]


def test_partial_migration_and_later_intentional_deletion():
    from dense_reader.hosting.deploy import unmigrated_documents

    table = FakeTable()
    old = "DOC#paper"
    new = api.state_key(OWNER, "paper")
    for pk, sk, fields in [(old, "POSITION", {"revision": 2}), (old, "NOTE#1", {"text": "note"}),
                           (new, "POSITION", {"revision": 2})]:
        table.put_item(Item={"pk": pk, "sk": sk, **fields})
    assert unmigrated_documents(table, OWNER, ["paper"]) == ["paper"]
    table.put_item(Item={"pk": new, "sk": "NOTE#1", "text": "note"})
    table.items[new, "POSITION"]["revision"] = 1
    assert unmigrated_documents(table, OWNER, ["paper"]) == ["paper"]
    table.items[new, "POSITION"]["revision"] = 3
    assert unmigrated_documents(table, OWNER, ["paper"]) == []
    table.delete_item(Key={"pk": new, "sk": "NOTE#1"})
    assert unmigrated_documents(table, OWNER, ["paper"]) == []
    table.items[old, "POSITION"]["revision"] = 4
    with pytest.raises(RuntimeError, match="Legacy state changed"):
        unmigrated_documents(table, OWNER, ["paper"])


def test_api_signs_only_objects_listed_in_the_bundle(library) -> None:
    table = FakeTable()
    body = _body(api.handler(_event("GET /documents/{documentId}", document_id="paper"), s3=library, table=table))
    assert set(body["urls"]) == {"player-data.json", "audio/a.wav"}
    assert body["urls"]["audio/a.wav"].startswith("https://content.test/documents/paper/abcdef0123456789/audio/a.wav")
    for document_id in ["missing", "../library", "PAPER"]:
        response = api.handler(_event("GET /documents/{documentId}", document_id=document_id), s3=library, table=table)
        assert response["statusCode"] == 404


def test_api_without_owner_configuration_refuses_everyone(library, monkeypatch) -> None:
    monkeypatch.setenv("OWNER_SUB", "")
    monkeypatch.setenv("READER_SUBS", FRIEND)
    assert api.handler(_event("GET /library", sub=""), s3=library)["statusCode"] == 403
    assert api.handler(_event("GET /library", sub=FRIEND), s3=library)["statusCode"] == 403


def _load_roles():
    path = Path(__file__).resolve().parents[1] / "tools" / "create_aws_builder_roles.py"
    spec = importlib.util.spec_from_file_location("create_aws_builder_roles", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["create_aws_builder_roles"] = module
    spec.loader.exec_module(module)
    return module


def test_stack_is_private_has_no_iam_and_matches_the_role_grants() -> None:
    template = stack.template()
    resources = template["Resources"]
    assert not [name for name, resource in resources.items() if resource["Type"].startswith("AWS::IAM::")]
    assert len(json.dumps(template)) < 51_200  # inline TemplateBody limit
    roles = _load_roles()
    expected_buckets = set(roles.names("${AWS::AccountId}").values())
    buckets = {resource["Properties"]["BucketName"]["Fn::Sub"] for resource in resources.values() if resource["Type"] == "AWS::S3::Bucket"}
    assert buckets == expected_buckets
    for resource in resources.values():
        if resource["Type"] == "AWS::S3::Bucket":
            assert all(resource["Properties"]["PublicAccessBlockConfiguration"].values())
            assert resource["DeletionPolicy"] == "Retain"
    function = resources["ApiFunction"]["Properties"]
    assert function["FunctionName"] == stack.FUNCTION_NAME == "dense-reader-dev-api"
    assert function["Role"]["Fn::Sub"].endswith(f":role/{roles.RUNTIME}")
    assert resources["ApiLogGroup"]["Properties"]["LogGroupName"] == "/aws/lambda/dense-reader-dev-api"
    table = resources["StateTable"]
    assert table["Properties"]["TableName"] == stack.STATE_TABLE
    assert f"table/{stack.STATE_TABLE}" in json.dumps(roles.identity_policies(ACCOUNT)[roles.RUNTIME])
    assert table["DeletionPolicy"] == "Retain" and table["Properties"]["DeletionProtectionEnabled"] is True
    assert table["Properties"]["BillingMode"] == "PAY_PER_REQUEST"
    assert function["Environment"]["Variables"]["STATE_TABLE"] == {"Ref": "StateTable"}
    assert {resources[name]["Properties"]["RouteKey"] for name in stack.API_ROUTES} == set(stack.API_ROUTES.values())
    for name in stack.API_ROUTES:
        assert resources[name]["Properties"]["AuthorizationType"] == "JWT"
        assert resources[name]["Properties"]["AuthorizationScopes"] == [stack.SCOPE]
    client = resources["WebClient"]["Properties"]
    assert client["GenerateSecret"] is False and client["AllowedOAuthFlows"] == ["code"]
    assert stack.STACK_NAME == roles.APP_STACK


def test_api_package_is_reproducible() -> None:
    first, second = api_package(), api_package()
    assert first == second
    assert re.fullmatch(r"releases/api-[0-9a-f]{16}\.zip", first[0])


class FakeDeploySession:
    """A stack that may not exist yet, a code bucket, and every change set's CodeKey."""

    def __init__(self, outputs: dict | None) -> None:
        self.outputs = outputs
        self.uploads: list[str] = []
        self.change_sets: list[str] = []

    def client(self, service, region_name=None):
        return self

    def describe_stacks(self, StackName):  # noqa: N803 - boto3 names
        from botocore.exceptions import ClientError

        if self.outputs is None:
            raise ClientError({"Error": {"Code": "ValidationError", "Message": f"Stack with id {StackName} does not exist"}},
                              "DescribeStacks")
        return {"Stacks": [{"Outputs": [{"OutputKey": key, "OutputValue": value} for key, value in self.outputs.items()]}]}

    def put_object(self, Bucket, Key, Body, ContentType):  # noqa: N803
        assert self.outputs is not None and Bucket == self.outputs["DeployBucket"]
        self.uploads.append(Key)


def test_deploys_keep_the_api_up_once_the_stack_exists(monkeypatch) -> None:
    pytest.importorskip("botocore")
    from dense_reader.hosting import deploy

    def deploy_stack(session, settings, *, code_key="", worker_key="", log=print):
        session.change_sets.append(code_key)
        session.outputs = {**(session.outputs or {}), "DeployBucket": "deploy-bucket"}
        return session.outputs

    monkeypatch.setattr(deploy, "deploy_stack", deploy_stack)
    key = api_package()[0]

    # A new stack needs its code bucket before the API function can be created.
    new = FakeDeploySession(None)
    deploy.deploy(new, {}, log=lambda line: None)
    assert new.change_sets == ["", key] and new.uploads == [key]

    # Later deploys never run a change set without CodeKey, which would remove the API.
    existing = FakeDeploySession({"DeployBucket": "deploy-bucket", "ContentBucket": "content-bucket"})
    deploy.deploy(existing, {}, log=lambda line: None)
    assert existing.change_sets == [key] and existing.uploads == [key]

    # A first creation that stopped before making the bucket starts over at step 1.
    unfinished = FakeDeploySession({})
    deploy.deploy(unfinished, {}, log=lambda line: None)
    assert unfinished.change_sets == ["", key]


def _silent_wav(path: Path, seconds: float = 0.3) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * int(8000 * seconds))


def _run(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    source = SourceRef(source_kind="html", source_url="https://example.test/paper", locator="/p")
    blocks = [
        Block(id="block-0", order=0, kind="heading", text="Paper", source=source),
        Block(id="block-1", order=1, kind="paragraph", text="First. Second.", source=source),
        Block(id="block-2", order=2, kind="image", text="Figure", source=SourceRef(
            source_kind="html", source_url=source.source_url, locator="/img", attributes={"local_image_path": "images/fig.png"})),
    ]
    texts = [("block-0", "heading", "Paper"), ("block-1", "sentence", "First."), ("block-1", "sentence", "Second.")]
    units = []
    for index, (block_id, kind, text) in enumerate(texts):
        _silent_wav(run / "audio" / f"unit-{index}.wav")
        units.append({"unit_id": f"unit-{index}", "kind": kind, "text": text, "spoken_text": text, "block_id": block_id,
                      "audio_path": f"audio/unit-{index}.wav",
                      "source": {"source_kind": "html", "source_url": source.source_url, "locator": "/p", "attributes": {}}})
    (run / "images").mkdir()
    (run / "images" / "fig.png").write_bytes(b"\x89PNG fake")
    document = SpikeDocument(slug="paper", source_url=source.source_url, resolved_url=source.source_url, title="Paper",
                             blocks=blocks, narration_units=[
                                 NarrationUnit(id=u["unit_id"], order=i, kind=u["kind"], text=u["text"], spoken_text=u["text"],
                                               block_id=u["block_id"], source=source) for i, u in enumerate(units)])
    (run / "document.spike.json").write_text(json.dumps(document.to_dict()), encoding="utf-8")
    manifest = {"units": units}
    (run / "audio" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    build_section_tracks(manifest, run)
    return run


def test_bundle_lists_exactly_the_referenced_files(tmp_path) -> None:
    run = _run(tmp_path)
    (run / "audio" / "stray.wav").write_bytes(b"not referenced")
    bundle, files = build_bundle(run, "paper")
    paths = {item["path"] for item in bundle["objects"]}
    assert "player-data.json" in paths and "images/fig.png" in paths
    assert {f"audio/unit-{i}.wav" for i in range(3)} <= paths
    assert "audio/stray.wav" not in paths
    assert any(path.startswith("audio/sections/") for path in paths)
    assert build_bundle(run, "paper")[0]["version"] == bundle["version"]
    with pytest.raises(ValueError):
        build_bundle(run, "Paper ID")


def test_bundle_rejects_paths_outside_the_run(tmp_path) -> None:
    run = _run(tmp_path)
    manifest = json.loads((run / "audio" / "manifest.json").read_text(encoding="utf-8"))
    manifest["units"][0]["audio_path"] = "../outside.wav"
    _silent_wav(tmp_path / "outside.wav")
    (run / "audio" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Unsafe"):
        build_bundle(run, "paper")


class RecordingS3:
    def __init__(self) -> None:
        self.puts: list[dict] = []
        self.objects: dict[str, tuple[bytes, str]] = {}

    def head_object(self, Bucket, Key):  # noqa: N803
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {"ContentLength": len(self.objects[Key][0])}

    def get_object(self, Bucket, Key):  # noqa: N803
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        body, etag = self.objects[Key]
        return {"Body": io.BytesIO(body), "ETag": etag}

    def put_object(self, Bucket, Key, Body, **extra):  # noqa: N803
        self.puts.append({"Key": Key, **{k: v for k, v in extra.items() if k in {"IfMatch", "IfNoneMatch"}}})
        self.objects[Key] = (Body, f'"etag-{len(self.puts)}"')


def test_publish_uploads_objects_then_manifest_then_catalog(tmp_path) -> None:
    bundle, files = build_bundle(_run(tmp_path), "paper")
    s3 = RecordingS3()
    first = publish_bundle(s3, "content", bundle, files)
    keys = [put["Key"] for put in s3.puts]
    assert keys[-2:] == [f"documents/paper/{bundle['version']}/bundle.json", "library/catalog.json"]
    assert s3.puts[-1]["IfNoneMatch"] == "*"
    assert first["uploaded"] == len(bundle["objects"])

    second = publish_bundle(s3, "content", bundle, files)
    assert second["uploaded"] == 0 and second["already_present"] == len(bundle["objects"])
    assert "IfMatch" in s3.puts[-1]
    catalog = json.loads(s3.objects["library/catalog.json"][0])
    assert [entry["id"] for entry in catalog["documents"]] == ["paper"]


CONFIG = {
    "apiEndpoint": "https://api.test",
    "signInDomain": "https://auth.test",
    "clientId": "client-123",
    "redirectUri": "https://reader.test/",
    "scope": "openid dense-reader/read",
    "contentOrigin": "https://content.test",
}


def test_site_page_runs_no_inline_script_and_limits_connections(tmp_path) -> None:
    csp = content_security_policy(CONFIG)
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert "script-src 'self'" in csp
    assert "connect-src https://api.test https://auth.test https://content.test" in csp
    files = {path.name: path for path in build_site(tmp_path, CONFIG)}
    page = files["index.html"].read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)", page)
    assert "<style" not in page
    assert json.loads(files["config.js"].read_text(encoding="utf-8").split("=", 1)[1].rstrip().rstrip(";")) == CONFIG


def test_hosted_shell_signs_in_with_pkce_and_starts_the_player(tmp_path) -> None:
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlparse

    from dense_reader.capture import installed_browser

    browser_path = installed_browser()
    if browser_path is None:
        pytest.skip("needs an installed Edge or Chrome")
    from playwright.sync_api import sync_playwright

    bundle, files = build_bundle(_run(tmp_path), "paper")
    content = {
        f"/documents/paper/{bundle['version']}/{path}": (source if isinstance(source, bytes) else source.read_bytes())
        for path, source in files.items()
    }
    site = {f"/{path.name}": path.read_bytes() for path in build_site(tmp_path / "site", CONFIG)}
    state = {"challenge": None, "grants": [], "api_auth": set(), "content": []}
    cors = {"Access-Control-Allow-Origin": "https://reader.test"}

    def handle(route, request):
        url = urlparse(request.url)
        origin = f"{url.scheme}://{url.netloc}"
        if origin == "https://reader.test":
            body = site.get("/index.html" if url.path == "/" else url.path)
            kind = "text/html" if url.path == "/" else ("text/css" if url.path.endswith(".css") else "text/javascript")
            return route.fulfill(status=200 if body else 404, body=body or b"", content_type=kind)
        if url.geturl().startswith("https://auth.test/oauth2/authorize"):
            query = parse_qs(url.query)
            assert query["code_challenge_method"] == ["S256"] and query["client_id"] == ["client-123"]
            state["challenge"] = query["code_challenge"][0]
            location = f"https://reader.test/?code=one-time-code&state={query['state'][0]}"
            return route.fulfill(status=302, headers={"Location": location})
        if url.geturl() == "https://auth.test/oauth2/token":
            form = parse_qs(request.post_data)
            state["grants"].append(form["grant_type"][0])
            if form["grant_type"] == ["authorization_code"]:
                digest = hashlib.sha256(form["code_verifier"][0].encode()).digest()
                assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == state["challenge"]
                assert form["code"] == ["one-time-code"]
                tokens = {"access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 3600}
            else:
                assert form["refresh_token"] == ["refresh-1"]
                tokens = {"access_token": "access-2", "expires_in": 3600}
            return route.fulfill(status=200, body=json.dumps(tokens), content_type="application/json",
                                 headers={"Access-Control-Allow-Origin": "*"})
        if origin == "https://api.test":
            if request.method == "OPTIONS":
                return route.fulfill(status=204, headers={**cors, "Access-Control-Allow-Headers": "authorization",
                                                           "Access-Control-Allow-Methods": "GET"})
            state["api_auth"].add(request.headers.get("authorization"))
            if url.path == "/library":
                body = {"reader_sub": OWNER, "documents": [{"id": "paper", "title": "Paper", "version": bundle["version"]}]}
            else:
                body = {"id": "paper", "title": "Paper", "version": bundle["version"], "data_path": "player-data.json",
                        "expires_in": 3600, "urls": {item["path"]: f"https://content.test/documents/paper/{bundle['version']}/{item['path']}"
                                                     for item in bundle["objects"]}}
            return route.fulfill(status=200, body=json.dumps(body), content_type="application/json", headers=cors)
        if origin == "https://content.test":
            state["content"].append(url.path)
            return route.fulfill(status=200, body=content[url.path], headers=cors)
        return route.abort()

    with sync_playwright() as playwright:
        launched = playwright.chromium.launch(executable_path=str(browser_path), headless=True)
        page = launched.new_page()
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.on("console", lambda message: problems.append(message.text) if "Content Security Policy" in message.text else None)
        page.route("**/*", handle)
        page.goto("https://reader.test/")
        page.locator("#account-button", has_text="Sign in").click()
        page.wait_for_selector(".passage")
        assert page.url == "https://reader.test/"  # the one-time code is removed from the address
        assert page.locator(".passage").count() == 3
        assert page.evaluate("localStorage.getItem('dense-reader:refresh-token')") == "refresh-1"
        assert page.locator("#account-status").inner_text() == "Signed in"
        page.wait_for_function("document.querySelector('#audio').readyState >= 1")

        page.reload()  # a browser restart keeps the sign-in through the stored refresh token
        page.wait_for_selector(".passage")
        assert state["grants"] == ["authorization_code", "refresh_token"]
        assert state["api_auth"] == {"Bearer access-1", "Bearer access-2"}
        assert any(path.endswith(".wav") for path in state["content"])
        assert not problems, problems
        launched.close()



def _state_event(route: str, *, body=None, note_id=None, document_id="paper", sub=OWNER) -> dict:
    event = _event(route, sub=sub, document_id=document_id)
    if note_id is not None:
        event["pathParameters"]["noteId"] = note_id
    if body is not None:
        event["body"] = json.dumps(body)
    return event


ANCHOR = {"version": "abcdef0123456789", "unit_id": "unit-00072", "unit_index": 72, "block_id": "block-00031",
          "sentence": "The encoder returns E."}
POSITION = {**ANCHOR, "mode": "continuous", "device": "phone", "saved_at": "2026-11-16T10:00:00.000+00:00"}


def test_position_saves_refuse_to_overwrite_a_newer_save(library) -> None:
    table = FakeTable()

    def call(route, **kwargs):
        response = api.handler(_state_event(route, **kwargs), s3=library, table=table)
        return response["statusCode"], json.loads(response.get("body") or "null")

    assert call("GET /documents/{documentId}/position") == (200, {"position": None, "revision": 0})
    assert call("PUT /documents/{documentId}/position", body={"position": POSITION, "revision": 0}) == (200, {"revision": 1})
    # A second device that still believes there is no saved position is refused and told the newer one.
    other = {**POSITION, "unit_index": 3, "device": "computer"}
    status, body = call("PUT /documents/{documentId}/position", body={"position": other, "revision": 0})
    assert status == 409 and body == {"position": POSITION, "revision": 1}
    assert call("PUT /documents/{documentId}/position", body={"position": other, "revision": 1}) == (200, {"revision": 2})
    assert call("GET /documents/{documentId}/position") == (200, {"position": other, "revision": 2})

    for bad in [{"position": {**POSITION, "mode": "fast"}, "revision": 2}, {"position": POSITION, "revision": -1},
                {"position": {**POSITION, "sentence": "x" * 5000}, "revision": 2}]:
        assert call("PUT /documents/{documentId}/position", body=bad)[0] == 400
    event = _state_event("PUT /documents/{documentId}/position")
    event["body"] = "not json"
    assert api.handler(event, s3=library, table=table)["statusCode"] == 400


def test_notes_can_be_added_listed_edited_and_deleted(library) -> None:
    table = FakeTable()

    def call(route, **kwargs):
        response = api.handler(_state_event(route, **kwargs), s3=library, table=table)
        return response["statusCode"], json.loads(response.get("body") or "null")

    status, created = call("POST /documents/{documentId}/notes",
                           body={"kind": "feedback", "text": "Make replay bigger.", "anchor": ANCHOR})
    assert status == 201
    note = created["note"]
    assert re.fullmatch(r"[0-9a-f]{32}", note["id"]) and note["anchor"] == ANCHOR
    call("POST /documents/{documentId}/notes", body={"kind": "research", "text": "Compare with CoT work.", "anchor": ANCHOR})

    status, listed = call("GET /documents/{documentId}/notes")
    assert status == 200 and [item["kind"] for item in listed["notes"]] == ["feedback", "research"]

    status, edited = call("PATCH /documents/{documentId}/notes/{noteId}", note_id=note["id"],
                          body={"kind": "research", "text": "Now a research note."})
    assert status == 200 and edited["note"]["text"] == "Now a research note." and edited["note"]["kind"] == "research"
    assert edited["note"]["created_at"] == note["created_at"]

    assert call("DELETE /documents/{documentId}/notes/{noteId}", note_id=note["id"])[0] == 204
    assert call("DELETE /documents/{documentId}/notes/{noteId}", note_id=note["id"])[0] == 404
    assert call("PATCH /documents/{documentId}/notes/{noteId}", note_id="0" * 32, body={"text": "x"})[0] == 404
    assert call("PATCH /documents/{documentId}/notes/{noteId}", note_id="../x", body={"text": "x"})[0] == 404
    assert len(call("GET /documents/{documentId}/notes")[1]["notes"]) == 1

    for bad in [{"kind": "todo", "text": "x", "anchor": ANCHOR}, {"kind": "research", "text": "", "anchor": ANCHOR},
                {"kind": "research", "text": "x" * 10_001, "anchor": ANCHOR}, {"kind": "research", "text": "x"}]:
        assert call("POST /documents/{documentId}/notes", body=bad)[0] == 400


def test_reading_state_is_for_readers_and_published_documents(library) -> None:
    table = FakeTable()
    assert api.handler(_state_event("GET /documents/{documentId}/notes", sub="someone"), s3=library, table=table)["statusCode"] == 403
    assert api.handler(_state_event("GET /documents/{documentId}/notes", document_id="unpublished"), s3=library, table=table)["statusCode"] == 404
    assert table.items == {}



def test_hosted_reader_syncs_position_and_notes(tmp_path) -> None:
    from urllib.parse import urlparse

    from dense_reader.capture import installed_browser

    browser_path = installed_browser()
    if browser_path is None:
        pytest.skip("needs an installed Edge or Chrome")
    from playwright.sync_api import sync_playwright

    bundle, files = build_bundle(_run(tmp_path), "paper")
    version = bundle["version"]
    content = {f"/documents/paper/{version}/{path}": (source if isinstance(source, bytes) else source.read_bytes())
               for path, source in files.items()}
    site = {f"/{path.name}": path.read_bytes() for path in build_site(tmp_path / "site", CONFIG)}
    elsewhere = {"version": version, "unit_id": "unit-2", "unit_index": 2, "block_id": "block-1", "sentence": "Second.",
                 "mode": "manual", "device": "computer", "saved_at": "2030-01-01T00:00:00.000Z"}
    server = {"reader": OWNER, "revision": 1, "position": elsewhere, "notes": [], "puts": [], "posts": []}
    cors = {"Access-Control-Allow-Origin": "https://reader.test"}

    def handle(route, request):
        url = urlparse(request.url)
        origin = f"{url.scheme}://{url.netloc}"
        if origin == "https://reader.test":
            body = site.get("/index.html" if url.path == "/" else url.path)
            kind = "text/html" if url.path == "/" else ("text/css" if url.path.endswith(".css") else "text/javascript")
            return route.fulfill(status=200 if body else 404, body=body or b"", content_type=kind)
        if url.geturl() == "https://auth.test/oauth2/token":
            return route.fulfill(status=200, body=json.dumps({"access_token": "access", "expires_in": 3600}),
                                 content_type="application/json", headers={"Access-Control-Allow-Origin": "*"})
        if origin == "https://content.test":
            return route.fulfill(status=200, body=content[url.path], headers=cors)
        if origin != "https://api.test":
            return route.abort()
        if request.method == "OPTIONS":
            return route.fulfill(status=204, headers={**cors, "Access-Control-Allow-Headers": "authorization, content-type",
                                                       "Access-Control-Allow-Methods": "GET, PUT, POST, PATCH, DELETE"})

        def reply(status, body=None):
            return route.fulfill(status=status, body="" if body is None else json.dumps(body),
                                 content_type="application/json", headers=cors)

        path, method = url.path, request.method
        if path == "/library":
            return reply(200, {"reader_sub": server["reader"], "documents": [{"id": "paper", "title": "Paper", "version": version}]})
        if path == "/documents/paper":
            return reply(200, {"id": "paper", "title": "Paper", "version": version, "data_path": "player-data.json",
                               "expires_in": 3600, "urls": {item["path"]: f"https://content.test/documents/paper/{version}/{item['path']}"
                                                            for item in bundle["objects"]}})
        if path == "/documents/paper/position" and method == "GET":
            return reply(200, {"position": server["position"], "revision": server["revision"]})
        if path == "/documents/paper/position" and method == "PUT":
            body = json.loads(request.post_data)
            server["puts"].append(body)
            if body["revision"] != server["revision"]:
                return reply(409, {"position": server["position"], "revision": server["revision"]})
            server["revision"] += 1
            server["position"] = body["position"]
            return reply(200, {"revision": server["revision"]})
        if path == "/documents/paper/notes" and method == "GET":
            return reply(200, {"notes": server["notes"]})
        if path == "/documents/paper/notes" and method == "POST":
            body = json.loads(request.post_data)
            server["posts"].append(body)
            note = {**body, "id": "a" * 32, "created_at": "2030-01-02T00:00:00Z", "updated_at": "2030-01-02T00:00:00Z"}
            server["notes"].append(note)
            return reply(201, {"note": note})
        return reply(404, {"error": "not found"})

    with sync_playwright() as playwright:
        launched = playwright.chromium.launch(executable_path=str(browser_path), headless=True,
                                              args=["--autoplay-policy=no-user-gesture-required"])
        page = launched.new_page()
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.add_init_script("localStorage.setItem('dense-reader:refresh-token', 'refresh')")
        page.route("**/*", handle)
        page.goto("https://reader.test/")
        page.wait_for_selector(".passage.active")

        # A fresh browser starts where the other device left off.
        assert page.locator(".passage.active").get_attribute("data-index") == "2"

        page.locator("#note").click()
        page.locator("dialog.note-editor textarea").fill("Check this claim.")
        page.locator("dialog.note-editor [data-action=save]").click()
        page.wait_for_selector('[data-notes-for="2"] .note-entry')
        [posted] = server["posts"]
        assert posted["kind"] == "research"
        assert posted["anchor"] == {"version": version, "unit_id": "unit-2", "unit_index": 2, "block_id": "block-1",
                                    "sentence": "Second."}

        # The position is saved shortly after the page settles, replacing revision 1.
        page.wait_for_timeout(4500)
        assert server["puts"][0]["revision"] == 1 and server["revision"] == 2

        # Another device saves meanwhile; the next save here is refused and the reader chooses.
        server["revision"] = 3
        server["position"] = {**elsewhere, "unit_id": "unit-0", "unit_index": 0, "block_id": "block-0", "sentence": "Paper",
                              "device": "phone", "saved_at": "2030-01-03T00:00:00.000Z"}
        page.locator('.passage[data-index="1"]').click()
        page.locator("#play").click()
        page.wait_for_selector("#resume:not([hidden])")
        assert "On your phone you were at sentence 1" in page.locator("#resume-text").inner_text()
        page.locator("#resume-go").click()
        assert page.locator(".passage.active").get_attribute("data-index") == "0"
        assert not problems, problems
        # The next account on the same browser opens this shared document fresh.
        page.locator('.passage[data-index="2"]').click()
        page.wait_for_selector('.passage.active[data-index="2"]')
        server.update(reader=FRIEND, position=None, revision=0, notes=[])
        page.reload()
        page.wait_for_selector('.passage.active[data-index="0"]')
        assert page.evaluate("reader => localStorage.getItem('dense-reader:last-document:' + reader)", FRIEND) == "paper"
        launched.close()



def test_notes_export_as_markdown_by_kind_and_reader() -> None:
    from dense_reader.hosting.notes_export import fetch_notes, readers_to_export, render_markdown

    table = FakeTable()
    notes_by_reader = {OWNER: [("feedback", "Replay should be bigger."), ("research", "Check Roger 2023.")],
                       FRIEND: [("feedback", "Table gap too short.\nMaybe 10 s."), ("research", "Private thought.")]}
    for number, (sub, kind, text) in enumerate((sub, kind, text) for sub, notes in notes_by_reader.items()
                                               for kind, text in notes):
        note_id = f"{number:032x}"
        pk = api.state_key(sub, "paper")
        table.items[(pk, f"NOTE#{note_id}")] = {
            "pk": pk, "sk": f"NOTE#{note_id}", "id": note_id, "kind": kind, "text": text,
            "anchor": {**ANCHOR, "unit_index": 10 + number}, "created_at": f"2030-01-0{number + 1}T09:30:00.000+00:00",
            "updated_at": f"2030-01-0{number + 1}T09:30:00.000+00:00",
        }
    labels = {OWNER: "owner", FRIEND: "R1"}

    def export(kind, reader=None):
        chosen = readers_to_export(labels, kind, reader)
        notes = [{**note, "reader": label} for sub, label in chosen.items() for note in fetch_notes(table, sub, "paper")]
        return render_markdown("Paper", "paper", kind, notes)

    # Feedback comes from every reader, labelled; research notes only from the owner unless a reader is named.
    markdown = export("feedback")
    assert markdown.startswith("# Feedback notes: Paper\n")
    assert "2 notes, oldest first, from R1, owner." in markdown
    assert "## Sentence 11 · owner · 2030-01-01 09:30 UTC" in markdown and "## Sentence 13 · R1 ·" in markdown
    assert "Check Roger" not in markdown and "Private thought" not in markdown
    assert "> The encoder returns E." in markdown and "Table gap too short.\nMaybe 10 s." in markdown
    assert "Private thought" not in export("research") and "Check Roger" in export("research")
    assert "Private thought" not in export("all") and "## Sentence 12 · owner · research" in export("all")
    assert "Private thought" in export("research", "R1") and "Check Roger" not in export("research", "R1")
    with pytest.raises(ValueError, match="No reader is labelled"):
        readers_to_export(labels, "feedback", "someone")
    # Without reader labels, headings keep their earlier form.
    plain = render_markdown("Paper", "paper", "feedback", fetch_notes(table, OWNER, "paper"))
    assert "## Sentence 11 · 2030-01-01 09:30 UTC" in plain and plain.count("## Sentence") == 1


def test_hosted_library_queues_sources_and_opens_documents(tmp_path) -> None:
    from urllib.parse import urlparse

    from dense_reader.capture import installed_browser

    browser_path = installed_browser()
    if browser_path is None:
        pytest.skip("needs an installed Edge or Chrome")
    from playwright.sync_api import sync_playwright

    bundle, files = build_bundle(_run(tmp_path), "paper")
    version = bundle["version"]
    content = {f"/documents/paper/{version}/{path}": (source if isinstance(source, bytes) else source.read_bytes())
               for path, source in files.items()}
    site = {f"/{path.name}": path.read_bytes() for path in build_site(tmp_path / "site", CONFIG)}
    cors = {"Access-Control-Allow-Origin": "https://reader.test"}
    failed = {"id": "f" * 32, "url": "https://example.org/blocked", "kind": "web", "status": "failed",
              "message": "Capture failed: the site answered 403", "submitted_at": "t", "updated_at": "t"}
    waiting = {"id": "e" * 32, "url": "https://example.org/long", "kind": "web", "status": "needs_approval",
               "message": "Speech would cost about $2.50, above your $2.00 per-document limit; the owner can approve it",
               "submitted_at": "t", "updated_at": "t"}
    server = {"items": [failed, waiting], "calls": [], "deny": False, "full": True, "reader": OWNER}

    def handle(route, request):
        url = urlparse(request.url)
        origin = f"{url.scheme}://{url.netloc}"
        if origin == "https://reader.test":
            body = site.get("/index.html" if url.path == "/" else url.path)
            kind = "text/html" if url.path == "/" else ("text/css" if url.path.endswith(".css") else "text/javascript")
            return route.fulfill(status=200 if body else 404, body=body or b"", content_type=kind)
        if url.geturl() == "https://auth.test/oauth2/token":
            return route.fulfill(status=200, body=json.dumps({"access_token": "access", "expires_in": 3600}),
                                 content_type="application/json", headers={"Access-Control-Allow-Origin": "*"})
        if origin == "https://content.test":
            return route.fulfill(status=200, body=content[url.path], headers=cors)
        if origin != "https://api.test":
            return route.abort()
        if request.method == "OPTIONS":
            return route.fulfill(status=204, headers={**cors, "Access-Control-Allow-Headers": "authorization, content-type",
                                                       "Access-Control-Allow-Methods": "GET, PUT, POST, PATCH, DELETE"})

        def reply(status, body=None):
            return route.fulfill(status=status, body="" if body is None else json.dumps(body),
                                 content_type="application/json", headers=cors)

        path, method = url.path, request.method
        server["calls"].append((method, path, request.post_data))
        if server["deny"]:
            return reply(403, {"error": "This account has no access to the library"})
        if path == "/library":
            return reply(200, {"reader_sub": server["reader"], "documents": [{"id": "paper", "title": "Paper", "version": version},
                                             {"id": "essay", "title": "Essay", "version": version}]})
        if path == "/queue" and method == "GET":
            return reply(200, {"items": server["items"], "can_approve": False})
        if path == "/queue" and method == "POST":
            address = json.loads(request.post_data)["url"]
            if not address.startswith("https://"):
                return reply(400, {"error": "url must be an http or https web address"})
            item = {"id": "a" * 32, "url": address, "kind": "arxiv", "status": "queued", "submitted_at": "t",
                    "updated_at": "t"}
            server["items"].insert(0, item)
            return reply(201, {"item": item})
        if path == f"/queue/{failed['id']}" and method == "PATCH":
            if server["full"]:
                return reply(409, {"error": "You already have 3 sources waiting"})
            failed.update(status="queued")
            failed.pop("message")
            return reply(200, {"item": failed})
        if path == "/documents/paper":
            return reply(200, {"id": "paper", "title": "Paper", "version": version, "data_path": "player-data.json",
                               "expires_in": 3600, "urls": {item["path"]: f"https://content.test/documents/paper/{version}/{item['path']}"
                                                            for item in bundle["objects"]}})
        if path == "/documents/paper/position":
            return reply(200, {"position": None, "revision": 0})
        if path == "/documents/paper/notes":
            return reply(200, {"notes": []})
        return reply(404, {"error": "not found"})

    with sync_playwright() as playwright:
        launched = playwright.chromium.launch(executable_path=str(browser_path), headless=True)
        page = launched.new_page()
        problems: list[str] = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.on("console", lambda message: problems.append(message.text) if "Content Security Policy" in message.text else None)
        page.add_init_script("localStorage.setItem('dense-reader:refresh-token', 'refresh')")
        page.route("**/*", handle)

        # With two documents and none opened on this device yet, the library shows.
        page.goto("https://reader.test/")
        page.wait_for_selector("#queue-list .queue-item")
        assert page.locator("#document-list a").all_inner_texts() == ["Paper", "Essay"]
        failed_row = page.locator('.queue-item[data-status="failed"]')
        assert "Failed · Capture failed: the site answered 403" in failed_row.inner_text()
        assert failed_row.locator("a.queue-source").get_attribute("rel") == "noreferrer"
        # A reader who cannot approve sees why the source waits, but no Approve button.
        waiting_row = page.locator('.queue-item[data-status="needs_approval"]')
        assert "the owner can approve it" in waiting_row.inner_text()
        assert waiting_row.locator("button", has_text="Approve").count() == 0

        # A refused address is explained; a good one is added and shown as waiting.
        page.locator("#source-url").fill("ftp://example.org/x")
        page.locator("#add-source button").click()
        page.locator("#add-result", has_text="Not added").wait_for()
        page.locator("#source-url").fill("https://arxiv.org/abs/2310.18512")
        page.locator("#add-source button").click()
        page.locator("#add-result", has_text="Added").wait_for()
        page.wait_for_selector('.queue-item[data-status="queued"]')
        assert page.locator(".queue-item").first.locator(".queue-status").inner_text() == "Waiting"
        assert page.locator("#source-url").input_value() == ""

        failed_row.locator("button", has_text="Retry").click()
        page.locator("#queue-note", has_text="3 sources waiting").wait_for()
        server["full"] = False
        failed_row.locator("button", has_text="Retry").click()
        page.locator('.queue-item[data-status="queued"]').nth(1).wait_for()
        assert [json.loads(data) for method, path, data in server["calls"]
                if method == "PATCH" and path == f"/queue/{failed['id']}"] == [{"action": "retry"}] * 2

        # Opening a document shows the player with a way back to the library; a bare
        # address then reopens that document on this device.
        page.locator("#document-list a", has_text="Paper").click()
        page.wait_for_selector(".passage")
        assert page.locator("#library").is_hidden()
        assert page.locator("#library-button").is_visible()
        page.goto("https://reader.test/")
        page.wait_for_selector(".passage")
        page.locator("#library-button").click()
        page.wait_for_selector("#queue-list .queue-item")

        server["reader"] = FRIEND
        page.goto("https://reader.test/")
        page.wait_for_selector("#document-list a")
        assert page.locator("#library").is_visible()

        # An account the API does not accept is told so and can sign out.
        server["deny"] = True
        page.reload()
        page.locator("#account-status", has_text="no access").wait_for()
        assert page.locator("#account-button").inner_text() == "Sign out"
        assert not problems, problems
        launched.close()
