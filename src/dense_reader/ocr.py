from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse

from rapidocr import RapidOCR

from .capture import capture_url
from .models import SpikeDocument
from .report import write_document
from .segment import segment_blocks


def _image_suffix(url: str) -> str:
    suffix = Path(urlparse(url).path).suffix.lower()
    return suffix if suffix in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"} else ".img"


def ocr_document_images(document: SpikeDocument, run_dir: Path) -> dict[str, list[dict]]:
    image_dir = run_dir / "images"
    ocr_dir = run_dir / "ocr"
    image_dir.mkdir(parents=True, exist_ok=True)
    ocr_dir.mkdir(parents=True, exist_ok=True)
    engine = RapidOCR()
    results_by_block: dict[str, list[dict]] = {}

    for block in document.blocks:
        if block.kind != "image":
            continue
        image_url = str(block.source.attributes.get("src") or "")
        if not image_url:
            block.warnings.append("image has no source URL; OCR skipped")
            continue

        image_path = image_dir / f"{block.id}{_image_suffix(image_url)}"
        capture_url(image_url, image_path, timeout_seconds=120.0)
        output = engine(image_path)
        lines: list[dict] = []
        if output.txts and output.scores and output.boxes is not None:
            for text, confidence, box in zip(output.txts, output.scores, output.boxes, strict=True):
                lines.append(
                    {
                        "text": text,
                        "confidence": float(confidence),
                        "box": box.tolist(),
                    }
                )
        scores = [line["confidence"] for line in lines]
        block.source.attributes.update(
            {
                "local_image_path": image_path.relative_to(run_dir).as_posix(),
                "ocr_engine": "RapidOCR/ONNX Runtime",
                "ocr_line_count": len(lines),
                "ocr_mean_confidence": sum(scores) / len(scores) if scores else None,
            }
        )
        ocr_block_warning = "OCR text is machine-derived and should be verified against the image"
        if ocr_block_warning not in block.warnings:
            block.warnings.append(ocr_block_warning)
        results_by_block[block.id] = lines
        (ocr_dir / f"{block.id}.json").write_text(
            json.dumps(
                {
                    "block_id": block.id,
                    "image_url": image_url,
                    "image_path": image_path.relative_to(run_dir).as_posix(),
                    "lines": lines,
                    "elapsed_seconds": output.elapse,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    document.narration_units = segment_blocks(document.blocks, image_ocr=results_by_block)
    ocr_warning = "image OCR generated locally with RapidOCR research adapter"
    if ocr_warning not in document.warnings:
        document.warnings.append(ocr_warning)
    write_document(document, run_dir)
    (ocr_dir / "summary.json").write_text(
        json.dumps(
            {
                "images_processed": len(results_by_block),
                "lines_detected": sum(len(lines) for lines in results_by_block.values()),
                "blocks": {block_id: len(lines) for block_id, lines in results_by_block.items()},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return results_by_block
