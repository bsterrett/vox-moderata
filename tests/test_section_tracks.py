import json
import wave
from pathlib import Path

import pytest

from dense_reader.section_tracks import build_section_tracks, section_ranges

RATE = 8000


def _wav(path: Path, seconds: float, *, rate: int = RATE, value: int = 1000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(value.to_bytes(2, "little", signed=True) * int(rate * seconds))


def _unit(index: int, kind: str = "sentence", pause: float | None = None) -> dict:
    attributes = {"pause_after_seconds": pause} if pause else {}
    return {
        "unit_id": f"unit-{index}",
        "kind": kind,
        "text": f"Text {index}",
        "audio_path": f"audio/unit-{index}.wav",
        "synthesis_hash": f"hash-{index}",
        "source": {"source_kind": "html", "attributes": attributes},
    }


def _frames(path: Path) -> bytes:
    with wave.open(str(path), "rb") as audio:
        return audio.readframes(audio.getnframes())


def test_sections_start_at_headings() -> None:
    kinds = ["sentence", "heading", "sentence", "sentence", "heading", "sentence"]
    assert section_ranges([{"kind": kind} for kind in kinds]) == [(0, 1), (1, 4), (4, 6)]
    assert section_ranges([{"kind": "heading"}, {"kind": "sentence"}]) == [(0, 2)]


def test_tracks_join_sentences_with_silence_and_record_offsets(tmp_path) -> None:
    units = [_unit(0, "heading"), _unit(1), _unit(2, pause=2.0), _unit(3, "heading"), _unit(4)]
    for index, seconds in enumerate([1.0, 2.0, 0.5, 1.0, 1.5]):
        _wav(tmp_path / units[index]["audio_path"], seconds)

    tracks = build_section_tracks({"units": units}, tmp_path, silence_seconds=0.5, gap_choices=(2, 6))

    first, second = tracks["sections"]
    assert (first["first_unit"], first["end_unit"], first["title"]) == (0, 3, "Text 0")
    # Only the section with a table pause gets one variant per gap choice.
    assert set(first["variants"]) == {"2", "6"}
    assert set(second["variants"]) == {"default"}
    six = first["variants"]["6"]
    assert six["units"] == [[0.0, 1.0, 1.5], [1.5, 3.5, 4.0], [4.0, 4.5, 10.5]]
    assert six["duration_seconds"] == 10.5
    assert first["variants"]["2"]["units"][2] == [4.0, 4.5, 6.5]
    assert second["variants"]["default"]["units"] == [[0.0, 1.0, 1.5], [1.5, 3.0, 3.5]]

    frames = _frames(tmp_path / six["path"])
    assert len(frames) == int(10.5 * RATE) * 2
    # Speech is copied unchanged and the gap after the table announcement is silent.
    assert frames[: 2 * RATE] == _frames(tmp_path / "audio/unit-0.wav")
    assert set(frames[int(4.5 * RATE) * 2 :]) == {0}

    assert tracks["gap_files"] == {"2": "audio/gap-2s.wav", "6": "audio/gap-6s.wav"}
    assert len(_frames(tmp_path / "audio/gap-6s.wav")) == 6 * RATE * 2
    assert json.loads((tmp_path / "audio/sections.json").read_text(encoding="utf-8")) == tracks


def test_track_names_change_when_their_inputs_change(tmp_path) -> None:
    units = [_unit(0), _unit(1)]
    for unit in units:
        _wav(tmp_path / unit["audio_path"], 0.5)
    before = build_section_tracks({"units": units}, tmp_path)["sections"][0]["variants"]["default"]["path"]
    units[1]["synthesis_hash"] = "hash-revised"
    after = build_section_tracks({"units": units}, tmp_path)["sections"][0]["variants"]["default"]["path"]
    assert before != after


def test_mismatched_wav_formats_are_rejected(tmp_path) -> None:
    units = [_unit(0), _unit(1)]
    _wav(tmp_path / units[0]["audio_path"], 0.5)
    _wav(tmp_path / units[1]["audio_path"], 0.5, rate=16000)
    with pytest.raises(ValueError, match="unit-1"):
        build_section_tracks({"units": units}, tmp_path)
