from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Literal
from urllib.parse import urlparse

from .models import NarrationUnit


Disposition = Literal["speak", "inspect"]
CitationMode = Literal["inline", "announce", "defer"]
QuoteMode = Literal["semantic", "explicit"]

MULTIPLIER_RANGE = re.compile(
    r"(?<![\w.])(?P<low>\d+(?:\.\d+)?)\s*[–—-]\s*"
    r"(?P<high>\d+(?:\.\d+)?)\s*[xX×](?![\w-])"
    r"(?=\s+(?:the\s+)?(?:human|faster|slower|speed|baseline|throughput|performance)\b)"
)
PARENTHETICAL = re.compile(r"\([^()]+\)")
CITATION_YEAR = re.compile(r"\b(?:19|20)\d{2}[a-z]?\b")
AUTHOR_YEAR = re.compile(r"\b[A-Z][A-Za-z'’-]+(?:\s+et\s+al\.)?\s*,\s*(?:19|20)\d{2}")
CURLY_QUOTE = re.compile(r"“([^”]+)”")
STRAIGHT_QUOTE = re.compile(r'"([^"\n]+)"')
ISO_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}\s+\S")
COMPLEX_NOTATION = re.compile(r"(?:\\\(|\\[A-Za-z]+|\{[^{}]+\}|\^[{\w])")

# Dense-table policy (decision 2026-11-14, “Keep references quiet and use an
# interruptible table pause”). The segmenter and narration preparation both use
# these, so the announcement, disposition, and pause are defined only here.
DENSE_TABLE_ANNOUNCEMENT = "A dense table is available for inspection."
TABLE_PLACEHOLDER_ANNOUNCEMENT = "Table available for inspection."
TABLE_PAUSE_SECONDS = 2.0
TABLE_CONTEXT_KINDS = {"ocr_table", "table", "table_placeholder"}


def table_inspection_attributes() -> dict[str, object]:
    """Source attributes for a unit that announces a table and then pauses for inspection."""
    return {"narration_disposition": "inspect", "pause_after_seconds": TABLE_PAUSE_SECONDS}


@dataclass(frozen=True, slots=True)
class NarrationPolicy:
    citation_mode: CitationMode = "defer"
    quote_mode: QuoteMode = "semantic"


@dataclass(frozen=True, slots=True)
class Transformation:
    rule: str
    original: str
    replacement: str
    reason: str
    source_start: int | None = None
    source_end: int | None = None


@dataclass(frozen=True, slots=True)
class Annotation:
    kind: str
    text: str
    source_start: int
    source_end: int


@dataclass(slots=True)
class PreparedNarration:
    source_text: str
    input_spoken_text: str
    spoken_text: str
    disposition: Disposition = "speak"
    pause_recommended: bool = False
    pause_after_seconds: float = 0.0
    transformations: list[Transformation] = field(default_factory=list)
    annotations: list[Annotation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def prepare_unit(
    unit: NarrationUnit,
    *,
    policy: NarrationPolicy | None = None,
    context_kind: str | None = None,
) -> PreparedNarration:
    policy = policy or NarrationPolicy()
    prepared = PreparedNarration(
        source_text=unit.text,
        input_spoken_text=unit.spoken_text,
        spoken_text=unit.spoken_text,
        warnings=list(unit.warnings),
    )
    prepared.annotations.extend(_semantic_annotations(unit.text))

    marked_for_inspection = unit.source.attributes.get("narration_disposition") == "inspect"
    if context_kind in TABLE_CONTEXT_KINDS or marked_for_inspection:
        prepared.disposition = "inspect"
        prepared.pause_recommended = True
        prepared.pause_after_seconds = float(
            unit.source.attributes.get("pause_after_seconds") or TABLE_PAUSE_SECONDS
        )
        if marked_for_inspection:
            # The segmenter already produced the announcement; keep its wording.
            replacement = prepared.spoken_text
        elif context_kind == "table_placeholder":
            replacement = TABLE_PLACEHOLDER_ANNOUNCEMENT
        else:
            replacement = DENSE_TABLE_ANNOUNCEMENT
        if prepared.spoken_text != replacement:
            prepared.transformations.append(
                Transformation(
                    rule="inspect_dense_table",
                    original=prepared.spoken_text,
                    replacement=replacement,
                    reason="dense tabular content is not reliably comprehensible as linear speech",
                    source_start=0,
                    source_end=len(unit.text),
                )
            )
            prepared.spoken_text = replacement

    prepared.spoken_text = _defer_linked_footnote(unit, prepared)
    prepared.spoken_text = _expand_multiplier_ranges(unit.text, prepared)
    prepared.spoken_text = _apply_citation_policy(unit.text, prepared, policy.citation_mode)
    prepared.spoken_text = _apply_quote_policy(unit.text, prepared, policy.quote_mode)

    if unit.source.source_kind == "image_ocr" and ISO_DATE_PREFIX.search(unit.text.strip()):
        prepared.warnings.append(
            "OCR unit begins with a date and continues with other text; verify date, heading, and prose boundaries"
        )
    if COMPLEX_NOTATION.search(unit.text):
        prepared.annotations.append(
            Annotation(
                kind="complex_notation",
                text=unit.text,
                source_start=0,
                source_end=len(unit.text),
            )
        )
        prepared.warnings.append(
            "complex notation retained for inspection; no automatic verbalization policy selected"
        )
    return prepared


def _semantic_annotations(source_text: str) -> list[Annotation]:
    annotations: list[Annotation] = []
    for pattern in (CURLY_QUOTE, STRAIGHT_QUOTE):
        for match in pattern.finditer(source_text):
            annotations.append(
                Annotation(
                    kind="quotation",
                    text=match.group(1),
                    source_start=match.start(1),
                    source_end=match.end(1),
                )
            )
    for match in PARENTHETICAL.finditer(source_text):
        if _is_bibliographic_citation(match.group(0)):
            annotations.append(
                Annotation(
                    kind="bibliographic_citation",
                    text=match.group(0),
                    source_start=match.start(),
                    source_end=match.end(),
                )
            )
    return sorted(annotations, key=lambda item: (item.source_start, item.source_end, item.kind))


def _is_bibliographic_citation(text: str) -> bool:
    content = text[1:-1]
    if not CITATION_YEAR.search(content):
        return False
    return bool("et al." in content or ";" in content or AUTHOR_YEAR.search(content))


def _source_offsets(source_text: str, fragment: str) -> tuple[int | None, int | None]:
    start = source_text.find(fragment)
    return (start, start + len(fragment)) if start >= 0 else (None, None)


def _is_footnote_link(text: str, url: str) -> bool:
    if not text.isdigit():
        return False
    parsed = urlparse(url)
    marker = f"{parsed.path}#{parsed.fragment}".casefold()
    return any(token in marker for token in ("#fn", "footnote", "#note"))


def _defer_linked_footnote(unit: NarrationUnit, prepared: PreparedNarration) -> str:
    spoken = prepared.spoken_text
    links = unit.source.attributes.get("links", [])
    for link in links:
        marker = str(link.get("text") or "").strip()
        url = str(link.get("url") or "")
        if not _is_footnote_link(marker, url):
            continue
        match = re.search(rf"(?P<body>[.!?][\"”’]?)\s*{re.escape(marker)}\s*$", spoken)
        if not match:
            continue
        original = spoken[match.start() :]
        replacement = match.group("body")
        start, end = _source_offsets(unit.text, original.strip())
        prepared.transformations.append(
            Transformation(
                rule="defer_linked_footnote_marker",
                original=original,
                replacement=replacement,
                reason="confirmed linked footnote marker remains available from the source passage",
                source_start=start,
                source_end=end,
            )
        )
        spoken = spoken[: match.start()] + replacement
    return spoken

def _expand_multiplier_ranges(source_text: str, prepared: PreparedNarration) -> str:
    spoken = prepared.spoken_text
    matches = list(MULTIPLIER_RANGE.finditer(spoken))
    for match in reversed(matches):
        original = match.group(0)
        replacement = f"{match.group('low')} to {match.group('high')} times"
        start, end = _source_offsets(source_text, original)
        prepared.transformations.append(
            Transformation(
                rule="expand_multiplier_range",
                original=original,
                replacement=replacement,
                reason="make an unambiguous numeric multiplier range pronounceable",
                source_start=start,
                source_end=end,
            )
        )
        spoken = spoken[: match.start()] + replacement + spoken[match.end() :]
    return spoken


def _apply_citation_policy(
    source_text: str,
    prepared: PreparedNarration,
    mode: CitationMode,
) -> str:
    if mode == "inline":
        return prepared.spoken_text
    spoken = prepared.spoken_text
    matches = [match for match in PARENTHETICAL.finditer(spoken) if _is_bibliographic_citation(match.group(0))]
    if not matches:
        return spoken
    for match in reversed(matches):
        original = match.group(0)
        replacement = ", citation available" if mode == "announce" else ""
        start, end = _source_offsets(source_text, original)
        prepared.transformations.append(
            Transformation(
                rule=f"citation_{mode}",
                original=original,
                replacement=replacement,
                reason="bibliographic detail remains anchored in visible source text",
                source_start=start,
                source_end=end,
            )
        )
        spoken = spoken[: match.start()] + replacement + spoken[match.end() :]
    return re.sub(r"\s+([,.;:!?])", r"\1", re.sub(r" {2,}", " ", spoken)).strip()


def _apply_quote_policy(source_text: str, prepared: PreparedNarration, mode: QuoteMode) -> str:
    if mode == "semantic":
        return prepared.spoken_text
    spoken = prepared.spoken_text
    matches = []
    for pattern in (CURLY_QUOTE, STRAIGHT_QUOTE):
        matches.extend(pattern.finditer(spoken))
    for match in sorted(matches, key=lambda item: item.start(), reverse=True):
        original = match.group(0)
        replacement = f"quote, {match.group(1)}, end quote"
        start, end = _source_offsets(source_text, original)
        prepared.transformations.append(
            Transformation(
                rule="explicit_quotation",
                original=original,
                replacement=replacement,
                reason="make quotation boundaries audible",
                source_start=start,
                source_end=end,
            )
        )
        spoken = spoken[: match.start()] + replacement + spoken[match.end() :]
    return spoken
