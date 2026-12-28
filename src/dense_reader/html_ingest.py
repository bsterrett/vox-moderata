"""Capture and extract web pages.

Separate from the command line so the cloud queue worker can use it without the
PDF, OCR, browser, and speech tools that only the owner's computer has.
"""

from __future__ import annotations

from pathlib import Path

from .capture import capture_rendered_url, capture_url
from .models import SpikeDocument
from .report import write_document
from .segment import segment_blocks
from .web_extract import blocks_from_xml, extract_variants, title_from_html


def ingest_html(url: str, slug: str, runs_dir: Path) -> Path:
    run_dir = runs_dir / slug
    source_path = run_dir / "source" / "source.html"
    metadata = capture_url(url, source_path)
    html_text = source_path.read_text(encoding="utf-8", errors="replace")
    selected_html = html_text
    variants = extract_variants(html_text, metadata.resolved_url, run_dir / "extraction-static")
    title, blocks, variant_name = select_best_variant(variants, metadata.resolved_url)
    warnings: list[str] = [f"selected static extraction variant: {variant_name}"]

    if extraction_is_weak(title, blocks):
        rendered_path = run_dir / "source" / "rendered.html"
        rendered_metadata = capture_rendered_url(url, rendered_path)
        rendered_html = rendered_path.read_text(encoding="utf-8", errors="replace")
        rendered_variants = extract_variants(
            rendered_html,
            rendered_metadata.resolved_url,
            run_dir / "extraction-rendered",
        )
        rendered_title, rendered_blocks, rendered_variant = select_best_variant(
            rendered_variants,
            rendered_metadata.resolved_url,
        )
        if extraction_score(rendered_title, rendered_blocks) > extraction_score(title, blocks):
            title = rendered_title
            blocks = rendered_blocks
            metadata = rendered_metadata
            selected_html = rendered_html
            warnings = [
                "static extraction failed quality heuristics; browser-rendered fallback used",
                f"selected rendered extraction variant: {rendered_variant}",
            ]

    if not title or title.strip().isdigit():
        fallback_title = title_from_html(selected_html)
        if fallback_title:
            warnings.append(f"extractor title replaced from page metadata: {title!r}")
            title = fallback_title
    document = SpikeDocument(
        slug=slug,
        source_url=url,
        resolved_url=metadata.resolved_url,
        title=title,
        blocks=blocks,
        narration_units=segment_blocks(blocks),
        warnings=warnings,
    )
    write_document(document, run_dir)
    return run_dir


def extract_html_capture(run_dir: Path, previous: SpikeDocument) -> SpikeDocument:
    """Re-extract a run from the capture it already holds (static, or the rendered
    fallback if that was used), keeping its identity and source addresses."""
    rendered = any("browser-rendered fallback used" in warning for warning in previous.warnings)
    capture = run_dir / "source" / ("rendered.html" if rendered else "source.html")
    html_text = capture.read_text(encoding="utf-8", errors="replace")
    folder = run_dir / ("extraction-rendered" if rendered else "extraction-static")
    title, blocks, variant_name = select_best_variant(extract_variants(html_text, previous.resolved_url, folder),
                                                      previous.resolved_url)
    if not title or title.strip().isdigit():
        title = title_from_html(html_text) or previous.title
    return SpikeDocument(
        slug=previous.slug,
        source_url=previous.source_url,
        resolved_url=previous.resolved_url,
        title=title,
        blocks=blocks,
        narration_units=segment_blocks(blocks),
        warnings=[f"re-extracted from the preserved {'rendered' if rendered else 'static'} capture; "
                  f"selected variant: {variant_name}"],
    )


def extraction_score(title: str | None, blocks: list) -> int:
    text_size = sum(len(block.text) for block in blocks)
    structure_bonus = sum(100 for block in blocks if block.kind == "heading")
    image_bonus = sum(50 for block in blocks if block.kind == "image")
    title_penalty = 2_000 if title and title.strip().isdigit() else 0
    return text_size + structure_bonus + image_bonus - title_penalty


def select_best_variant(variants: dict[str, str], source_url: str) -> tuple[str | None, list, str]:
    candidates = []
    for name, xml in variants.items():
        title, blocks = blocks_from_xml(xml, source_url)
        candidates.append((extraction_score(title, blocks), title, blocks, name))
    _, title, blocks, name = max(candidates, key=lambda item: item[0])
    return title, blocks, name


def extraction_is_weak(title: str | None, blocks: list) -> bool:
    return (
        len(blocks) < 10
        or sum(len(block.text) for block in blocks) < 2_000
        or bool(title and title.strip().isdigit())
    )
