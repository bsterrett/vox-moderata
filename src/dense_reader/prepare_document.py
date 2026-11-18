"""Prepare a whole segmented document for listening.

This connects the provider-neutral narration rules (quiet references, table
announcements and pauses) to complete documents and adds a reviewed,
document-specific policy file:

- ``skip``: sections announced once and not narrated, such as a reference list;
- ``on_demand``: blocks shown on screen but not narrated, such as a stray note;
- ``readings``: spoken readings for notation, written by an AI agent and marked
  as generated wherever they are shown.

Exact source text is never changed. Every spoken change is recorded on the unit
as a transformation, and preparation fails if narrated text would still contain
LaTeX, so nothing unreadable is sent to a paid speech service unnoticed.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .models import SpikeDocument
from .narration import NarrationPolicy, prepare_unit

SCHEMA = "dense-reader-prepared-spike-v1"
LATEX_FRAGMENT = re.compile(r"\\\((.+?)\\\)|\\\[(.+?)\\\]", re.DOTALL)
LEFTOVER_NOTATION = re.compile(r"\\[()\[\]]|\\[A-Za-z]+")
# What a LaTeX-to-HTML converter leaves when it cannot run a command: the command's
# name is dropped and its arguments remain as a paragraph, such as
# "listing[Listing][List of Listings]" from \DeclareCaptionType. A block that is
# only an optional bare word followed by bracketed groups is kept on screen, unread.
CONVERSION_LEFTOVER = re.compile(r"(?:[A-Za-z@]+\*?)?(?:\[[^\[\]]*\]|\{[^{}]*\})+")
LEFTOVER_KINDS = {"paragraph", "heading", "list_item"}
LEFTOVER_MAX_CHARACTERS = 200


@dataclass(frozen=True, slots=True)
class SkipRange:
    start: str
    end: str | None
    announcement: str


@dataclass(slots=True)
class DocumentPolicy:
    skip: list[SkipRange] = field(default_factory=list)
    on_demand: list[str] = field(default_factory=list)
    readings: dict[str, str] = field(default_factory=dict)
    reading_author: str = ""

    @classmethod
    def load(cls, path: Path) -> "DocumentPolicy":
        payload = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            skip=[SkipRange(item["start"], item.get("end"), item["announcement"]) for item in payload.get("skip", [])],
            on_demand=list(payload.get("on_demand", [])),
            readings=dict(payload.get("readings", {})),
            reading_author=str(payload.get("reading_author", "")),
        )


def latex_fragments(text: str) -> list[str]:
    """Inline or display LaTeX expressions, including their delimiters."""
    return [match.group(0) for match in LATEX_FRAGMENT.finditer(text)]


def _heading_index(blocks, text: str) -> int:
    matches = [index for index, block in enumerate(blocks) if block.kind == "heading" and block.text.strip() == text]
    if len(matches) != 1:
        raise ValueError(f"Policy heading must match exactly one heading, found {len(matches)}: {text!r}")
    return matches[0]


def prepare_document(
    document: SpikeDocument,
    *,
    narration_policy: NarrationPolicy | None = None,
    document_policy: DocumentPolicy | None = None,
) -> tuple[SpikeDocument, dict]:
    """Return a prepared copy of ``document`` and a review report."""
    narration_policy = narration_policy or NarrationPolicy()
    document_policy = document_policy or DocumentPolicy()
    prepared = copy.deepcopy(document)
    blocks = prepared.blocks
    block_index = {block.id: index for index, block in enumerate(blocks)}

    announcements: dict[str, str] = {}
    for skip in document_policy.skip:
        start = _heading_index(blocks, skip.start)
        end = _heading_index(blocks, skip.end) if skip.end else len(blocks)
        if end <= start:
            raise ValueError(f"Skip range ends before it starts: {skip.start!r}")
        skipped = blocks[start + 1 : end]
        entries = sum(block.kind != "heading" for block in skipped)
        announcements[blocks[start].id] = skip.announcement.format(entries=entries)
        for block in skipped:
            block.source.attributes["narration_disposition"] = "skipped"
            block.source.attributes["skipped_with"] = blocks[start].id

    for prefix in document_policy.on_demand:
        matches = [block for block in blocks if block.text.strip().startswith(prefix)]
        if not matches:
            raise ValueError(f"On-demand prefix matches no block: {prefix!r}")
        for block in matches:
            block.source.attributes["narration_disposition"] = "on_demand"
            block.source.attributes.setdefault("reference_kind", "note")

    leftovers = 0
    for block in blocks:
        text = block.text.strip()
        if (block.kind in LEFTOVER_KINDS and len(text) <= LEFTOVER_MAX_CHARACTERS
                and "narration_disposition" not in block.source.attributes and CONVERSION_LEFTOVER.fullmatch(text)):
            block.source.attributes["narration_disposition"] = "on_demand"
            block.source.attributes["reference_kind"] = "conversion_leftover"
            leftovers += 1

    used_readings: set[str] = set()
    transformation_count = 0
    kept = []
    for unit in prepared.narration_units:
        block = blocks[block_index[unit.block_id]]
        disposition = block.source.attributes.get("narration_disposition")
        if disposition in {"skipped", "on_demand"}:
            continue
        changes: list[dict] = []
        if block.id in announcements and unit.kind == "heading":
            announcement = announcements[block.id]
            changes.append({"rule": "announce_skipped_section", "original": unit.spoken_text,
                            "replacement": announcement, "generated": False})
            unit.spoken_text = announcement
            unit.source.attributes["skipped_section_announcement"] = True
        else:
            result = prepare_unit(unit, policy=narration_policy, context_kind=block.kind)
            for transformation in result.transformations:
                changes.append({**asdict(transformation), "generated": False})
            unit.spoken_text = result.spoken_text
            if result.disposition == "inspect":
                unit.source.attributes["narration_disposition"] = "inspect"
                unit.source.attributes["pause_after_seconds"] = result.pause_after_seconds

            readings = []
            for fragment in latex_fragments(unit.spoken_text):
                reading = document_policy.readings.get(fragment)
                if reading is None:
                    continue
                used_readings.add(fragment)
                unit.spoken_text = unit.spoken_text.replace(fragment, reading, 1)
                readings.append({"original": fragment, "reading": reading})
                changes.append({"rule": "ai_reading_of_notation", "original": fragment, "replacement": reading,
                                "generated": True, "author": document_policy.reading_author})
            if readings:
                unit.source.attributes["ai_readings"] = readings
        unit.spoken_text = re.sub(r"\s{2,}", " ", unit.spoken_text).strip()
        if changes:
            unit.source.attributes["transformations"] = changes
            transformation_count += len(changes)
        kept.append(unit)

    unresolved = sorted({fragment for unit in kept for fragment in latex_fragments(unit.spoken_text)})
    leftover = sorted({unit.id for unit in kept if LEFTOVER_NOTATION.search(unit.spoken_text)})
    if unresolved or leftover:
        raise ValueError(
            "Narrated text still contains LaTeX; add readings to the policy file: "
            + json.dumps({"fragments": unresolved, "units": leftover}, ensure_ascii=False)
        )
    for order, unit in enumerate(kept):
        unit.order = order
    prepared.narration_units = kept
    prepared.schema = SCHEMA
    prepared.warnings = [*prepared.warnings, "narration prepared for listening; see transformations on each unit"]

    report = {
        "schema": SCHEMA,
        "units_before": len(document.narration_units),
        "units_after": len(kept),
        "skipped_sections": [
            {"heading": blocks[block_index[block_id]].text, "announcement": text} for block_id, text in announcements.items()
        ],
        "on_demand_blocks": sum(block.source.attributes.get("narration_disposition") == "on_demand" for block in blocks),
        "conversion_leftovers": leftovers,
        "inspect_units": sum(unit.source.attributes.get("narration_disposition") == "inspect" for unit in kept),
        "ai_readings_used": len(used_readings),
        "ai_readings_unused": sorted(set(document_policy.readings) - used_readings),
        "transformations": transformation_count,
        "spoken_characters": sum(len(unit.spoken_text) for unit in kept),
    }
    return prepared, report


# SVG figures are shown only as images, where scripts never run; files that carry
# active content anyway are not kept.
UNSAFE_SVG = re.compile(rb"<script|<foreignObject|\son[a-z]+\s*=|javascript:", re.IGNORECASE)


def _image_suffix(url: str) -> str:
    suffix = Path(urlparse(url).path).suffix.lower()
    return suffix if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"} else ".png"


def fetch_figures(document: SpikeDocument, run_dir: Path) -> int:
    """Copy remote figure images into the run so a private bundle never loads them from the source site."""
    from .capture import capture_url

    count = 0
    for block in document.blocks:
        attributes = block.source.attributes
        source = str(attributes.get("src") or "")
        if block.kind != "image" or attributes.get("local_image_path") or not source.startswith(("http://", "https://")):
            continue
        relative = f"images/{block.id}{_image_suffix(source)}"
        target = run_dir / relative
        if not target.exists():
            capture_url(source, target, timeout_seconds=60.0)
        if target.suffix == ".svg" and UNSAFE_SVG.search(target.read_bytes()):
            target.unlink()
            attributes["figure_omitted"] = "The SVG file contains scripts or event handlers"
            continue
        attributes["local_image_path"] = relative
        count += 1
    return count
