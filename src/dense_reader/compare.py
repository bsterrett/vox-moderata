from __future__ import annotations

import json
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from .models import Block, SpikeDocument


def _normalize_heading(text: str) -> str:
    normalized = re.sub(r"\bappendix\s+", "", text, flags=re.IGNORECASE)
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized.lower())
    return " ".join(normalized.split())


def _block_counts(document: SpikeDocument) -> dict[str, int]:
    return dict(sorted(Counter(block.kind for block in document.blocks).items()))


def _heading_record(block: Block) -> dict:
    return {"block_id": block.id, "order": block.order, "text": block.text}


def compare_documents(reference: SpikeDocument, candidate: SpikeDocument) -> dict:
    reference_headings = [block for block in reference.blocks if block.kind == "heading"]
    candidate_headings = [block for block in candidate.blocks if block.kind == "heading"]
    available = set(range(len(candidate_headings)))
    matches: list[dict] = []
    unmatched_reference: list[Block] = []

    for reference_heading in reference_headings:
        reference_normalized = _normalize_heading(reference_heading.text)
        scored = [
            (
                SequenceMatcher(
                    None,
                    reference_normalized,
                    _normalize_heading(candidate_headings[index].text),
                    autojunk=False,
                ).ratio(),
                index,
            )
            for index in available
        ]
        score, candidate_index = max(scored, default=(0.0, -1))
        if score < 0.76:
            unmatched_reference.append(reference_heading)
            continue
        available.remove(candidate_index)
        candidate_heading = candidate_headings[candidate_index]
        matches.append(
            {
                "reference": _heading_record(reference_heading),
                "candidate": _heading_record(candidate_heading),
                "similarity": round(score, 3),
                "exact_after_normalization": score == 1.0,
                "reference_index": reference_headings.index(reference_heading),
                "candidate_index": candidate_index,
            }
        )

    ordered_matches = sorted(matches, key=lambda match: match["reference_index"])
    ordering_inversions = sum(
        current["candidate_index"] < previous["candidate_index"]
        for previous, current in zip(ordered_matches, ordered_matches[1:], strict=False)
    )
    return {
        "schema": "dense-reader-comparison-spike-v1",
        "reference": {
            "slug": reference.slug,
            "title": reference.title,
            "block_count": len(reference.blocks),
            "narration_unit_count": len(reference.narration_units),
            "block_kinds": _block_counts(reference),
            "heading_count": len(reference_headings),
        },
        "candidate": {
            "slug": candidate.slug,
            "title": candidate.title,
            "block_count": len(candidate.blocks),
            "narration_unit_count": len(candidate.narration_units),
            "block_kinds": _block_counts(candidate),
            "heading_count": len(candidate_headings),
        },
        "heading_matches": ordered_matches,
        "reference_only_headings": [_heading_record(block) for block in unmatched_reference],
        "candidate_only_headings": [
            _heading_record(candidate_headings[index]) for index in sorted(available)
        ],
        "heading_ordering_inversions": ordering_inversions,
    }


def _escape_markdown(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def write_comparison(comparison: dict, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "comparison.json").write_text(
        json.dumps(comparison, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    reference = comparison["reference"]
    candidate = comparison["candidate"]
    fuzzy = [
        match for match in comparison["heading_matches"] if not match["exact_after_normalization"]
    ]
    lines = [
        "# Document structure comparison",
        "",
        f"Reference: `{reference['slug']}`. Candidate: `{candidate['slug']}`.",
        "",
        "| Metric | Reference | Candidate |",
        "| --- | ---: | ---: |",
        f"| Blocks | {reference['block_count']} | {candidate['block_count']} |",
        f"| Narration units | {reference['narration_unit_count']} | {candidate['narration_unit_count']} |",
        f"| Headings | {reference['heading_count']} | {candidate['heading_count']} |",
        f"| Images | {reference['block_kinds'].get('image', 0)} | {candidate['block_kinds'].get('image', 0)} |",
        f"| Tables | {reference['block_kinds'].get('table', 0)} | {candidate['block_kinds'].get('table', 0)} |",
        "",
        f"Matched headings: {len(comparison['heading_matches'])}; fuzzy matches requiring review: "
        f"{len(fuzzy)}; ordering inversions: {comparison['heading_ordering_inversions']}.",
        "",
        "## Reference-only headings",
        "",
    ]
    lines.extend(
        f"- block {heading['order']}: {_escape_markdown(heading['text'])}"
        for heading in comparison["reference_only_headings"]
    )
    if not comparison["reference_only_headings"]:
        lines.append("- None")
    lines.extend(["", "## Candidate-only headings", ""])
    lines.extend(
        f"- block {heading['order']}: {_escape_markdown(heading['text'])}"
        for heading in comparison["candidate_only_headings"]
    )
    if not comparison["candidate_only_headings"]:
        lines.append("- None")
    lines.extend(["", "## Fuzzy heading matches", ""])
    lines.extend(
        "- "
        f"{_escape_markdown(match['reference']['text'])} ↔ "
        f"{_escape_markdown(match['candidate']['text'])} "
        f"({match['similarity']:.3f})"
        for match in fuzzy
    )
    if not fuzzy:
        lines.append("- None")
    lines.extend(
        [
            "",
            "This report compares extracted structure, not semantic correctness. A match does not prove that the "
            "underlying paragraphs, equations, citations, or visual reading order agree.",
            "",
        ]
    )
    (output_dir / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
