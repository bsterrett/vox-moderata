"""Keep fetches for queued sources on the public internet.

The queue worker runs on the owner's computer, inside the home network, and
fetches links that invited readers choose. Without a check, a link (or a figure on
a page, or a redirect) could point at the router or another home device, and the
answer would be published to that reader's library. Decision: “Let invited readers
use the hosted reader, starting with one friend”.

Checks apply only inside ``public_only()``, which the queue worker uses; the
owner's own command-line runs are unchanged. Each check resolves the host name and
refuses it if any address is private, loopback, link-local, multicast, or
otherwise not globally routable. The plain downloads (`capture.capture_url` and the
queue's HEAD request) check every redirect step. The browser capture checks each
request but cannot check its redirect steps, and a name can resolve differently
between the check and the fetch; a filtering proxy would close both gaps.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from .hosting.api import LOCAL_SUFFIXES  # the API refuses the same names when a source is queued

_public_only: ContextVar[bool] = ContextVar("public_only", default=False)
# Replaceable in tests.
resolve = socket.getaddrinfo


class BlockedAddress(Exception):
    """A fetch for a queued source would have left the public internet."""


@contextmanager
def public_only():
    token = _public_only.set(True)
    try:
        yield
    finally:
        _public_only.reset(token)


def active() -> bool:
    return _public_only.get()


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_public(url: str) -> None:
    """Raise BlockedAddress unless ``url`` is an http(s) address whose host resolves only to public addresses."""
    parts = urlsplit(url)
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme not in {"http", "https"} or not host:
        raise BlockedAddress(f"Only web addresses can be fetched: {url[:200]}")
    if host == "localhost" or host.endswith(LOCAL_SUFFIXES):
        raise BlockedAddress(f"{host} is a local-network name; sources must be on the public web")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
        addresses = {info[4][0] for info in resolve(host, port, type=socket.SOCK_STREAM)}
    except (OSError, ValueError) as error:
        raise BlockedAddress(f"Could not look up {host}") from error
    if not addresses or not all(_public(address) for address in addresses):
        raise BlockedAddress(f"{host} is on a private or local network; sources must be on the public web")


def guard(url: str) -> None:
    """Check ``url`` when fetches are limited to public addresses."""
    if active():
        check_public(url)


class _GuardedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: PLR0913 - urllib's signature
        guard(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def guarded_opener() -> urllib.request.OpenerDirector:
    """A urllib opener that checks each redirect step."""
    return urllib.request.build_opener(_GuardedRedirects)
