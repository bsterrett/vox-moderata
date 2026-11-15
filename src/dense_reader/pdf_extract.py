from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc import DoclingDocument

from .models import GENERATED_PLACEHOLDER_WARNING, Block, SourceRef
from .narration import TABLE_PLACEHOLDER_ANNOUNCEMENT


LABEL_TO_KIND = {
    "title": "heading",
    "section_header": "heading",
    "text": "paragraph",
    "paragraph": "paragraph",
    "caption": "paragraph",
    "footnote": "paragraph",
    "reference": "paragraph",
    "handwritten_text": "paragraph",
    "list_item": "list_item",
    "picture": "image",
    "chart": "image",
    "table": "table",
    "code": "code",
    "formula": "unknown",
}
VISUAL_LABELS = {"picture", "chart", "table"}


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "value"):
        return value.value
    return str(value)


def convert_pdf(pdf_path: Path, output_dir: Path) -> DoclingDocument:
    output_dir.mkdir(parents=True, exist_ok=True)
    pipeline_options = PdfPipelineOptions()
    pipeline_options.generate_page_images = True
    pipeline_options.generate_picture_images = True
    pipeline_options.images_scale = 2
    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
        }
    )
    result = converter.convert(pdf_path)
    document = result.document
    document.save_as_json(output_dir / "docling.json")
    document.save_as_markdown(output_dir / "docling.md")
    document.save_as_html(output_dir / "docling.html")
    return document


def blocks_from_docling(
    document: DoclingDocument,
    source_url: str,
    *,
    image_dir: Path | None = None,
    image_path_prefix: str = "images",
) -> tuple[str | None, list[Block]]:
    title: str | None = None
    blocks: list[Block] = []

    for item, level in document.iterate_items():
        label = item.label.value
        if label not in LABEL_TO_KIND:
            continue

        text = " ".join((getattr(item, "text", "") or "").split())
        if label == "title" and text and title is None:
            title = text
        if not text and label not in {"picture", "chart", "table", "formula"}:
            continue

        order = len(blocks)
        locator = str(getattr(item, "self_ref", ""))
        provenance = [_jsonable(entry) for entry in (getattr(item, "prov", None) or [])]
        attributes: dict[str, Any] = {
            "docling_label": label,
            "hierarchy_level": level,
            "provenance": provenance,
        }
        links: list[dict[str, str]] = []
        hyperlink = getattr(item, "hyperlink", None)
        if hyperlink:
            links.append({"text": text, "url": str(hyperlink)})
        for url in re.findall(r"https?://[^\s)]+", text):
            normalized_url = url.rstrip(".,;:")
            if all(link["url"] != normalized_url for link in links):
                links.append({"text": normalized_url, "url": normalized_url})
        if links:
            attributes["links"] = links
        captions = getattr(item, "captions", None)
        if captions:
            attributes["captions"] = [_jsonable(caption) for caption in captions]
            caption_text = item.caption_text(document).strip()
            if caption_text:
                attributes["caption_text"] = caption_text

        if label in VISUAL_LABELS and image_dir is not None:
            image = item.get_image(document)
            if image is not None:
                image_dir.mkdir(parents=True, exist_ok=True)
                filename = f"block-{order:05d}.png"
                image.save(image_dir / filename, format="PNG")
                attributes.update(
                    {
                        "local_image_path": f"{image_path_prefix}/{filename}",
                        "image_width": image.width,
                        "image_height": image.height,
                    }
                )

        warnings: list[str] = []
        if not text:
            text = {
                "picture": "Figure available for inspection.",
                "chart": "Chart available for inspection.",
                "table": TABLE_PLACEHOLDER_ANNOUNCEMENT,
                "formula": "Formula available for inspection.",
            }[label]
            attributes["generated_placeholder"] = True
            warnings.append(GENERATED_PLACEHOLDER_WARNING)
        if label in VISUAL_LABELS and "local_image_path" not in attributes:
            warnings.append("visual crop unavailable; source text and PDF provenance retained")
        blocks.append(
            Block(
                id=f"block-{order:05d}",
                order=order,
                kind=LABEL_TO_KIND[label],
                text=text,
                source=SourceRef(
                    source_kind="pdf",
                    source_url=source_url,
                    locator=locator,
                    attributes=attributes,
                ),
                warnings=warnings,
            )
        )

    if title is None:
        title = next((block.text for block in blocks if block.kind == "heading"), None)
    return title, blocks


def write_pdf_summary(document: DoclingDocument, output_path: Path) -> None:
    counts: dict[str, int] = {}
    for item, _ in document.iterate_items():
        label = item.label.value
        counts[label] = counts.get(label, 0) + 1
    output_path.write_text(json.dumps(counts, indent=2, sort_keys=True) + "\n", encoding="utf-8")
