from __future__ import annotations

import html
import json
from pathlib import Path

from .models import SpikeDocument

WEB_DIR = Path(__file__).with_name("web")


def _web(name: str) -> str:
    return (WEB_DIR / name).read_text(encoding="utf-8")


# Pure sentence-navigation state machine shared by the player and its tests.
# reduce(state, event) returns the next state plus effects for the page to apply;
# it never touches the DOM, audio, or timers itself.
#
# Events: select {index, autoplay}, togglePlay {audioPaused}, replay,
# next {audioPaused, now}, previous {now}, modeChanged {mode}, ended {pauseSeconds},
# advanceDue.
# Effects: load {index, autoplay}, play, pause, restart, scheduleAdvance {seconds},
# cancelAdvance, stoppedAtBoundary.
NAVIGATION_JS = _web("navigation.js")


def _json_for_script(value: object) -> str:
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def player_payload(document: SpikeDocument, manifest: dict, section_tracks: dict | None = None) -> dict:
    """The data a player needs: blocks for display, units for narration, and optional section tracks."""
    return {
        "title": document.title or document.slug,
        "sourceUrl": document.source_url,
        "blocks": [
            {
                "id": block.id,
                "order": block.order,
                "kind": block.kind,
                "text": block.text,
                "source": {
                    "source_kind": block.source.source_kind,
                    "source_url": block.source.source_url,
                    "locator": block.source.locator,
                    "attributes": block.source.attributes,
                },
            }
            for block in document.blocks
        ],
        "units": manifest["units"],
        "sectionTracks": section_tracks,
    }


def render_page(*, title: str, head: str, styles: str, body_class: str, account: str, scripts: str) -> str:
    return (
        _web("player.html")
        .replace("__HEAD__", head)
        .replace("__TITLE__", html.escape(title))
        .replace("__STYLES__", styles)
        .replace("__BODY_CLASS__", body_class)
        .replace("__ACCOUNT__", account)
        .replace("__SCRIPTS__", scripts)
    )


def write_player(
    document: SpikeDocument,
    manifest: dict,
    output_dir: Path,
    *,
    section_tracks: dict | None = None,
) -> None:
    """Write a self-contained ``player.html``; ``section_tracks`` enables audio format B."""
    payload = player_payload(document, manifest, section_tracks)
    scripts = "\n".join(
        [
            f'<script id="player-data" type="application/json">{_json_for_script(payload)}</script>',
            f"<script>{NAVIGATION_JS}</script>",
            f"<script>{_web('player.js')}</script>",
            "<script>startPlayer(JSON.parse(document.querySelector('#player-data').textContent),"
            " { url: (path) => path });</script>",
        ]
    )
    page = render_page(
        title=f"{document.title or document.slug} — local reader",
        head="",
        styles=f"<style>\n{_web('player.css')}</style>",
        body_class="",
        account="",
        scripts=scripts,
    )
    (output_dir / "player.html").write_text(page, encoding="utf-8", newline="\n")
