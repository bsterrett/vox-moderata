"""Build and publish the hosted reader's public application code.

The site holds no document content: only the player code and a configuration
file naming the sign-in client, API, and content bucket. The page's content
security policy allows scripts and styles only from the site itself, and
network access only to the API, the sign-in domain, and the private content
bucket, which limits what injected markup could do with a stored sign-in token.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from urllib.parse import urlparse

from ..player import NAVIGATION_JS, WEB_DIR, render_page

CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".js": "text/javascript; charset=utf-8"}
# The library view: published documents and the queue of sources to prepare.
LIBRARY_MARKUP = (
    '<section class="library" id="library" hidden>'
    '<h1>Library</h1>'
    '<form class="add-source" id="add-source" novalidate>'
    '<label for="source-url">Add a source to prepare</label>'
    '<div class="add-row"><input id="source-url" name="url" type="url" inputmode="url" autocomplete="off" '
    'placeholder="arXiv, web page, or PDF link"><button type="submit">Add</button></div>'
    '<p class="add-result" id="add-result" role="status"></p></form>'
    '<h2>Queue</h2><p class="queue-note" id="queue-note"></p><ul class="queue" id="queue-list"></ul>'
    '<h2>Documents</h2><ul class="documents" id="document-list"></ul>'
    '</section>'
)
ACCOUNT_MARKUP = (
    '<div class="account" id="account"><span id="account-status">Loading…</span>'
    '<span class="account-actions"><button id="library-button" type="button" hidden>Library</button>'
    '<button id="account-button" type="button" hidden></button></span></div>'
    + LIBRARY_MARKUP
)


def _origin(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Expected an https URL, got {url!r}")
    return f"https://{parsed.netloc}"


def site_config(settings: dict, outputs: dict) -> dict:
    return {
        "apiEndpoint": settings["HttpApiEndpoint"].rstrip("/"),
        "signInDomain": outputs["SignInDomain"].rstrip("/"),
        "clientId": outputs["WebClientId"],
        "redirectUri": f"https://{settings['DistributionDomainName']}/",
        "scope": "openid dense-reader/read",
        "contentOrigin": f"https://{outputs['ContentBucket']}.s3.us-west-2.amazonaws.com",
    }


def content_security_policy(config: dict) -> str:
    api = _origin(config["apiEndpoint"])
    sign_in = _origin(config["signInDomain"])
    content = _origin(config["contentOrigin"])
    return "; ".join([
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        f"img-src 'self' blob: {content}",
        f"media-src 'self' blob: {content}",
        f"connect-src {api} {sign_in} {content}",
        "base-uri 'none'",
        "form-action 'none'",
    ])


def build_site(output_dir: Path, config: dict) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    csp = content_security_policy(config)
    head = f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n<meta name="referrer" content="no-referrer">'
    scripts = "\n".join(
        f'<script src="{name}"></script>' for name in ("config.js", "navigation.js", "player.js", "hosted.js")
    )
    page = render_page(
        title="Dense reader",
        head=head,
        styles='<link rel="stylesheet" href="player.css">',
        body_class="loading",
        account=ACCOUNT_MARKUP,
        scripts=scripts,
    )
    files = {
        "index.html": page,
        "player.css": (WEB_DIR / "player.css").read_text(encoding="utf-8"),
        "navigation.js": NAVIGATION_JS,
        "player.js": (WEB_DIR / "player.js").read_text(encoding="utf-8"),
        "hosted.js": (WEB_DIR / "hosted.js").read_text(encoding="utf-8"),
        "config.js": "window.DENSE_READER_CONFIG = " + json.dumps(config, indent=2) + ";\n",
    }
    written = []
    for name, text in files.items():
        path = output_dir / name
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    return written


def publish_site(session, bucket: str, files: list[Path], distribution_id: str) -> None:
    s3 = session.client("s3")
    for path in files:
        s3.put_object(
            Bucket=bucket,
            Key=path.name,
            Body=path.read_bytes(),
            ContentType=CONTENT_TYPES[path.suffix],
            CacheControl="no-cache",
        )
    session.client("cloudfront").create_invalidation(
        DistributionId=distribution_id,
        InvalidationBatch={"Paths": {"Quantity": 1, "Items": ["/*"]}, "CallerReference": uuid.uuid4().hex},
    )
