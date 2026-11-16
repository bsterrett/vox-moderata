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

OWNER = "11111111-2222-3333-4444-555555555555"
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
    catalog = {"documents": [{"id": "paper", "title": "Paper", "version": "abcdef0123456789"}]}
    bundle = {"data_path": "player-data.json", "objects": [{"path": "player-data.json"}, {"path": "audio/a.wav"}]}
    return FakeS3({
        "library/catalog.json": json.dumps(catalog).encode(),
        "documents/paper/abcdef0123456789/bundle.json": json.dumps(bundle).encode(),
    })


def _body(response: dict) -> dict:
    assert response["headers"]["cache-control"] == "no-store"
    return json.loads(response["body"])


def test_api_serves_only_the_owner(library) -> None:
    assert api.handler(_event("GET /library", sub="someone-else"), s3=library)["statusCode"] == 403
    response = api.handler(_event("GET /library"), s3=library)
    assert _body(response) == {"documents": [{"id": "paper", "title": "Paper", "version": "abcdef0123456789"}]}


def test_api_signs_only_objects_listed_in_the_bundle(library) -> None:
    body = _body(api.handler(_event("GET /documents/{documentId}", document_id="paper"), s3=library))
    assert set(body["urls"]) == {"player-data.json", "audio/a.wav"}
    assert body["urls"]["audio/a.wav"].startswith("https://content.test/documents/paper/abcdef0123456789/audio/a.wav")
    for document_id in ["missing", "../library", "PAPER"]:
        response = api.handler(_event("GET /documents/{documentId}", document_id=document_id), s3=library)
        assert response["statusCode"] == 404


def test_api_without_owner_configuration_refuses_everyone(library, monkeypatch) -> None:
    monkeypatch.setenv("OWNER_SUB", "")
    assert api.handler(_event("GET /library", sub=""), s3=library)["statusCode"] == 403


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
    for name in ("LibraryRoute", "DocumentRoute"):
        assert resources[name]["Properties"]["AuthorizationType"] == "JWT"
        assert resources[name]["Properties"]["AuthorizationScopes"] == [stack.SCOPE]
    client = resources["WebClient"]["Properties"]
    assert client["GenerateSecret"] is False and client["AllowedOAuthFlows"] == ["code"]
    assert stack.STACK_NAME == roles.APP_STACK


def test_api_package_is_reproducible() -> None:
    first, second = api_package(), api_package()
    assert first == second
    assert re.fullmatch(r"releases/api-[0-9a-f]{16}\.zip", first[0])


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
                body = {"documents": [{"id": "paper", "title": "Paper", "version": bundle["version"]}]}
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
