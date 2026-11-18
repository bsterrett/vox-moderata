import socket

import httpx
import pytest

from dense_reader import capture, network_guard
from dense_reader.network_guard import BlockedAddress, public_addresses, public_only

ADDRESSES = {
    "example.org": ["93.184.215.14"],
    "intranet.example.org": ["10.0.0.5"],
    "mapped.example.org": ["::ffff:192.168.1.1"],
    "both.example.org": ["93.184.215.14", "127.0.0.1"],
    "metadata.example.org": ["169.254.169.254"],
}


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    def resolve(host, port, type=0):  # noqa: A002 - socket.getaddrinfo's name
        if host not in ADDRESSES:
            raise socket.gaierror("unknown host")
        return [(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
                for address in ADDRESSES[host]]

    monkeypatch.setattr(network_guard, "resolve", resolve)


def test_only_hosts_on_the_public_internet_pass() -> None:
    public_addresses(httpx.URL("https://example.org/paper.pdf"))
    for url in ["http://intranet.example.org/", "http://mapped.example.org/", "http://both.example.org/",
                "http://metadata.example.org/latest", "http://router.lan/", "http://localhost:8080/",
                "ftp://example.org/x", "https://unknown.example.org/"]:
        with pytest.raises(BlockedAddress):
            public_addresses(httpx.URL(url))


def _transport(seen: list[tuple]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers["host"], request.extensions.get("sni_hostname")))
        if request.url.path == "/figure.png":
            return httpx.Response(302, headers={"location": "http://intranet.example.org/admin"})
        if request.url.path == "/moved":
            return httpx.Response(301, headers={"location": "/final"})
        if request.url.path == "/loop":
            return httpx.Response(302, headers={"location": "/loop"})
        return httpx.Response(200, content=b"0123456789" * 3)

    return httpx.MockTransport(handle)


def test_downloads_check_every_redirect_step(tmp_path) -> None:
    seen: list[tuple] = []
    with public_only():
        # A figure that redirects into the home network is refused before the request is made.
        with pytest.raises(BlockedAddress):
            capture.capture_url("https://example.org/figure.png", tmp_path / "figure.png", transport=_transport(seen))
        assert seen == [("93.184.215.14", "example.org", "example.org")]
        metadata = capture.capture_url("https://example.org/moved", tmp_path / "moved.bin", transport=_transport(seen))
        assert metadata.resolved_url == "https://example.org/final" and metadata.byte_length == 30
        with pytest.raises(ValueError, match="redirected more than"):
            capture.capture_url("https://example.org/loop", tmp_path / "loop.bin", transport=_transport(seen))
    assert not (tmp_path / "figure.png").exists()


def test_downloads_stop_at_the_size_limit(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(capture, "MAX_BYTES", 20)
    with pytest.raises(ValueError, match="larger than"):
        capture.capture_url("https://example.org/big", tmp_path / "big.bin", transport=_transport([]))


def test_head_uses_the_same_pinned_connection_and_redirect_policy():
    seen = []
    with public_only(), pytest.raises(BlockedAddress):
        with network_guard.open_response("HEAD", "https://example.org/figure.png", headers={}, timeout=5,
                                         transport=_transport(seen)):
            pytest.fail("Unexpected response")
    assert seen == [("93.184.215.14", "example.org", "example.org")]


def test_queued_rendering_stops_before_launching_browser(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "installed_browser", lambda: pytest.fail("browser lookup"))
    with public_only(), pytest.raises(BlockedAddress, match="review it manually"):
        capture.capture_rendered_url("https://example.org/article", tmp_path / "rendered.html")
