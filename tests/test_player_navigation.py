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
from dense_reader.section_tracks import build_section_tracks

BROWSER = installed_browser()
pytestmark = pytest.mark.skipif(BROWSER is None, reason="needs an installed Edge or Chrome")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        launched = playwright.chromium.launch(
            executable_path=str(BROWSER),
            headless=True,
            args=["--autoplay-policy=no-user-gesture-required"],
        )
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

    assert ended == {"index": 0, "stopped": True, "pending": False, "effects": [{"type": "stoppedAtBoundary"}]}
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
    assert at_end[1] == {"index": 4, "stopped": True, "pending": False, "effects": [{"type": "stoppedAtBoundary"}]}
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


def _player(tmp_path: Path, *, tracks: bool = False) -> Path:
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
    section_tracks = build_section_tracks({"units": units}, tmp_path) if tracks else None
    write_player(document, {"units": units}, tmp_path, section_tracks=section_tracks)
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

    # Continuous mode: the table unit's pause announces the reader's chosen gap
    # (6 seconds unless changed); Play cancels it. Without section tracks there is
    # no silent gap file, so the page falls back to a timer.
    assert page.locator("#mode").get_attribute("data-mode") == "manual"
    page.locator("#mode").click()
    assert page.locator("#mode").get_attribute("data-mode") == "continuous"
    assert page.locator("#format").input_value() == "A"
    page.locator("#audio").evaluate("audio => audio.dispatchEvent(new Event('ended'))")
    assert "continuing in 6 seconds" in page.locator("#status").inner_text()
    page.locator("#play").click()
    assert page.locator("#status").inner_text().startswith("Paused after")
    assert active() == "1"

    # Stop-each-sentence mode: after a sentence ends, Play moves to the next one.
    page.locator("#mode").click()
    page.locator("#play").click()
    assert active() == "2"

    page.reload()
    assert active() == "2"
    assert page.locator("#mode").get_attribute("data-mode") == "manual"
    assert not errors, errors
    page.close()


RECORD_MEDIA_ACTIONS = """
window.__mediaActions = {};
if (navigator.mediaSession) {
  const original = navigator.mediaSession.setActionHandler.bind(navigator.mediaSession);
  navigator.mediaSession.setActionHandler = (action, handler) => {
    window.__mediaActions[action] = handler;
    return original(action, handler);
  };
}
"""


def _open(browser, path: Path):
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(RECORD_MEDIA_ACTIONS)
    page.goto(path.as_uri())
    page.wait_for_function("document.querySelector('#audio').readyState >= 1")
    return page, errors


def _active(page) -> str | None:
    return page.locator(".passage.active").get_attribute("data-index")


def _seek(page, seconds: float) -> None:
    """Move the playhead; the browser then fires the timeupdate the page listens to."""
    page.locator("#audio").evaluate(
        """(audio, seconds) => new Promise((resolve) => {
            audio.addEventListener('timeupdate', resolve, { once: true });
            audio.currentTime = seconds;
        })""",
        seconds,
    )


def _wait_for_status(page, text: str) -> None:
    page.wait_for_function("(text) => document.querySelector('#status').textContent.includes(text)", arg=text)


def test_section_tracks_stop_after_speech_and_bake_the_table_gap(browser, tmp_path) -> None:
    page, errors = _open(browser, _player(tmp_path, tracks=True))
    audio = page.locator("#audio")

    # Format B is chosen when tracks exist. One section; the table unit (1) is
    # followed by the reader's 6-second gap: offsets are [0, .3, .8], [.8, 1.1, 7.1],
    # [7.1, 7.4, 7.9].
    assert page.locator("#format").input_value() == "B"
    assert "-6-" in audio.evaluate("audio => audio.src")
    page.locator("#next").click()
    assert _active(page) == "1"
    assert audio.evaluate("audio => audio.currentTime") == pytest.approx(0.8, abs=0.01)

    # Stop-each-sentence: reaching the end of speech pauses inside the silence.
    _seek(page, 1.12)
    _wait_for_status(page, "Paused after")
    assert audio.evaluate("audio => audio.paused")
    assert _active(page) == "1"

    # Continuous: the table gap is silence in the track, then playback moves on
    # without seeking.
    page.locator("#mode").click()
    page.locator('.passage[data-index="1"]').click()
    _seek(page, 1.12)
    _wait_for_status(page, "continuing in 6 seconds")
    audio.evaluate("audio => { audio.seekCount = 0; audio.addEventListener('seeking', () => { audio.seekCount += 1; }); }")
    _seek(page, 7.08)
    assert _active(page) == "2"
    assert audio.evaluate("audio => audio.seekCount") == 1  # only the test's own seek

    # Pausing during the gap stops there.
    page.locator('.passage[data-index="1"]').click()
    _seek(page, 1.12)
    _wait_for_status(page, "continuing in 6 seconds")
    page.locator("#play").click()
    _wait_for_status(page, "Paused after")
    _seek(page, 7.08)
    assert _active(page) == "1"

    # A different gap length switches to that track variant.
    page.locator("#gap").select_option("10")
    assert "-10-" in audio.evaluate("audio => audio.src")
    assert not errors, errors
    page.close()


def test_sentence_files_play_the_table_gap_as_silent_audio(browser, tmp_path) -> None:
    page, errors = _open(browser, _player(tmp_path, tracks=True))
    audio = page.locator("#audio")
    page.locator("#format").select_option("A")
    page.locator("#mode").click()
    page.locator('.passage[data-index="1"]').click()
    assert audio.evaluate("audio => audio.src").endswith("unit-1.wav")

    audio.evaluate("audio => audio.dispatchEvent(new Event('ended'))")
    assert audio.evaluate("audio => audio.src").endswith("gap-6s.wav")
    assert "continuing in 6 seconds" in page.locator("#status").inner_text()
    audio.evaluate("audio => audio.dispatchEvent(new Event('ended'))")
    assert _active(page) == "2"
    assert audio.evaluate("audio => audio.src").endswith("unit-2.wav")
    assert not errors, errors
    page.close()


def test_lock_screen_actions_follow_the_control_mapping(browser, tmp_path) -> None:
    page, errors = _open(browser, _player(tmp_path, tracks=True))
    if not page.evaluate("'mediaSession' in navigator"):
        pytest.skip("this browser build has no Media Session API")

    def metadata() -> dict:
        return page.evaluate(
            "() => ({ title: navigator.mediaSession.metadata.title, album: navigator.mediaSession.metadata.album })"
        )

    assert page.evaluate("Object.keys(window.__mediaActions).sort()") == ["nexttrack", "pause", "play", "previoustrack"]
    assert metadata()["title"] == "First sentence."

    page.evaluate("window.__mediaActions.nexttrack()")
    assert _active(page) == "1"
    assert metadata() == {
        "title": "A dense table is available for inspection.",
        "album": "2 / 3 · Stop after each sentence · B",
    }

    # Sentence 1 has only just started, so lock-screen Previous goes back to sentence 0.
    page.evaluate("window.__mediaActions.previoustrack()")
    assert _active(page) == "0"

    # At a stopped sentence boundary, lock-screen Play moves on to the next sentence.
    page.evaluate("window.__mediaActions.pause()")
    _seek(page, 0.29)
    _wait_for_status(page, "Paused after")
    page.evaluate("window.__mediaActions.play()")
    assert _active(page) == "1"
    page.evaluate("window.__mediaActions.pause()")

    page.locator("#mode").click()
    assert "Continuous" in metadata()["album"]
    assert not errors, errors
    page.close()


def test_two_quick_nexts_skip_to_the_next_section(navigation) -> None:
    steps = navigation.evaluate(
        """() => {
            let state = PlayerNavigation.create(10, { index: 1, sectionStarts: [0, 4, 8] });
            const out = [];
            for (const event of [
                { type: 'next', audioPaused: false, now: 1000 },   // 1 -> 2
                { type: 'next', audioPaused: false, now: 2500 },   // quick: skip to section at 4
                { type: 'next', audioPaused: true, now: 9000 },    // slow: 4 -> 5
                { type: 'next', audioPaused: true, now: 9500 },    // quick: skip to 8
                { type: 'next', audioPaused: true, now: 9900 },    // quick, no later section: 8 -> 9
            ]) {
                const result = PlayerNavigation.reduce(state, event);
                state = result.state;
                out.push(result.effects);
            }
            return out;
        }"""
    )
    assert steps == [[load(2, True)], [load(4, True)], [load(5, False)], [load(8, False)], [load(9, False)]]


def test_page_labels_ai_readings_and_keeps_skipped_text_visible(browser, tmp_path) -> None:
    source = SourceRef(source_kind="html", source_url="https://example.test/paper", locator="/p")

    def ref(**attributes) -> SourceRef:
        return SourceRef(source_kind="html", source_url=source.source_url, locator="/p", attributes=attributes)

    blocks = [
        Block(id="block-0", order=0, kind="paragraph", text=r"We measure \(P_{1}\).", source=ref()),
        Block(id="block-1", order=1, kind="heading", text="References", source=ref()),
        Block(id="block-2", order=2, kind="list_item", text="Smith 2022.", source=ref(narration_disposition="skipped", skipped_with="block-1")),
        Block(id="block-3", order=3, kind="list_item", text="Jones 2021.", source=ref(narration_disposition="skipped", skipped_with="block-1")),
    ]
    (tmp_path / "audio").mkdir()
    units = []
    for index, (block_id, kind, text, spoken, attributes) in enumerate(
        [
            ("block-0", "sentence", blocks[0].text, "We measure P one.", {"ai_readings": [{"original": r"\(P_{1}\)", "reading": "P one"}]}),
            ("block-1", "heading", "References", "References, 2 entries, skipped.", {"skipped_section_announcement": True}),
        ]
    ):
        _silent_wav(tmp_path / "audio" / f"unit-{index}.wav")
        units.append({"unit_id": f"unit-{index}", "kind": kind, "text": text, "spoken_text": spoken, "block_id": block_id,
                      "audio_path": f"audio/unit-{index}.wav",
                      "source": {"source_kind": "html", "source_url": source.source_url, "locator": "/p", "attributes": attributes}})
    document = SpikeDocument(slug="paper", source_url=source.source_url, resolved_url=source.source_url, title="Paper",
                             blocks=blocks, narration_units=[])
    write_player(document, {"units": units}, tmp_path)
    page, errors = _open(browser, tmp_path / "player.html")

    assert page.locator(".ai-reading").inner_text() == "AI-written reading: P_{1} read as “P one”"
    assert page.locator(".passage").first.inner_text() == "We measure P_{1}."
    assert page.locator(".passage code.math").first.inner_text() == "P_{1}"
    assert page.locator(".announcement").inner_text() == "Heard as: “References, 2 entries, skipped.”"
    assert page.locator("details.skipped summary").inner_text() == "Not narrated · 2 passages"
    assert page.locator("details.skipped p").all_text_contents() == ["Smith 2022.", "Jones 2021."]
    assert not errors, errors
    page.close()


def test_previous_soon_after_a_sentence_starts_goes_back(navigation) -> None:
    early, late, unknown = (
        run(navigation, [{"type": "previous", "now": 50_000, "elapsed": elapsed}], index=3)[0]["effects"]
        for elapsed in (1.2, 4.0, None)
    )
    assert early == [load(2, True)]
    assert late == [{"type": "restart"}]
    assert unknown == [{"type": "restart"}]


def test_previous_after_a_stop_replays_the_sentence_that_ended(browser, tmp_path) -> None:
    page, errors = _open(browser, _player(tmp_path, tracks=True))
    page.locator("#format").select_option("A")
    page.locator("#next").click()
    assert _active(page) == "1"
    page.locator("#audio").evaluate("audio => audio.dispatchEvent(new Event('ended'))")
    _wait_for_status(page, "Paused after")

    # Stopped after sentence 1: Previous replays sentence 1.
    page.locator("#previous").click()
    assert _active(page) == "1"
    page.locator("#play").click()  # pause the replay
    page.locator("#audio").evaluate("audio => audio.dispatchEvent(new Event('ended'))")
    _wait_for_status(page, "Paused after")
    page.wait_for_timeout(2100)  # outside the double-press window

    # Play moves on to sentence 2; Previous right away returns to sentence 1.
    page.locator("#play").click()
    assert _active(page) == "2"
    page.locator("#previous").click()
    assert _active(page) == "1"
    assert not errors, errors
    page.close()


def test_figures_open_full_size_in_the_page(browser, tmp_path) -> None:
    source = SourceRef(source_kind="html", source_url="https://example.test/paper", locator="/p")
    (tmp_path / "audio").mkdir()
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "fig.png").write_bytes(b"\x89PNG")
    _silent_wav(tmp_path / "audio" / "unit-0.wav")
    blocks = [
        Block(id="block-0", order=0, kind="image", text="Figure", source=SourceRef(
            source_kind="html", source_url=source.source_url, locator="/img", attributes={"local_image_path": "images/fig.png"})),
        Block(id="block-1", order=1, kind="paragraph", text="Caption.", source=source),
    ]
    units = [{"unit_id": "unit-0", "kind": "sentence", "text": "Caption.", "spoken_text": "Caption.", "block_id": "block-1",
              "audio_path": "audio/unit-0.wav", "source": {"source_kind": "html", "source_url": source.source_url,
                                                          "locator": "/p", "attributes": {}}}]
    document = SpikeDocument(slug="paper", source_url=source.source_url, resolved_url=source.source_url, title="Paper",
                             blocks=blocks, narration_units=[])
    write_player(document, {"units": units}, tmp_path)
    page, errors = _open(browser, tmp_path / "player.html")
    assert page.locator(".visual a").count() == 0  # no link that could expire
    page.locator(".visual img").click()
    assert "expanded" in page.locator(".visual").get_attribute("class")
    page.keyboard.press("Escape")
    assert "expanded" not in page.locator(".visual").get_attribute("class")
    assert not errors, errors
    page.close()


def _recovery_page(tmp_path: Path, media_script: str) -> Path:
    """A player whose media resolver the test controls, as the hosted shell's would be."""
    import json as _json

    from dense_reader.player import player_payload, render_page

    player = _player(tmp_path)
    document_payload = _json.loads(player.read_text(encoding="utf-8").split('type="application/json">', 1)[1].split("</script>", 1)[0])
    scripts = "\n".join([
        f"<script>{NAVIGATION_JS}</script>",
        f"<script>{(Path(__import__('dense_reader').__file__).parent / 'web' / 'player.js').read_text(encoding='utf-8')}</script>",
        f"<script>window.__data = {_json.dumps(document_payload)};\n{media_script}\nstartPlayer(window.__data, window.__media);</script>",
    ])
    page = render_page(title="Recovery", head="", styles="", body_class="", account="", scripts=scripts)
    path = tmp_path / "recovery.html"
    path.write_text(page, encoding="utf-8")
    return path


def test_recovery_reloads_without_playing_when_the_reader_had_paused(browser, tmp_path) -> None:
    # Links are broken until recover() is called, as after a link expires.
    media = """window.__calls = 0; window.__fixed = false;
    window.__media = {
      url: (path) => (window.__fixed ? path : 'missing/' + path),
      recover: () => { window.__calls += 1; window.__fixed = true; return Promise.resolve(); },
    };"""
    page, errors = _open_raw(browser, _recovery_page(tmp_path, media))
    page.wait_for_function("window.__calls === 1 && !document.querySelector('#audio').src.includes('missing/')")
    page.wait_for_function("document.querySelector('#audio').readyState >= 1")
    assert page.evaluate("document.querySelector('#audio').paused")
    assert not errors, errors
    page.close()


def test_failed_recovery_waits_for_play_and_then_retries(browser, tmp_path) -> None:
    media = """window.__calls = 0; window.__online = false; window.__fixed = false;
    window.__media = {
      url: (path) => (window.__fixed ? path : 'missing/' + path),
      recover: () => {
        window.__calls += 1;
        if (!window.__online) return Promise.reject(new Error('offline'));
        window.__fixed = true;
        return Promise.resolve();
      },
    };"""
    page, errors = _open_raw(browser, _recovery_page(tmp_path, media))
    _wait_for_status(page, "press Play to try again")
    page.wait_for_timeout(500)
    assert page.evaluate("window.__calls") == 1  # one automatic retry, then it waits

    page.evaluate("window.__online = true")
    page.locator("#play").click()
    page.wait_for_function("window.__calls === 2 && !document.querySelector('#audio').src.includes('missing/')")
    page.wait_for_function("!document.querySelector('#audio').paused")
    assert not errors, errors
    page.close()


def test_a_lasting_error_does_not_retry_forever(browser, tmp_path) -> None:
    media = """window.__calls = 0;
    window.__media = { url: (path) => 'missing/' + path, recover: () => { window.__calls += 1; return Promise.resolve(); } };"""
    page, errors = _open_raw(browser, _recovery_page(tmp_path, media))
    _wait_for_status(page, "press Play to try again")
    page.wait_for_timeout(1000)
    assert page.evaluate("window.__calls") == 1
    assert not errors, errors
    page.close()


def _open_raw(browser, path: Path):
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(path.as_uri())
    return page, errors



def test_notes_can_be_written_edited_and_deleted_on_a_sentence(browser, tmp_path) -> None:
    page, errors = _open(browser, _player(tmp_path))
    page.locator("#next").click()  # sentence 1 is current

    page.locator("#note").click()
    dialog = page.locator("dialog.note-editor")
    assert dialog.is_visible()
    assert dialog.locator("blockquote").inner_text() == "A dense table is available for inspection."
    dialog.locator("input[value=feedback]").check()
    dialog.locator("textarea").fill("The table pause felt short.")
    dialog.locator("[data-action=save]").click()
    assert not dialog.is_visible()

    inline = page.locator('[data-notes-for="1"] .note-entry')
    assert inline.inner_text() == "✎ Feedback · The table pause felt short."
    assert page.locator(".notes-summary summary").inner_text() == "Your notes · 1"

    page.reload()  # the local player keeps notes in this browser
    inline = page.locator('[data-notes-for="1"] .note-entry')
    inline.click()
    dialog.locator("input[value=research]").check()
    dialog.locator("textarea").fill("Compare with table 2.")
    dialog.locator("[data-action=save]").click()
    assert inline.inner_text() == "✎ Research · Compare with table 2."

    # A long press on a touchscreen opens a note for that sentence, not the current one.
    page.locator('.passage[data-index="2"]').evaluate(
        "element => element.dispatchEvent(new PointerEvent('contextmenu', { pointerType: 'touch', bubbles: true, cancelable: true }))"
    )
    assert dialog.locator("blockquote").inner_text() == "Third sentence."
    assert dialog.locator("input[value=research]").is_checked()  # the last kind used
    dialog.locator("[data-action=cancel]").click()

    inline.click()
    dialog.locator("[data-action=delete]").click()
    assert page.locator(".note-entry").count() == 0
    assert not errors, errors
    page.close()
