from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


USER_AGENT = "DenseReaderResearch/0.1 (+local extraction quality study)"


@dataclass(slots=True)
class CaptureMetadata:
    requested_url: str
    resolved_url: str
    fetched_at: str
    status_code: int
    content_type: str
    byte_length: int
    sha256: str


def capture_url(url: str, destination: Path, *, timeout_seconds: float = 60.0) -> CaptureMetadata:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(
        follow_redirects=True,
        timeout=timeout_seconds,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
    ) as client:
        response = client.get(url)
        response.raise_for_status()

    payload = response.content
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

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(executable), headless=True)
        context = browser.new_context(
            java_script_enabled=True,
            service_workers="block",
            user_agent=USER_AGENT,
        )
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
