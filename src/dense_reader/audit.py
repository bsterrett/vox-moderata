from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from .models import SpikeDocument


PROSE_KINDS = {"paragraph", "quote", "list_item"}


def _normalized(text: str) -> str:
    return " ".join(text.split())


def audit_document(document: SpikeDocument) -> dict:
    units_by_block: dict[str, list] = {}
    issues: list[dict] = []
    block_ids = {block.id for block in document.blocks}
    for unit in document.narration_units:
        units_by_block.setdefault(unit.block_id, []).append(unit)
        if unit.block_id not in block_ids:
            issues.append({"code": "unknown_block", "unit_id": unit.id, "detail": unit.block_id})
        if not unit.source.source_kind or not unit.source.source_url or not unit.source.locator:
            issues.append(
                {"code": "incomplete_provenance", "unit_id": unit.id, "detail": unit.text[:160]}
            )
        if len(unit.spoken_text) > 500:
            issues.append(
                {
                    "code": "long_spoken_unit",
                    "unit_id": unit.id,
                    "length": len(unit.spoken_text),
                    "detail": unit.spoken_text[:160],
                }
            )
        if unit.kind == "sentence" and len(unit.spoken_text.strip()) < 4:
            issues.append(
                {"code": "very_short_sentence", "unit_id": unit.id, "detail": unit.spoken_text}
            )
        if re.search(r"https?://\S+", unit.spoken_text):
            issues.append(
                {"code": "raw_url_in_speech", "unit_id": unit.id, "detail": unit.spoken_text[:160]}
            )
        if re.search(r"\[\d+[a-z]?(?:\s*[,;]\s*\d+[a-z]?){2,}\]", unit.spoken_text):
            issues.append(
                {
                    "code": "dense_citation_cluster",
                    "unit_id": unit.id,
                    "detail": unit.spoken_text[:160],
                }
            )

    for expected_order, unit in enumerate(document.narration_units):
        if unit.order != expected_order or unit.id != f"unit-{expected_order:05d}":
            issues.append(
                {
                    "code": "unstable_unit_order",
                    "unit_id": unit.id,
                    "detail": f"stored order {unit.order}, expected {expected_order}",
                }
            )

    on_demand_block_count = 0
    for block in document.blocks:
        units = units_by_block.get(block.id, [])
        if block.source.attributes.get("narration_disposition") == "on_demand":
            # Footnote bodies are deliberately kept out of linear narration and shown on demand.
            on_demand_block_count += 1
            if units:
                issues.append(
                    {
                        "code": "on_demand_block_narrated",
                        "block_id": block.id,
                        "detail": block.text[:160],
                    }
                )
            continue
        if block.kind in PROSE_KINDS:
            reconstructed = "".join(unit.text for unit in units if unit.kind == "sentence")
            if reconstructed != block.text:
                issues.append(
                    {
                        "code": "segmentation_not_lossless",
                        "block_id": block.id,
                        "detail": block.text[:160],
                    }
                )
        if block.kind == "image" and not units:
            issues.append(
                {
                    "code": "image_not_in_narration",
                    "block_id": block.id,
                    "detail": str(block.source.attributes.get("src") or block.text)[:160],
                }
            )

    issue_counts = Counter(issue["code"] for issue in issues)
    link_count = sum(len(block.source.attributes.get("links", [])) for block in document.blocks)
    return {
        "schema": "dense-reader-audit-spike-v1",
        "slug": document.slug,
        "block_count": len(document.blocks),
        "narration_unit_count": len(document.narration_units),
        "source_kinds": dict(sorted(Counter(unit.source.source_kind for unit in document.narration_units).items())),
        "link_count": link_count,
        "on_demand_block_count": on_demand_block_count,
        "issue_counts": dict(sorted(issue_counts.items())),
        "issues": issues,
    }


def write_audit(audit: dict, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "audit.json").write_text(
        json.dumps(audit, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    lines = [
        f"# Extraction audit: {audit['slug']}",
        "",
        f"{audit['block_count']} blocks; {audit['narration_unit_count']} narration units; "
        f"{audit['link_count']} retained links; "
        f"{audit.get('on_demand_block_count', 0)} blocks shown on demand instead of narrated.",
        "",
        "| Issue | Count |",
        "| --- | ---: |",
    ]
    lines.extend(f"| {code} | {count} |" for code, count in audit["issue_counts"].items())
    if not audit["issue_counts"]:
        lines.append("| None detected | 0 |")
    lines.extend(["", "## Review items", ""])
    lines.extend(
        f"- `{issue['code']}` at `{issue.get('unit_id') or issue.get('block_id')}`: "
        f"{str(issue.get('detail', '')).replace(chr(10), ' ')}"
        for issue in audit["issues"]
    )
    if not audit["issues"]:
        lines.append("- None detected")
    lines.append("")
    (output_dir / "audit.md").write_text("\n".join(lines), encoding="utf-8")
