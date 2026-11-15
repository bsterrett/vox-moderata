"""Serve one run folder to phones on the home network for device testing.

Python's built-in file server ignores HTTP byte ranges, which browsers use to seek
inside long audio tracks, so this handler adds single-range support. Requests
from outside loopback and private (home network) addresses are refused, and
directory listings are disabled.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
NO_CACHE_SUFFIXES = {".html", ".json"}


def parse_range(header: str, size: int) -> tuple[int, int] | None:
    """Return the inclusive byte span for a single ``bytes=`` range, or None if unsatisfiable."""
    match = RANGE.match(header.strip())
    if not match or size <= 0:
        return None
    first, last = match.groups()
    if not first and not last:
        return None
    if not first:
        length = int(last)
        if length == 0:
            return None
        return max(0, size - length), size - 1
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        return None
    return start, end


def is_home_network_client(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local


class RunRequestHandler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".wav": "audio/wav", ".mp3": "audio/mpeg"}

    def __init__(self, *args, **kwargs) -> None:
        self._byte_range: tuple[int, int] | None = None
        super().__init__(*args, **kwargs)

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        if self._refuse_outside_clients():
            return
        super().do_GET()

    def do_HEAD(self) -> None:  # noqa: N802 - http.server naming
        if self._refuse_outside_clients():
            return
        super().do_HEAD()

    def _refuse_outside_clients(self) -> bool:
        if is_home_network_client(self.client_address[0]):
            return False
        self.send_error(HTTPStatus.FORBIDDEN, "Only home-network clients may use this test server")
        return True

    def list_directory(self, path):  # noqa: ANN001 - signature from http.server
        self.send_error(HTTPStatus.NOT_FOUND, "Directory listings are disabled")
        return None

    def end_headers(self) -> None:
        self.send_header("Accept-Ranges", "bytes")
        if Path(self.path.split("?", 1)[0]).suffix.lower() in NO_CACHE_SUFFIXES or self.path.endswith("/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def send_head(self):  # noqa: ANN201 - signature from http.server
        self._byte_range = None
        header = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not header or os.path.isdir(path):
            return super().send_head()
        try:
            source = open(path, "rb")  # noqa: SIM115 - closed by http.server after copyfile
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None
        stat = os.fstat(source.fileno())
        span = parse_range(header, stat.st_size)
        if span is None:
            source.close()
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{stat.st_size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        start, end = span
        self.send_response(HTTPStatus.PARTIAL_CONTENT)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{stat.st_size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Last-Modified", self.date_time_string(stat.st_mtime))
        self.end_headers()
        source.seek(start)
        self._byte_range = span
        return source

    def copyfile(self, source, outputfile) -> None:  # noqa: ANN001 - signature from http.server
        if self._byte_range is None:
            super().copyfile(source, outputfile)
            return
        remaining = self._byte_range[1] - self._byte_range[0] + 1
        while remaining > 0:
            chunk = source.read(min(64 * 1024, remaining))
            if not chunk:
                break
            outputfile.write(chunk)
            remaining -= len(chunk)

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - signature from http.server
        # Keep the console readable: report errors and page loads, not every audio range.
        message = format % args
        if " 20" in message and not self.path.split("?", 1)[0].endswith(".html"):
            return
        super().log_message("%s", message)


def home_network_addresses() -> list[str]:
    """Private IPv4 addresses of this computer, found without sending any traffic.

    Home routers usually hand out 192.168 addresses, while virtual adapters (such
    as WSL's) often use the 172.16-31 range, so the likely Wi-Fi address comes first.
    """
    addresses = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = info[4][0]
            if ipaddress.ip_address(address).is_private and not address.startswith("127."):
                addresses.add(address)
    except OSError:
        pass
    def likelihood(address: str) -> tuple[int, str]:
        rank = 0 if address.startswith("192.168.") else 1 if address.startswith("10.") else 2
        return rank, address

    return sorted(addresses, key=likelihood)


def make_server(run_dir: Path, host: str, port: int) -> ThreadingHTTPServer:
    if not (run_dir / "player.html").is_file():
        raise FileNotFoundError(f"{run_dir} has no player.html; run synthesize-sapi or build-player first")
    handler = partial(RunRequestHandler, directory=str(run_dir.resolve()))
    return ThreadingHTTPServer((host, port), handler)
