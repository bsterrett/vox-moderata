from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


DEFAULT_NEURAL_PRICE_PER_MILLION_USD = 16.0
DEFAULT_SPEECH_MARK_TYPES = ["sentence", "word"]


def estimate_polly_cost(
    character_count: int,
    *,
    include_speech_marks: bool,
    price_per_million_usd: float = DEFAULT_NEURAL_PRICE_PER_MILLION_USD,
) -> float:
    passes = 2 if include_speech_marks else 1
    return character_count * passes * price_per_million_usd / 1_000_000


def _synthesis_hash(
    text: str,
    *,
    region: str,
    voice: str,
    include_speech_marks: bool,
) -> str:
    identity = json.dumps(
        {
            "provider": "amazon_polly",
            "engine": "neural",
            "region": region,
            "voice": voice,
            "sample_rate": "24000",
            "output_format": "mp3",
            "speech_mark_types": DEFAULT_SPEECH_MARK_TYPES if include_speech_marks else [],
            "spoken_text": text,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _read_stream(response: dict[str, Any]) -> bytes:
    stream = response["AudioStream"]
    try:
        return stream.read()
    finally:
        close = getattr(stream, "close", None)
        if close:
            close()


def _cached_output(
    output_dir: Path,
    recorded_name: str | None,
    synthesis_hash: str,
    suffix: str,
) -> Path | None:
    """Find an existing output for a synthesis identity, whatever sample ID it was saved under."""
    if recorded_name and (output_dir / recorded_name).is_file():
        return output_dir / recorded_name
    matches = sorted(output_dir.glob(f"*-{synthesis_hash[:12]}{suffix}"))
    return matches[0] if matches else None


def _request_id(response: dict[str, Any]) -> str | None:
    return response.get("ResponseMetadata", {}).get("RequestId")


def synthesize_polly_sample(
    sample: dict,
    output_dir: Path,
    *,
    client: Any,
    region: str,
    voice: str,
    include_speech_marks: bool,
    max_cost_usd: float,
    price_per_million_usd: float = DEFAULT_NEURAL_PRICE_PER_MILLION_USD,
) -> dict:
    characters = int(sample["billed_character_count_per_synthesis_pass"])
    worst_case_cost = estimate_polly_cost(
        characters,
        include_speech_marks=include_speech_marks,
        price_per_million_usd=price_per_million_usd,
    )
    if worst_case_cost > max_cost_usd:
        raise ValueError(
            f"Polly plan would cost up to ${worst_case_cost:.6f}, above the ${max_cost_usd:.6f} cap"
        )

    voices = client.describe_voices(Engine="neural", LanguageCode="en-US")["Voices"]
    if voice not in {item["Id"] for item in voices}:
        raise ValueError(f"Polly Neural voice is unavailable in {region}: {voice}")

    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "manifest.json"
    previous_by_hash: dict[str, dict] = {}
    if manifest_path.exists():
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        previous_by_hash = {item["synthesis_hash"]: item for item in previous.get("items", [])}

    requested_characters = 0
    requested_passes = 0
    result_items: list[dict] = []
    for item in sample["items"]:
        text = item["spoken_text"]
        synthesis_hash = _synthesis_hash(
            text,
            region=region,
            voice=voice,
            include_speech_marks=include_speech_marks,
        )
        stem = f"{item['sample_id']}-{synthesis_hash[:12]}"
        previous_item = previous_by_hash.get(synthesis_hash, {})
        # Reuse outputs by synthesis identity even if the sample was renumbered.
        audio_path = _cached_output(
            output_dir, previous_item.get("audio_path"), synthesis_hash, ".mp3"
        ) or output_dir / f"{stem}.mp3"
        marks_path = _cached_output(
            output_dir, previous_item.get("speech_marks_path"), synthesis_hash, ".marks.jsonl"
        ) or output_dir / f"{stem}.marks.jsonl"
        audio_request_id = previous_item.get("audio_request_id")
        marks_request_id = previous_item.get("speech_marks_request_id")

        audio_cached = audio_path.exists()
        if not audio_cached:
            response = client.synthesize_speech(
                Engine="neural",
                LanguageCode="en-US",
                OutputFormat="mp3",
                SampleRate="24000",
                Text=text,
                TextType="text",
                VoiceId=voice,
            )
            audio_path.write_bytes(_read_stream(response))
            audio_request_id = _request_id(response)
            requested_characters += len(text)
            requested_passes += 1

        marks_cached = include_speech_marks and marks_path.exists()
        if include_speech_marks and not marks_cached:
            response = client.synthesize_speech(
                Engine="neural",
                LanguageCode="en-US",
                OutputFormat="json",
                SpeechMarkTypes=DEFAULT_SPEECH_MARK_TYPES,
                Text=text,
                TextType="text",
                VoiceId=voice,
            )
            marks_path.write_bytes(_read_stream(response))
            marks_request_id = _request_id(response)
            requested_characters += len(text)
            requested_passes += 1

        result_items.append(
            {
                **item,
                "synthesis_hash": synthesis_hash,
                "audio_path": audio_path.name,
                "speech_marks_path": marks_path.name if include_speech_marks else None,
                "audio_cached": audio_cached,
                "speech_marks_cached": marks_cached if include_speech_marks else None,
                "audio_request_id": audio_request_id,
                "speech_marks_request_id": marks_request_id,
            }
        )

    manifest = {
        "schema": "dense-reader-polly-sample-spike-v1",
        "provider": "amazon_polly",
        "engine": "neural",
        "region": region,
        "voice": voice,
        "sample_rate": 24000,
        "output_format": "mp3",
        "speech_mark_types": DEFAULT_SPEECH_MARK_TYPES if include_speech_marks else [],
        "item_count": len(result_items),
        "characters_per_pass": characters,
        "worst_case_cost_usd": round(worst_case_cost, 6),
        "max_cost_usd": max_cost_usd,
        "requested_characters_this_run": requested_characters,
        "requested_passes_this_run": requested_passes,
        "estimated_cost_this_run_usd": round(
            requested_characters * price_per_million_usd / 1_000_000,
            6,
        ),
        "total_requested_characters": sum(
            len(item["spoken_text"])
            * (
                int(bool(item.get("audio_request_id")))
                + int(bool(item.get("speech_marks_request_id")))
            )
            for item in result_items
        ),
        "total_provider_requests": sum(
            int(bool(item.get("audio_request_id")))
            + int(bool(item.get("speech_marks_request_id")))
            for item in result_items
        ),
        "items": result_items,
    }
    manifest["total_estimated_cost_usd"] = round(
        manifest["total_requested_characters"] * price_per_million_usd / 1_000_000,
        6,
    )
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (output_dir / "playlist.m3u8").write_text(
        "#EXTM3U\n"
        + "".join(
            f"#EXTINF:-1,{item['sample_id']} {item['category']}\n{item['audio_path']}\n"
            for item in result_items
        ),
        encoding="utf-8",
    )
    return manifest
