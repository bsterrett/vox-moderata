"""Build one audio track per section from sentence WAV files (audio format B).

Format A plays one file per sentence. Format B joins a section's sentence files
into one track with silence between sentences, so a phone sees long media and
stopping after a sentence can land in silence. In continuous mode an inspection
unit, such as a table announcement, is followed by a longer silence chosen by
the reader; each choice is baked into its own variant of the affected tracks so
the gap does not rely on a timer that a locked phone may delay.
"""

from __future__ import annotations

import hashlib
import json
import wave
from dataclasses import dataclass
from pathlib import Path

SCHEMA = "dense-reader-section-tracks-spike-v1"
INTER_SENTENCE_SILENCE_SECONDS = 0.5
TABLE_GAP_CHOICES_SECONDS = (2, 6, 10)


@dataclass(frozen=True, slots=True)
class WavFormat:
    channels: int
    sample_width: int
    frame_rate: int

    @property
    def frame_bytes(self) -> int:
        return self.channels * self.sample_width


def pauses_for_inspection(unit: dict) -> bool:
    """Whether a manifest unit is followed by an inspection gap in continuous mode."""
    attributes = (unit.get("source") or {}).get("attributes") or {}
    return float(attributes.get("pause_after_seconds") or 0) > 0


def section_ranges(units: list[dict]) -> list[tuple[int, int]]:
    """Split unit indices into sections that each start at a heading unit."""
    starts = [0] + [index for index, unit in enumerate(units) if unit["kind"] == "heading" and index > 0]
    ends = starts[1:] + [len(units)]
    return [(start, end) for start, end in zip(starts, ends) if end > start]


def _read_wav(path: Path) -> tuple[WavFormat, bytes]:
    with wave.open(str(path), "rb") as audio:
        audio_format = WavFormat(audio.getnchannels(), audio.getsampwidth(), audio.getframerate())
        return audio_format, audio.readframes(audio.getnframes())


def _silence(audio_format: WavFormat, seconds: float) -> bytes:
    return b"\x00" * (round(seconds * audio_format.frame_rate) * audio_format.frame_bytes)


def _write_wav(path: Path, audio_format: WavFormat, frames: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".partial")
    with wave.open(str(temporary), "wb") as audio:
        audio.setnchannels(audio_format.channels)
        audio.setsampwidth(audio_format.sample_width)
        audio.setframerate(audio_format.frame_rate)
        audio.writeframes(frames)
    temporary.replace(path)


def _seconds(audio_format: WavFormat, byte_count: int) -> float:
    return round(byte_count / audio_format.frame_bytes / audio_format.frame_rate, 3)


def build_section_tracks(
    manifest: dict,
    run_dir: Path,
    *,
    silence_seconds: float = INTER_SENTENCE_SILENCE_SECONDS,
    gap_choices: tuple[int, ...] = TABLE_GAP_CHOICES_SECONDS,
) -> dict:
    """Write section tracks and silent gap files under ``run_dir/audio`` and describe them.

    Every offset is in seconds of track time: ``[start, speech_end, end]`` for each
    unit, where speech ends at ``speech_end`` and the following silence lasts until
    ``end``. Tracks are named by a hash of their inputs, so a rebuilt track never
    reuses a stale cached file.
    """
    units = manifest["units"]
    audio_dir = run_dir / "audio"
    audio_format: WavFormat | None = None
    unit_frames: list[bytes] = []
    for unit in units:
        unit_format, frames = _read_wav(run_dir / unit["audio_path"])
        if audio_format is None:
            audio_format = unit_format
        elif unit_format != audio_format:
            raise ValueError(f"{unit['unit_id']} has WAV format {unit_format}, expected {audio_format}")
        unit_frames.append(frames)
    if audio_format is None:
        raise ValueError("The manifest has no audio units")

    gap_files: dict[str, str] = {}
    for gap in gap_choices:
        relative = f"audio/gap-{gap}s.wav"
        _write_wav(run_dir / relative, audio_format, _silence(audio_format, gap))
        gap_files[str(gap)] = relative

    sections = []
    for number, (first, end) in enumerate(section_ranges(units)):
        section_units = units[first:end]
        has_gap = any(pauses_for_inspection(unit) for unit in section_units)
        variant_gaps: dict[str, float | None] = (
            {str(gap): float(gap) for gap in gap_choices} if has_gap else {"default": None}
        )
        variants = {}
        for key, gap in variant_gaps.items():
            identity = json.dumps(
                {
                    "schema": SCHEMA,
                    "units": [unit.get("synthesis_hash") or unit["audio_path"] for unit in section_units],
                    "silence_seconds": silence_seconds,
                    "gap_seconds": gap,
                },
                sort_keys=True,
            )
            digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
            relative = f"audio/sections/section-{number:03d}-{key}-{digest}.wav"
            pieces: list[bytes] = []
            position = 0
            offsets = []
            for index in range(first, end):
                start = position
                pieces.append(unit_frames[index])
                position += len(unit_frames[index])
                speech_end = position
                pause = gap if gap is not None and pauses_for_inspection(units[index]) else silence_seconds
                silence = _silence(audio_format, pause)
                pieces.append(silence)
                position += len(silence)
                offsets.append(
                    [_seconds(audio_format, start), _seconds(audio_format, speech_end), _seconds(audio_format, position)]
                )
            if not (run_dir / relative).exists():
                _write_wav(run_dir / relative, audio_format, b"".join(pieces))
            variants[key] = {
                "path": relative,
                "duration_seconds": _seconds(audio_format, position),
                "units": offsets,
            }
        sections.append(
            {
                "first_unit": first,
                "end_unit": end,
                "title": units[first]["text"] if units[first]["kind"] == "heading" else None,
                "variants": variants,
            }
        )

    payload = {
        "schema": SCHEMA,
        "inter_sentence_silence_seconds": silence_seconds,
        "gap_choices_seconds": list(gap_choices),
        "gap_files": gap_files,
        "sections": sections,
    }
    (audio_dir / "sections.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    return payload
