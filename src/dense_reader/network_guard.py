"""Keep fetches for queued sources on the public internet.

The queue worker runs on the owner's computer, inside the home network, and
fetches links that invited readers choose. Without a check, a link (or a figure on
a page, or a redirect) could point at the router or another home device, and the
answer would be published to that reader's library. Decision: “Let invited readers
use the hosted reader, starting with one friend”.

Checks apply only inside ``public_only()``, which the queue worker uses; the
owner's own command-line runs are unchanged. Each check resolves the host name and
refuses it if any address is private, loopback, link-local, multicast, or
otherwise not globally routable. GET and HEAD connect directly to an approved
address at every hop, retaining the original HTTP host and TLS identity.
"""

from __future__ import annotations

import ipaddress
import socket
from contextlib import contextmanager
from contextvars import ContextVar

import httpx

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


def public_addresses(url: httpx.URL) -> list[str]:
    host = url.raw_host.decode("ascii").rstrip(".").lower()
    if url.scheme not in {"http", "https"} or not host or url.userinfo:
        raise BlockedAddress("Only public HTTP(S) addresses without credentials can be fetched")
    if host == "localhost" or host.endswith(LOCAL_SUFFIXES):
        raise BlockedAddress(f"{host} is a local-network name; sources must be on the public web")
    try:
        port = url.port or (443 if url.scheme == "https" else 80)
        addresses = list(dict.fromkeys(info[4][0] for info in resolve(host, port, type=socket.SOCK_STREAM)))
    except (OSError, ValueError) as error:
        raise BlockedAddress(f"Could not look up {host}") from error
    if not addresses or not all(_public(address) for address in addresses):
        raise BlockedAddress(f"{host} is on a private or local network; sources must be on the public web")
    return addresses


@contextmanager
def open_response(method, url, *, headers, timeout, transport=None, max_redirects=10):
    """Stream a response and its logical URL. Each hop gets its own TLS connection."""
    current = httpx.URL(url)
    restricted = active()
    for _ in range(max_redirects + 1):
        addresses = public_addresses(current) if restricted else [None]
        for index, address in enumerate(addresses):
            with httpx.Client(timeout=timeout, transport=transport, trust_env=not restricted) as client:
                request = client.build_request(method, current, headers=headers)
                if restricted:
                    # build_request has already set Host (including any explicit port).
                    request.extensions["sni_hostname"] = current.raw_host.decode("ascii")
                    request.url = current.copy_with(host=address)
                    request.headers["accept-encoding"] = "identity"
                try:
                    response = client.send(request, stream=True)
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    if index + 1 == len(addresses):
                        raise
                    continue
                try:
                    if response.has_redirect_location:
                        current = current.join(response.headers["location"])
                        break
                    yield response, str(current)
                    return
                finally:
                    response.close()
    raise ValueError(f"Source redirected more than {max_redirects} times")
