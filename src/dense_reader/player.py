from __future__ import annotations

import html
import json
from pathlib import Path

from .models import SpikeDocument

PLAYER_TEMPLATE_PATH = Path(__file__).with_name("player_template.html")


def _json_for_script(value: object) -> str:
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def write_player(
    document: SpikeDocument,
    manifest: dict,
    output_dir: Path,
    *,
    section_tracks: dict | None = None,
) -> None:
    """Write ``player.html``; ``section_tracks`` (from ``build_section_tracks``) enables format B."""
    payload = {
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
    title = html.escape(document.title or document.slug)
    page = (
        PLAYER_TEMPLATE_PATH.read_text(encoding="utf-8")
        .replace("__NAVIGATION_JS__", NAVIGATION_JS)
        .replace("__TITLE__", title)
        .replace("__PLAYER_DATA__", _json_for_script(payload))
    )
    (output_dir / "player.html").write_text(page, encoding="utf-8", newline="\n")


# Pure sentence-navigation state machine shared by the player and its tests.
# reduce(state, event) returns the next state plus effects for the page to apply;
# it never touches the DOM, audio, or timers itself.
#
# Events: select {index, autoplay}, togglePlay {audioPaused}, replay,
# next {audioPaused}, previous {now}, modeChanged {mode}, ended {pauseSeconds},
# advanceDue.
# Effects: load {index, autoplay}, play, pause, restart, scheduleAdvance {seconds},
# cancelAdvance, stoppedAtBoundary.
NAVIGATION_JS = r"""
const PlayerNavigation = (() => {
  const DOUBLE_PREVIOUS_MS = 2000;
  function clampIndex(count, index) {
    return Math.max(0, Math.min(count - 1, Number.isInteger(index) ? index : 0));
  }
  function create(count, options = {}) {
    return {
      count,
      index: clampIndex(count, options.index),
      mode: options.mode === 'continuous' ? 'continuous' : 'manual',
      stoppedAtBoundary: false,
      pendingAdvance: false,
      lastPreviousAt: -Infinity,
    };
  }
  function cancelPending(state, effects) {
    if (state.pendingAdvance) {
      state.pendingAdvance = false;
      effects.push({ type: 'cancelAdvance' });
    }
  }
  function select(state, index, autoplay, effects) {
    cancelPending(state, effects);
    state.index = clampIndex(state.count, index);
    state.stoppedAtBoundary = false;
    effects.push({ type: 'load', index: state.index, autoplay });
  }
  function restart(state, effects) {
    cancelPending(state, effects);
    state.stoppedAtBoundary = false;
    effects.push({ type: 'restart' });
  }
  function reduce(previous, event) {
    const state = { ...previous };
    const effects = [];
    const hasNext = state.index < state.count - 1;
    switch (event.type) {
      case 'select':
        select(state, event.index, Boolean(event.autoplay), effects);
        break;
      case 'togglePlay':
        if (state.pendingAdvance) {
          // Play/pause during an inspection pause cancels the automatic advance.
          cancelPending(state, effects);
          state.stoppedAtBoundary = true;
          effects.push({ type: 'stoppedAtBoundary' });
        } else if (!event.audioPaused) {
          effects.push({ type: 'pause' });
        } else if (state.stoppedAtBoundary && hasNext) {
          select(state, state.index + 1, true, effects);
        } else {
          effects.push({ type: 'play' });
        }
        break;
      case 'replay':
        restart(state, effects);
        break;
      case 'next':
        select(state, state.index + 1, !event.audioPaused, effects);
        break;
      case 'previous': {
        const now = Number(event.now);
        const moveBack = now - state.lastPreviousAt < DOUBLE_PREVIOUS_MS;
        state.lastPreviousAt = now;
        if (moveBack) select(state, state.index - 1, true, effects);
        else restart(state, effects);
        break;
      }
      case 'modeChanged':
        state.mode = event.mode === 'continuous' ? 'continuous' : 'manual';
        if (state.pendingAdvance && state.mode !== 'continuous') {
          cancelPending(state, effects);
          state.stoppedAtBoundary = true;
          effects.push({ type: 'stoppedAtBoundary' });
        }
        break;
      case 'ended': {
        const seconds = Number(event.pauseSeconds) || 0;
        if (state.mode === 'continuous' && hasNext) {
          if (seconds > 0) {
            state.pendingAdvance = true;
            effects.push({ type: 'scheduleAdvance', seconds });
          } else {
            select(state, state.index + 1, true, effects);
          }
        } else {
          state.stoppedAtBoundary = true;
          effects.push({ type: 'stoppedAtBoundary' });
        }
        break;
      }
      case 'advanceDue':
        if (state.pendingAdvance) {
          state.pendingAdvance = false;
          select(state, state.index + 1, true, effects);
        }
        break;
      default:
        throw new Error(`Unknown navigation event: ${event.type}`);
    }
    return { state, effects };
  }
  return { create, reduce, DOUBLE_PREVIOUS_MS };
})();
"""
