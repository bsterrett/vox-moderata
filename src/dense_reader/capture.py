from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from . import network_guard

USER_AGENT = "DenseReaderResearch/0.1 (+local extraction quality study)"
MAX_REDIRECTS = 10
MAX_BYTES = 100 * 1024 * 1024


@dataclass(slots=True)
class CaptureMetadata:
    requested_url: str
    resolved_url: str
    fetched_at: str
    status_code: int
    content_type: str
    byte_length: int
    sha256: str


def capture_url(url: str, destination: Path, *, timeout_seconds: float = 60.0, transport=None) -> CaptureMetadata:
    """Download ``url`` to ``destination``, following redirects one step at a time.

    Each step is checked when fetches are limited to public addresses (see
    `network_guard`), and downloads stop at MAX_BYTES.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    current = url
    with httpx.Client(
        follow_redirects=False,
        timeout=timeout_seconds,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        transport=transport,
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            network_guard.guard(current)
            with client.stream("GET", current) as response:
                if response.is_redirect:
                    current = str(response.url.join(response.headers["location"]))
                    continue
                response.raise_for_status()
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError(f"{url[:200]} is larger than {MAX_BYTES // (1024 * 1024)} MB")
                    chunks.append(chunk)
                break
        else:
            raise ValueError(f"{url[:200]} redirected more than {MAX_REDIRECTS} times")

    payload = b"".join(chunks)
    destination.write_bytes(payload)
    metadata = CaptureMetadata(
        requested_url=url,
        resolved_url=str(response.url),
        fetched_at=datetime.now(timezone.utc).isoformat(),
        status_code=response.status_code,
        content_type=response.headers.get("content-type", ""),
        byte_length=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    destination.with_suffix(destination.suffix + ".capture.json").write_text(
        json.dumps(asdict(metadata), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return metadata


BROWSER_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
)


def installed_browser() -> Path | None:
    """Return an installed Edge or Chrome executable for Playwright, if there is one."""
    return next((path for path in BROWSER_CANDIDATES if path.exists()), None)


def capture_rendered_url(url: str, destination: Path) -> CaptureMetadata:
    """Capture a browser-rendered DOM using an already-installed local browser."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    executable = installed_browser()
    if executable is None:
        raise RuntimeError("No supported installed Edge or Chrome executable was found")
    # Read once here: Playwright may call the route handler outside this context.
    public_only = network_guard.active()
    if public_only:
        network_guard.check_public(url)
    checked: dict[str, bool] = {}

    def only_public(route) -> None:
        request_url = route.request.url
        host = request_url.split("/", 3)[2] if request_url.startswith(("http://", "https://")) else ""
        if host and host not in checked:
            try:
                network_guard.check_public(request_url)
                checked[host] = True
            except network_guard.BlockedAddress:
                checked[host] = False
        if host and not checked[host]:
            route.abort("blockedbyclient")
        else:
            route.continue_()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(executable), headless=True)
        context = browser.new_context(
            java_script_enabled=True,
            service_workers="block",
            user_agent=USER_AGENT,
        )
        if public_only:
            context.route("**/*", only_public)
        page = context.new_page()
        response = page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        try:
            page.wait_for_load_state("networkidle", timeout=15_000)
        except PlaywrightTimeoutError:
            pass
        page.wait_for_timeout(1_000)
        payload = page.content().encode("utf-8")
        resolved_url = page.url
        status_code = response.status if response else 0
        context.close()
        browser.close()
    if public_only:
        # The route check does not see redirect steps; at least refuse a page that ended up local.
        network_guard.check_public(resolved_url)

    destination.write_bytes(payload)
    metadata = CaptureMetadata(
        requested_url=url,
        resolved_url=resolved_url,
        fetched_at=datetime.now(timezone.utc).isoformat(),
        status_code=status_code,
        content_type="text/html; charset=utf-8; rendered=playwright",
        byte_length=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    destination.with_suffix(destination.suffix + ".capture.json").write_text(
        json.dumps(asdict(metadata), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return metadata
