from __future__ import annotations

import re
from urllib.parse import urlsplit

import pysbd

from .models import GENERATED_PLACEHOLDER_WARNING, Block, NarrationUnit, SourceRef
from .narration import DENSE_TABLE_ANNOUNCEMENT, table_inspection_attributes
from .ocr_layout import looks_like_table, prose_chunks


PROSE_KINDS = {"paragraph", "quote", "list_item"}
# Footnote "return to text" arrows appear with or without a text/emoji variation selector.
BACKLINK = r"↩[\ufe0e\ufe0f]?"
SUFFIX_ONLY = re.compile(rf"^(?:[.?!,;:'\"”’]+|\[\d+\]|(?:{BACKLINK}\d*\s*)+)$")
TRAILING_BACKLINKS = re.compile(rf"(?:\s*{BACKLINK}\d*)+\s*$")
RAW_URL = re.compile(r"https?://[^\s)\]}]+")
FOOTNOTE_LABEL = re.compile(r"^\s*(\d+)\b")
# Link text of a footnote's "back to the reference" link: "↩︎", "↩︎2", or LessWrong's "^".
BACKLINK_TEXT = re.compile(rf"^(?:\^|(?:{BACKLINK}\d*\s*)+)$")
# Link text of an in-body note reference such as "4" or "[1]".
NOTE_REFERENCE_TEXT = re.compile(r"^\[?(\d{1,3}|[a-z])\]?$", re.IGNORECASE)


def segment_blocks(
    blocks: list[Block],
    *,
    language: str = "en",
    image_ocr: dict[str, list[dict]] | None = None,
) -> list[NarrationUnit]:
    segmenter = pysbd.Segmenter(language=language, clean=False, char_span=True)
    units: list[NarrationUnit] = []
    image_ocr = image_ocr or {}
    footnotes = _footnote_bodies(blocks)
    note_labels = _note_reference_labels(blocks)

    for block in blocks:
        if block.id in footnotes:
            note_id, continuation = footnotes[block.id]
            label_match = FOOTNOTE_LABEL.match(block.text)
            block.source.attributes.update(
                {
                    "narration_disposition": "on_demand",
                    "reference_kind": "footnote",
                    "reference_label": label_match.group(1) if label_match else note_labels.get(note_id),
                }
            )
            if continuation:
                block.source.attributes["reference_continuation"] = True
            continue
        if block.kind == "heading":
            pieces = [(block.text, 0, len(block.text))]
            unit_kind = "heading"
        elif block.kind in PROSE_KINDS:
            pieces = _sentence_spans(block.text, segmenter)
            unit_kind = "sentence"
        elif block.kind == "image":
            ocr_lines = image_ocr.get(block.id, [])
            if not ocr_lines:
                continue
            _append_image_units(units, block, ocr_lines, segmenter)
            continue
        else:
            pieces = [(block.text, 0, len(block.text))] if block.text else []
            unit_kind = "placeholder"

        for piece_index, (piece, start, end) in enumerate(pieces):
            order = len(units)
            spoken_text, warnings = _spoken_text(piece)
            semantic_attributes: dict[str, object] = {"block_kind": block.kind}
            if block.kind == "quote" or "quote_container" in block.source.attributes:
                # Boundaries are per block here and widened to the whole quotation below.
                semantic_attributes.update(
                    {
                        "quotation_scope": "block",
                        "quotation_start": piece_index == 0,
                        "quotation_end": piece_index == len(pieces) - 1,
                    }
                )
            if unit_kind == "placeholder" and _has_generated_text(block):
                # The text is a generated announcement, not a span of the source item.
                source = SourceRef(
                    source_kind="generated",
                    source_url=block.source.source_url,
                    locator=block.source.locator,
                    attributes={
                        **block.source.attributes,
                        **semantic_attributes,
                        "reason": "announce a non-prose source item that is available for inspection",
                        "announced_source_kind": block.source.source_kind,
                        # A table announcement follows the same inspect-and-pause policy as OCR tables.
                        **(table_inspection_attributes() if block.kind == "table" else {}),
                    },
                )
            else:
                source = _source_span(block.source, start, end, semantic_attributes)
            units.append(
                NarrationUnit(
                    id=f"unit-{order:05d}",
                    order=order,
                    kind=unit_kind,
                    text=piece,
                    spoken_text=spoken_text,
                    block_id=block.id,
                    source=source,
                    warnings=warnings,
                )
            )
    _mark_quotation_boundaries(units)
    return units


def _mark_quotation_boundaries(units: list[NarrationUnit]) -> None:
    """Mark start and end once per multi-block quotation rather than once per paragraph."""
    quotations: dict[str, list[NarrationUnit]] = {}
    for unit in units:
        container = unit.source.attributes.get("quote_container")
        if container and unit.source.attributes.get("quotation_scope") == "block":
            quotations.setdefault(str(container), []).append(unit)
    for quotation in quotations.values():
        for position, unit in enumerate(quotation):
            unit.source.attributes["quotation_start"] = position == 0
            unit.source.attributes["quotation_end"] = position == len(quotation) - 1


def _fragment_id(url: str, prefix: str) -> str | None:
    """Return the note identifier from a "#fn…"/"#fnref…" fragment, or None if it has no such prefix."""
    fragment = urlsplit(url).fragment.casefold()
    if not fragment.startswith(prefix):
        return None
    return fragment[len(prefix) :].lstrip(":")


def _footnote_bodies(blocks: list[Block]) -> dict[str, tuple[str, bool]]:
    """Map footnote-body block IDs to (note identifier, is_continuation).

    A footnote body is a list item, or a block from a split list item, that links
    back to its reference. Other blocks from the same list item belong to that note.
    """
    footnotes: dict[str, tuple[str, bool]] = {}
    containers: dict[str, str] = {}
    for block in blocks:
        note_id = _footnote_backlink_id(block)
        if note_id is None:
            continue
        footnotes[block.id] = (note_id, False)
        container = block.source.attributes.get("item_container")
        if container:
            containers.setdefault(str(container), note_id)
    for block in blocks:
        container = block.source.attributes.get("item_container")
        if block.id not in footnotes and container and str(container) in containers:
            footnotes[block.id] = (containers[str(container)], True)
    return footnotes


def _footnote_backlink_id(block: Block) -> str | None:
    attributes = block.source.attributes
    if block.kind != "list_item" and "item_marker" not in attributes:
        return None
    for link in attributes.get("links", []):
        if not BACKLINK_TEXT.fullmatch(str(link.get("text") or "").strip()):
            continue
        note_id = _fragment_id(str(link.get("url") or ""), "fnref")
        if note_id is not None:
            return note_id
    return None


def _note_reference_labels(blocks: list[Block]) -> dict[str, str]:
    """Map note identifiers to the label used where the body text references them."""
    labels: dict[str, str] = {}
    for block in blocks:
        for link in block.source.attributes.get("links", []):
            url = str(link.get("url") or "")
            if _fragment_id(url, "fnref") is not None:
                continue
            note_id = _fragment_id(url, "fn")
            match = NOTE_REFERENCE_TEXT.fullmatch(str(link.get("text") or "").strip())
            if note_id is not None and match:
                labels.setdefault(note_id, match.group(1))
    return labels


def _has_generated_text(block: Block) -> bool:
    # Older runs only carry the warning; newer PDF runs also set the attribute.
    return bool(block.source.attributes.get("generated_placeholder")) or (
        GENERATED_PLACEHOLDER_WARNING in block.warnings
    )


def _sentence_spans(text: str, segmenter: pysbd.Segmenter) -> list[tuple[str, int, int]]:
    pieces: list[tuple[str, int, int]] = []
    for span in segmenter.segment(text):
        if not span.sent.strip():
            continue
        if pieces and SUFFIX_ONLY.fullmatch(span.sent.strip()):
            previous_text, previous_start, _ = pieces[-1]
            pieces[-1] = (previous_text + span.sent, previous_start, span.end)
        else:
            pieces.append((span.sent, span.start, span.end))
    return pieces


def _spoken_text(source_text: str) -> tuple[str, list[str]]:
    spoken = source_text.strip()
    warnings: list[str] = []
    if TRAILING_BACKLINKS.search(spoken):
        spoken = TRAILING_BACKLINKS.sub("", spoken)
        warnings.append("footnote navigation backlink retained in source text but omitted from speech")
    if RAW_URL.search(spoken):
        def replace_url(match: re.Match[str]) -> str:
            url = match.group(0)
            trailing = ""
            while url and url[-1] in ".,;:":
                trailing = url[-1] + trailing
                url = url[:-1]
            return "link available" + trailing

        spoken = RAW_URL.sub(replace_url, spoken)
        warnings.append("raw URL retained in source text but replaced with a link cue in speech")
    return spoken, warnings


def _source_span(
    source: SourceRef,
    start: int,
    end: int,
    extra_attributes: dict[str, object] | None = None,
) -> SourceRef:
    return SourceRef(
        source_kind=source.source_kind,
        source_url=source.source_url,
        locator=source.locator,
        attributes={
            **source.attributes,
            "character_start": start,
            "character_end": end,
            **(extra_attributes or {}),
        },
    )


def _append_image_units(
    units: list[NarrationUnit],
    block: Block,
    ocr_lines: list[dict],
    segmenter: pysbd.Segmenter,
) -> None:
    generated_source = SourceRef(
        source_kind="generated",
        source_url=block.source.source_url,
        locator=block.source.locator,
        attributes={"reason": "announce transition into or out of image-derived text", "block_id": block.id},
    )
    _append_unit(
        units,
        kind="image_transition",
        text="The article now shows a screenshot. It reads:",
        block=block,
        source=generated_source,
    )

    scores = [float(line["confidence"]) for line in ocr_lines if line.get("confidence") is not None]
    ocr_source = SourceRef(
        source_kind="image_ocr",
        source_url=block.source.source_url,
        locator=block.source.locator,
        attributes={
            **block.source.attributes,
            "mean_confidence": sum(scores) / len(scores) if scores else None,
            "line_count": len(ocr_lines),
        },
    )
    if looks_like_table(ocr_lines):
        _append_unit(
            units,
            kind="placeholder",
            text=DENSE_TABLE_ANNOUNCEMENT,
            block=block,
            source=SourceRef(
                source_kind="generated",
                source_url=block.source.source_url,
                locator=block.source.locator,
                attributes={
                    **block.source.attributes,
                    "reason": "OCR layout contains repeated tabular columns",
                    **table_inspection_attributes(),
                    "ocr_line_count": len(ocr_lines),
                },
            ),
            warnings=[
                "OCR appears tabular; cells remain visible in the source image and are not narrated literally"
            ],
        )
    else:
        for chunk in prose_chunks(ocr_lines):
            chunk_source = SourceRef(
                source_kind=ocr_source.source_kind,
                source_url=ocr_source.source_url,
                locator=ocr_source.locator,
                attributes={
                    **ocr_source.attributes,
                    "ocr_line_indices": chunk.line_indices,
                    "ocr_line_texts": chunk.line_texts,
                },
            )
            for piece, start, end in _sentence_spans(chunk.text, segmenter):
                spoken_text, transformation_warnings = _spoken_text(piece)
                _append_unit(
                    units,
                    kind="image_text",
                    text=piece,
                    spoken_text=spoken_text,
                    block=block,
                    source=_source_span(chunk_source, start, end),
                    warnings=[
                        "text derived from OCR; verify against the source image",
                        *transformation_warnings,
                    ],
                )

    _append_unit(
        units,
        kind="image_transition",
        text="Returning to the article.",
        block=block,
        source=generated_source,
    )


def _append_unit(
    units: list[NarrationUnit],
    *,
    kind: str,
    text: str,
    spoken_text: str | None = None,
    block: Block,
    source: SourceRef,
    warnings: list[str] | None = None,
) -> None:
    order = len(units)
    units.append(
        NarrationUnit(
            id=f"unit-{order:05d}",
            order=order,
            kind=kind,
            text=text,
            spoken_text=spoken_text if spoken_text is not None else text,
            block_id=block.id,
            source=source,
            warnings=warnings or [],
        )
    )
