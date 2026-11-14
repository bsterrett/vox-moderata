from __future__ import annotations

import json
from pathlib import Path

from .models import SpikeDocument


def build_listening_sample(
    config_path: Path,
    runs_dir: Path,
    output_dir: Path,
) -> dict:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    document_cache: dict[str, SpikeDocument] = {}
    manifest_cache: dict[str, dict] = {}
    items: list[dict] = []

    for sample_index, entry in enumerate(config["entries"]):
        slug = entry["slug"]
        run_dir = runs_dir / slug
        if slug not in document_cache:
            document_cache[slug] = SpikeDocument.from_dict(
                json.loads((run_dir / "document.spike.json").read_text(encoding="utf-8"))
            )
            manifest_cache[slug] = json.loads(
                (run_dir / "audio" / "manifest.json").read_text(encoding="utf-8")
            )
        document = document_cache[slug]
        audio_by_unit = {
            unit["unit_id"]: unit for unit in manifest_cache[slug]["units"]
        }
        needle = entry["contains"].casefold()
        matches = [
            unit
            for unit in document.narration_units
            if needle in unit.text.casefold() or needle in unit.spoken_text.casefold()
        ]
        occurrence = int(entry.get("occurrence", 0))
        if occurrence >= len(matches):
            raise ValueError(
                f"Listening sample selector did not match occurrence {occurrence}: {slug} / {entry['contains']}"
            )
        unit = matches[occurrence]
        audio = audio_by_unit[unit.id]
        relative_audio = Path("..") / slug / audio["audio_path"]
        items.append(
            {
                "sample_id": f"sample-{sample_index + 1:02d}",
                "category": entry["category"],
                "document_slug": slug,
                "unit_id": unit.id,
                "kind": unit.kind,
                "spoken_text": unit.spoken_text,
                "character_count": len(unit.spoken_text),
                "duration_seconds": audio["duration_seconds"],
                "local_audio_path": relative_audio.as_posix(),
                "source": {
                    "source_kind": unit.source.source_kind,
                    "source_url": unit.source.source_url,
                    "locator": unit.source.locator,
                    "attributes": unit.source.attributes,
                },
            }
        )

    sample = {
        "schema": "dense-reader-listening-sample-spike-v1",
        "description": config["description"],
        "item_count": len(items),
        "billed_character_count_per_synthesis_pass": sum(
            item["character_count"] for item in items
        ),
        "local_duration_seconds": round(sum(item["duration_seconds"] for item in items), 3),
        "items": items,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "sample.json").write_text(
        json.dumps(sample, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (output_dir / "sample.m3u8").write_text(
        "#EXTM3U\n"
        + "".join(
            f"#EXTINF:{item['duration_seconds']},{item['sample_id']} {item['category']}\n"
            f"{item['local_audio_path']}\n"
            for item in items
        ),
        encoding="utf-8",
    )
    lines = [
        "# Speech-provider listening sample",
        "",
        sample["description"],
        "",
        f"{sample['item_count']} units; {sample['billed_character_count_per_synthesis_pass']} billable characters "
        f"per provider pass; {sample['local_duration_seconds']:.1f} seconds with the local baseline.",
        "",
        "| # | Category | Source | Unit | Characters | Text |",
        "| ---: | --- | --- | --- | ---: | --- |",
    ]
    lines.extend(
        f"| {index} | {item['category']} | {item['document_slug']} | {item['unit_id']} | "
        f"{item['character_count']} | {item['spoken_text'].replace('|', '\\|').replace(chr(10), ' ')} |"
        for index, item in enumerate(items, 1)
    )
    lines.append("")
    (output_dir / "sample.md").write_text("\n".join(lines), encoding="utf-8")
    return sample
