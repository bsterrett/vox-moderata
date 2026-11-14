from __future__ import annotations

import html
import json
from pathlib import Path

from .models import NarrationUnit, SpikeDocument
from .narration import NarrationPolicy, prepare_unit


def build_narration_review(
    sample_path: Path,
    runs_dir: Path,
    output_dir: Path,
    *,
    policy: NarrationPolicy | None = None,
) -> dict:
    policy = policy or NarrationPolicy()
    sample = json.loads(sample_path.read_text(encoding="utf-8"))
    documents: dict[str, SpikeDocument] = {}
    prepared_items: list[dict] = []

    for item in sample["items"]:
        slug = item["document_slug"]
        if slug not in documents:
            documents[slug] = SpikeDocument.from_dict(
                json.loads((runs_dir / slug / "document.spike.json").read_text(encoding="utf-8"))
            )
        units = {unit.id: unit for unit in documents[slug].narration_units}
        source_unit: NarrationUnit = units[item["unit_id"]]
        prepared = prepare_unit(source_unit, policy=policy, context_kind=item["category"])
        prepared_items.append(
            {
                "sample_id": item["sample_id"],
                "category": item["category"],
                "document_slug": slug,
                "unit_id": source_unit.id,
                "kind": source_unit.kind,
                "source_text": source_unit.text,
                "input_spoken_text": source_unit.spoken_text,
                "spoken_text": prepared.spoken_text,
                "character_count": len(prepared.spoken_text),
                "disposition": prepared.disposition,
                "pause_recommended": prepared.pause_recommended,
                "pause_after_seconds": prepared.pause_after_seconds,
                "preparation": prepared.to_dict(),
                "source": item["source"],
            }
        )

    result = {
        "schema": "dense-reader-prepared-listening-sample-spike-v1",
        "description": (
            "Provider-neutral narration preparation preview. No audio was generated; "
            "citation and quotation policies remain provisional."
        ),
        "policy": {
            "citation_mode": policy.citation_mode,
            "quote_mode": policy.quote_mode,
        },
        "item_count": len(prepared_items),
        "billed_character_count_per_synthesis_pass": sum(
            item["character_count"] for item in prepared_items
        ),
        "items": prepared_items,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "prepared-sample.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    changed_items = [
        item for item in prepared_items if item["input_spoken_text"] != item["spoken_text"]
    ]
    changed_sample = {
        **{key: value for key, value in result.items() if key != "items"},
        "description": "Changed narration-preparation stress cases only.",
        "item_count": len(changed_items),
        "billed_character_count_per_synthesis_pass": sum(
            item["character_count"] for item in changed_items
        ),
        "items": changed_items,
    }
    (output_dir / "changed-sample.json").write_text(
        json.dumps(changed_sample, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (output_dir / "review.html").write_text(_review_page(result), encoding="utf-8")
    return result


def _review_page(result: dict) -> str:
    rows: list[str] = []
    for item in result["items"]:
        preparation = item["preparation"]
        transformations = "".join(
            "<li><code>"
            + html.escape(transformation["rule"])
            + "</code>: "
            + html.escape(transformation["original"])
            + " → "
            + html.escape(transformation["replacement"] or "[not spoken]")
            + "</li>"
            for transformation in preparation["transformations"]
        ) or "<li>None</li>"
        annotations = "".join(
            f"<li><code>{html.escape(annotation['kind'])}</code>: "
            f"{html.escape(annotation['text'])}</li>"
            for annotation in preparation["annotations"]
        ) or "<li>None</li>"
        warnings = "".join(
            f"<li>{html.escape(warning)}</li>" for warning in preparation["warnings"]
        ) or "<li>None</li>"
        changed = item["input_spoken_text"] != item["spoken_text"]
        rows.append(
            f'<article class="item {"changed" if changed else ""}">'
            f"<h2>{html.escape(item['sample_id'])} · {html.escape(item['category'])}</h2>"
            f"<p><strong>Source</strong><br>{html.escape(item['source_text'])}</p>"
            f"<p><strong>Current speech</strong><br>{html.escape(item['input_spoken_text'])}</p>"
            f"<p><strong>Prepared speech</strong><br>{html.escape(item['spoken_text'])}</p>"
            f"<p><strong>Disposition</strong>: {html.escape(item['disposition'])}"
            f"{' · pause for ' + str(item['pause_after_seconds']) + ' seconds' if item['pause_after_seconds'] else ''}</p>"
            f"<details><summary>Transformations</summary><ul>{transformations}</ul></details>"
            f"<details><summary>Semantic annotations</summary><ul>{annotations}</ul></details>"
            f"<details><summary>Warnings</summary><ul>{warnings}</ul></details>"
            "</article>"
        )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Narration preparation review</title>
<style>
body {{ margin: 0; background: #f1eee8; color: #222; font-family: system-ui, sans-serif; }}
main {{ max-width: 60rem; margin: auto; padding: 1rem; }}
h1 {{ font-family: Georgia, serif; }}
.notice {{ padding: .8rem; background: #fff4bf; border-radius: .6rem; }}
.item {{ margin: 1rem 0; padding: 1rem; background: white; border-left: .35rem solid #aaa; border-radius: .7rem; }}
.item.changed {{ border-left-color: #a44b2a; }}
.item p {{ line-height: 1.5; }}
code {{ overflow-wrap: anywhere; }}
@media (prefers-color-scheme: dark) {{ body {{ background: #171a18; color: #eee; }} .item {{ background: #252a27; }} .notice {{ background: #5b4b16; }} }}
</style></head><body><main>
<h1>Narration preparation review</h1>
<p class="notice">No audio was generated. Citation mode is <strong>{html.escape(result['policy']['citation_mode'])}</strong>; quotation mode is <strong>{html.escape(result['policy']['quote_mode'])}</strong>. These are review settings, not settled product defaults.</p>
<p>{result['item_count']} items · {result['billed_character_count_per_synthesis_pass']} prepared characters per synthesis pass.</p>
{''.join(rows)}
</main></body></html>"""
