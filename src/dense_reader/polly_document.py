"""Synthesize every narration unit of a prepared run with Amazon Polly.

Audio is requested as 16 kHz PCM and saved as WAV, so sentence files can be
joined into exact section tracks (format B) without a compressed-audio encoder.
Each request is cached by its synthesis identity and recorded in a running spend
ledger shared by all runs; a plan that would take the ledger past the owner's
allowance, or a single run past its own cap, is refused before any request.
"""

from __future__ import annotations

import hashlib
import json
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import SpikeDocument
from .player import write_player
from .polly import DEFAULT_NEURAL_PRICE_PER_MILLION_USD, _read_stream, _request_id
from .section_tracks import build_section_tracks

SAMPLE_RATE = 16000
MAX_REQUEST_CHARACTERS = 3000


def synthesis_hash(text: str, *, region: str, voice: str) -> str:
    identity = json.dumps(
        {
            "provider": "amazon_polly",
            "engine": "neural",
            "region": region,
            "voice": voice,
            "output_format": "pcm",
            "sample_rate": str(SAMPLE_RATE),
            "spoken_text": text,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def ledger_total_usd(ledger_path: Path, *, queue_item_id: str | None = None) -> float:
    if not ledger_path.exists():
        return 0.0
    total = 0.0
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            entry = json.loads(line)
            if queue_item_id is None or entry.get("queue_item_id") == queue_item_id:
                total += float(entry["estimated_usd"])
    return round(total, 6)


def _append_ledger(ledger_path: Path, entry: dict) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8", newline="\n") as ledger:
        ledger.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _write_wav(path: Path, pcm: bytes) -> None:
    temporary = path.with_suffix(".partial")
    with wave.open(str(temporary), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(SAMPLE_RATE)
        audio.writeframes(pcm)
    temporary.replace(path)


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as audio:
        return audio.getnframes() / audio.getframerate()


def plan_polly_document(document: SpikeDocument, run_dir: Path, *, region: str, voice: str) -> list[dict]:
    plan = []
    for unit in document.narration_units:
        text = unit.spoken_text
        if not text.strip():
            raise ValueError(f"{unit.id} has no spoken text")
        if len(text) > MAX_REQUEST_CHARACTERS:
            raise ValueError(f"{unit.id} is longer than Polly's {MAX_REQUEST_CHARACTERS}-character request limit")
        digest = synthesis_hash(text, region=region, voice=voice)
        filename = f"{unit.id}-{digest[:12]}.wav"
        plan.append(
            {
                "unit": unit,
                "synthesis_hash": digest,
                "filename": filename,
                "cached": (run_dir / "audio" / filename).is_file(),
            }
        )
    return plan


def plan_cost_usd(plan: list[dict], price_per_million_usd: float = DEFAULT_NEURAL_PRICE_PER_MILLION_USD,
                  *, cached: bool = False) -> tuple[int, float]:
    characters = sum(len(item["unit"].spoken_text) for item in plan if item["cached"] == cached)
    return characters, round(characters * price_per_million_usd / 1_000_000, 6)


def synthesize_polly_document(
    document: SpikeDocument,
    run_dir: Path,
    *,
    client: Any,
    region: str,
    voice: str,
    max_cost_usd: float,
    allowance_usd: float,
    ledger_path: Path,
    price_per_million_usd: float = DEFAULT_NEURAL_PRICE_PER_MILLION_USD,
    queue_item_id: str | None = None,
) -> dict:
    plan = plan_polly_document(document, run_dir, region=region, voice=voice)
    characters, cost = plan_cost_usd(plan, price_per_million_usd)
    spent = ledger_total_usd(ledger_path)
    if cost > max_cost_usd:
        raise ValueError(f"This run would cost up to ${cost:.4f}, above its ${max_cost_usd:.4f} cap")
    if spent + cost > allowance_usd:
        raise ValueError(
            f"Ledger shows ${spent:.4f} spent; this run (${cost:.4f}) would pass the ${allowance_usd:.2f} allowance"
        )
    if characters:
        voices = client.describe_voices(Engine="neural", LanguageCode="en-US")["Voices"]
        if voice not in {item["Id"] for item in voices}:
            raise ValueError(f"Polly Neural voice is unavailable in {region}: {voice}")

    audio_dir = run_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    requested = 0
    for item in plan:
        if item["cached"]:
            continue
        text = item["unit"].spoken_text
        response = client.synthesize_speech(
            Engine="neural",
            LanguageCode="en-US",
            OutputFormat="pcm",
            SampleRate=str(SAMPLE_RATE),
            Text=text,
            TextType="text",
            VoiceId=voice,
        )
        requested += len(text)
        _append_ledger(
            ledger_path,
            {
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "document": document.slug,
                **({"queue_item_id": queue_item_id} if queue_item_id else {}),
                "unit_id": item["unit"].id,
                "voice": voice,
                "characters": len(text),
                "estimated_usd": round(len(text) * price_per_million_usd / 1_000_000, 6),
                "request_id": _request_id(response),
            },
        )
        _write_wav(audio_dir / item["filename"], _read_stream(response))

    units = []
    for item in plan:
        unit = item["unit"]
        units.append(
            {
                "unit_id": unit.id,
                "spoken_text": unit.spoken_text,
                "synthesis_hash": item["synthesis_hash"],
                "audio_path": f"audio/{item['filename']}",
                "duration_seconds": round(_wav_duration(audio_dir / item["filename"]), 3),
                "kind": unit.kind,
                "text": unit.text,
                "block_id": unit.block_id,
                "source": {
                    "source_kind": unit.source.source_kind,
                    "source_url": unit.source.source_url,
                    "locator": unit.source.locator,
                    "attributes": unit.source.attributes,
                },
                "warnings": unit.warnings,
            }
        )
    manifest = {
        "schema": "dense-reader-audio-spike-v1",
        "document_schema": document.schema,
        "document_slug": document.slug,
        "provider": "amazon_polly",
        "engine": {"provider": "amazon_polly", "engine": "neural", "voice_name": voice, "region": region,
                   "sample_rate": SAMPLE_RATE},
        "unit_count": len(units),
        "total_duration_seconds": round(sum(unit["duration_seconds"] for unit in units), 3),
        "requested_characters_this_run": requested,
        "estimated_cost_this_run_usd": round(requested * price_per_million_usd / 1_000_000, 6),
        "ledger_total_usd": ledger_total_usd(ledger_path),
        "allowance_usd": allowance_usd,
        "units": units,
    }
    (audio_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    write_player(document, manifest, run_dir, section_tracks=build_section_tracks(manifest, run_dir))
    return manifest
