from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
import wave
from pathlib import Path

from .models import SpikeDocument
from .player import write_player
from .section_tracks import build_section_tracks


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _synthesis_hash(text: str, voice: str, rate: int) -> str:
    identity = json.dumps(
        {
            "provider": "local_windows_sapi",
            "voice": voice,
            "rate": rate,
            "spoken_text": text,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _powershell_executable() -> str:
    """Prefer PowerShell 7 when installed; Windows PowerShell ships with every Windows install."""
    for name in ("pwsh.exe", "powershell.exe"):
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError("Neither pwsh.exe nor powershell.exe is available on PATH")


def _resolve_voice(requested_voice: str | None, tools_dir: Path) -> str:
    result = subprocess.run(
        [
            _powershell_executable(),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(tools_dir / "list-sapi-voices.ps1"),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8-sig",
    )
    voices = json.loads(result.stdout)
    names = [voice["name"] for voice in voices]
    if not names:
        raise RuntimeError("No enabled Windows SAPI voice is installed")
    if requested_voice and requested_voice not in names:
        raise ValueError(f"SAPI voice is not installed: {requested_voice}")
    return requested_voice or names[0]


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as audio:
        return audio.getnframes() / audio.getframerate()


def synthesize_sapi(
    document: SpikeDocument,
    run_dir: Path,
    *,
    voice: str | None = None,
    rate: int = 0,
    limit: int | None = None,
    force: bool = False,
) -> dict:
    if platform.system() != "Windows":
        raise RuntimeError("The Windows SAPI research adapter can only run on Windows")
    if not -10 <= rate <= 10:
        raise ValueError("SAPI rate must be between -10 and 10")

    tools_dir = Path(__file__).resolve().parents[2] / "tools"
    resolved_voice = _resolve_voice(voice, tools_dir)
    selected_units = document.narration_units[:limit] if limit else document.narration_units
    audio_dir = run_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    plan_units = []
    for unit in selected_units:
        content_hash = _text_hash(unit.spoken_text)
        synthesis_hash = _synthesis_hash(unit.spoken_text, resolved_voice, rate)
        plan_units.append(
            {
                "unit_id": unit.id,
                "spoken_text": unit.spoken_text,
                "content_hash": content_hash,
                "synthesis_hash": synthesis_hash,
                "filename": f"{unit.id}-{synthesis_hash[:12]}.wav",
            }
        )
    plan = {
        "voice": resolved_voice,
        "rate": rate,
        "force": force,
        "units": plan_units,
    }
    plan_path = audio_dir / "synthesis-plan.json"
    plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    script_path = tools_dir / "synthesize-sapi.ps1"
    command = [
        _powershell_executable(),
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script_path),
        "-PlanJson",
        str(plan_path),
        "-OutputDirectory",
        str(audio_dir),
    ]
    subprocess.run(command, check=True)

    engine = json.loads((audio_dir / "engine.json").read_text(encoding="utf-8-sig"))
    units_by_id = {unit.id: unit for unit in selected_units}
    manifest_units = []
    for plan_unit in plan_units:
        unit = units_by_id[plan_unit["unit_id"]]
        audio_path = audio_dir / plan_unit["filename"]
        manifest_units.append(
            {
                **plan_unit,
                "audio_path": f"audio/{plan_unit['filename']}",
                "duration_seconds": round(_wav_duration(audio_path), 3),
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
        "provider": "local_windows_sapi",
        "engine": engine,
        "rate": rate,
        "unit_count": len(manifest_units),
        "total_duration_seconds": round(
            sum(unit["duration_seconds"] for unit in manifest_units), 3
        ),
        "units": manifest_units,
    }
    manifest_path = audio_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (audio_dir / "playlist.m3u8").write_text(
        "#EXTM3U\n"
        + "".join(
            f"#EXTINF:{unit['duration_seconds']},{unit['unit_id']}\n{Path(unit['audio_path']).name}\n"
            for unit in manifest_units
        ),
        encoding="utf-8",
    )
    write_player(document, manifest, run_dir, section_tracks=build_section_tracks(manifest, run_dir))
    return manifest
