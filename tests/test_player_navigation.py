"""Playback/navigation state tests for the local player.

The navigation state machine is JavaScript, so these tests run it in an installed
Edge or Chrome through Playwright. They are skipped when no browser is installed.
"""

from __future__ import annotations

import wave
from pathlib import Path

import pytest

from dense_reader.capture import installed_browser
from dense_reader.models import Block, NarrationUnit, SourceRef, SpikeDocument
from dense_reader.player import NAVIGATION_JS, write_player

BROWSER = installed_browser()
pytestmark = pytest.mark.skipif(BROWSER is None, reason="needs an installed Edge or Chrome")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        launched = playwright.chromium.launch(executable_path=str(BROWSER), headless=True)
        yield launched
        launched.close()


@pytest.fixture(scope="module")
def navigation(browser):
    page = browser.new_page()
    page.set_content(f"<script>{NAVIGATION_JS}</script>")
    yield page
    page.close()


def run(page, events: list[dict], *, count: int = 5, index: int = 0, mode: str = "manual") -> list[dict]:
    """Apply events in order and return the state and effects after each one."""
    return page.evaluate(
        """([count, options, events]) => {
            let state = PlayerNavigation.create(count, options);
            return events.map((event) => {
                const result = PlayerNavigation.reduce(state, event);
                state = result.state;
                return {
                    index: state.index,
                    stopped: state.stoppedAtBoundary,
                    pending: state.pendingAdvance,
                    effects: result.effects,
                };
            });
        }""",
        [count, {"index": index, "mode": mode}, events],
    )


def load(index: int, autoplay: bool) -> dict:
    return {"type": "load", "index": index, "autoplay": autoplay}


def test_stop_mode_stops_at_each_sentence_and_play_moves_on(navigation) -> None:
    ended, play = run(navigation, [{"type": "ended"}, {"type": "togglePlay", "audioPaused": True}])

    assert ended == {"index": 0, "stopped": True, "pending": False, "effects": []}
    assert play["effects"] == [load(1, True)]
    assert play["stopped"] is False


def test_continuous_mode_moves_straight_on(navigation) -> None:
    [ended] = run(navigation, [{"type": "ended", "pauseSeconds": 0}], mode="continuous")

    assert ended["effects"] == [load(1, True)]


def test_table_pause_waits_then_continues(navigation) -> None:
    ended, due = run(
        navigation,
        [{"type": "ended", "pauseSeconds": 2}, {"type": "advanceDue"}],
        mode="continuous",
    )

    assert ended["effects"] == [{"type": "scheduleAdvance", "seconds": 2}]
    assert ended["pending"] is True
    assert due["effects"] == [load(1, True)]
    assert due["pending"] is False


def test_play_during_table_pause_cancels_the_advance(navigation) -> None:
    steps = run(
        navigation,
        [
            {"type": "ended", "pauseSeconds": 2},
            {"type": "togglePlay", "audioPaused": True},
            {"type": "advanceDue"},
            {"type": "togglePlay", "audioPaused": True},
        ],
        mode="continuous",
    )

    assert steps[1]["effects"] == [{"type": "cancelAdvance"}, {"type": "stoppedAtBoundary"}]
    assert steps[2]["effects"] == []
    assert steps[3]["effects"] == [load(1, True)]


def test_switching_to_stop_mode_during_table_pause_cancels_the_advance(navigation) -> None:
    _, switched = run(
        navigation,
        [{"type": "ended", "pauseSeconds": 2}, {"type": "modeChanged", "mode": "manual"}],
        mode="continuous",
    )

    assert switched["effects"] == [{"type": "cancelAdvance"}, {"type": "stoppedAtBoundary"}]
    assert switched["stopped"] is True


def test_previous_restarts_then_moves_back_within_two_seconds(navigation) -> None:
    first, second, later = run(
        navigation,
        [
            {"type": "previous", "now": 10_000},
            {"type": "previous", "now": 11_500},
            {"type": "previous", "now": 20_000},
        ],
        index=2,
    )

    assert first["effects"] == [{"type": "restart"}]
    assert first["index"] == 2
    assert second["effects"] == [load(1, True)]
    assert later["effects"] == [{"type": "restart"}]
    assert later["index"] == 1


def test_single_previous_during_table_pause_cancels_the_advance(navigation) -> None:
    _, previous, due = run(
        navigation,
        [{"type": "ended", "pauseSeconds": 2}, {"type": "previous", "now": 5_000}, {"type": "advanceDue"}],
        mode="continuous",
    )

    assert previous["effects"] == [{"type": "cancelAdvance"}, {"type": "restart"}]
    assert due["effects"] == []
    assert due["index"] == 0


def test_replay_and_pause(navigation) -> None:
    replay, pause = run(navigation, [{"type": "replay"}, {"type": "togglePlay", "audioPaused": False}])

    assert replay["effects"] == [{"type": "restart"}]
    assert pause["effects"] == [{"type": "pause"}]


def test_next_keeps_playing_only_when_audio_was_playing(navigation) -> None:
    playing, paused = run(
        navigation,
        [{"type": "next", "audioPaused": False}, {"type": "next", "audioPaused": True}],
    )

    assert playing["effects"] == [load(1, True)]
    assert paused["effects"] == [load(2, False)]


def test_navigation_stays_inside_the_document(navigation) -> None:
    at_end = run(
        navigation,
        [{"type": "next", "audioPaused": True}, {"type": "ended", "pauseSeconds": 0}],
        index=4,
        mode="continuous",
    )
    at_start = run(
        navigation,
        [{"type": "previous", "now": 0}, {"type": "previous", "now": 500}],
        index=0,
    )

    assert at_end[0]["effects"] == [load(4, False)]
    assert at_end[1] == {"index": 4, "stopped": True, "pending": False, "effects": []}
    assert at_start[1]["effects"] == [load(0, True)]


def test_saved_index_is_clamped_when_the_document_changes(navigation) -> None:
    created = navigation.evaluate(
        "() => [99, -3, 2.5, null].map((index) => PlayerNavigation.create(5, { index }).index)"
    )

    assert created == [4, 0, 0, 0]


def _silent_wav(path: Path, seconds: float = 0.3) -> None:
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * int(8000 * seconds))


def _player(tmp_path: Path) -> Path:
    source = SourceRef(source_kind="html", source_url="https://example.test/article", locator="/doc/p[1]")
    texts = ["First sentence.", "A dense table is available for inspection.", "Third sentence."]
    blocks = [Block(id=f"block-{i}", order=i, kind="paragraph", text=text, source=source) for i, text in enumerate(texts)]
    (tmp_path / "audio").mkdir()
    units = []
    for i, text in enumerate(texts):
        _silent_wav(tmp_path / "audio" / f"unit-{i}.wav")
        attributes = {"pause_after_seconds": 30.0} if i == 1 else {}
        units.append(
            {
                "unit_id": f"unit-{i}",
                "kind": "sentence",
                "text": text,
                "spoken_text": text,
                "block_id": f"block-{i}",
                "audio_path": f"audio/unit-{i}.wav",
                "source": {"source_kind": "html", "source_url": source.source_url, "locator": source.locator, "attributes": attributes},
            }
        )
    document = SpikeDocument(
        slug="example",
        source_url=source.source_url,
        resolved_url=source.source_url,
        title="Example",
        blocks=blocks,
        narration_units=[NarrationUnit(id=u["unit_id"], order=i, kind="sentence", text=u["text"], spoken_text=u["text"], block_id=u["block_id"], source=source) for i, u in enumerate(units)],
    )
    write_player(document, {"units": units}, tmp_path)
    return tmp_path / "player.html"


def test_player_page_wires_controls_to_navigation(browser, tmp_path) -> None:
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(_player(tmp_path).as_uri())

    def active() -> str | None:
        return page.locator(".passage.active").get_attribute("data-index")

    assert active() == "0"
    page.locator("#next").click()
    assert active() == "1"

    # Continuous mode: the table unit's pause announces the wait; Play cancels it.
    page.locator("#mode").select_option("continuous")
    page.locator("#audio").evaluate("audio => audio.dispatchEvent(new Event('ended'))")
    assert "continuing in 30 seconds" in page.locator("#status").inner_text()
    page.locator("#play").click()
    assert page.locator("#status").inner_text().startswith("Paused after")
    assert active() == "1"

    # Stop-each-sentence mode: after a sentence ends, Play moves to the next one.
    page.locator("#mode").select_option("manual")
    page.locator("#play").click()
    assert active() == "2"

    page.locator("#previous").click()
    page.locator("#previous").click()
    assert active() == "1"

    page.reload()
    assert active() == "1"
    assert page.locator("#mode").input_value() == "manual"
    assert not errors, errors
    page.close()
