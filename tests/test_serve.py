import threading
import urllib.error
import urllib.request

import pytest

from dense_reader.serve import is_home_network_client, make_server, parse_range


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("bytes=0-9", (0, 9)),
        ("bytes=10-", (10, 99)),
        ("bytes=-10", (90, 99)),
        ("bytes=95-200", (95, 99)),
        ("bytes=100-", None),
        ("bytes=9-3", None),
        ("bytes=-0", None),
        ("bytes=0-1,5-6", None),
        ("items=0-1", None),
    ],
)
def test_parse_range(header, expected) -> None:
    assert parse_range(header, 100) == expected


def test_only_home_network_clients_are_allowed() -> None:
    for address in ["127.0.0.1", "192.168.1.20", "10.0.0.5", "172.16.4.4", "::1", "fe80::1%12", "::ffff:192.168.1.2"]:
        assert is_home_network_client(address), address
    for address in ["8.8.8.8", "2001:4860:4860::8888", "::ffff:8.8.8.8", "not-an-address"]:
        assert not is_home_network_client(address), address


@pytest.fixture()
def server(tmp_path):
    (tmp_path / "player.html").write_text("<p>player</p>", encoding="utf-8")
    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "track.wav").write_bytes(bytes(range(100)))
    running = make_server(tmp_path, "127.0.0.1", 0)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{running.server_address[1]}"
    running.shutdown()
    running.server_close()


def test_server_answers_byte_ranges(server) -> None:
    request = urllib.request.Request(f"{server}/audio/track.wav", headers={"Range": "bytes=10-19"})
    with urllib.request.urlopen(request) as response:
        assert response.status == 206
        assert response.headers["Content-Range"] == "bytes 10-19/100"
        assert response.headers["Content-Type"] == "audio/wav"
        assert response.read() == bytes(range(10, 20))

    with urllib.request.urlopen(f"{server}/audio/track.wav") as response:
        assert response.status == 200
        assert response.headers["Accept-Ranges"] == "bytes"
        assert len(response.read()) == 100

    with pytest.raises(urllib.error.HTTPError) as unsatisfiable:
        urllib.request.urlopen(
            urllib.request.Request(f"{server}/audio/track.wav", headers={"Range": "bytes=500-"})
        )
    assert unsatisfiable.value.code == 416


def test_server_disables_listings_and_caching_of_the_page(server) -> None:
    with urllib.request.urlopen(f"{server}/player.html") as response:
        assert response.headers["Cache-Control"] == "no-cache"
    with pytest.raises(urllib.error.HTTPError) as listing:
        urllib.request.urlopen(f"{server}/audio/")
    assert listing.value.code == 404


def test_server_needs_a_built_player(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        make_server(tmp_path, "127.0.0.1", 0)
