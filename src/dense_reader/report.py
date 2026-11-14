from __future__ import annotations

import html
import json
from pathlib import Path

from .models import SpikeDocument


def write_document(document: SpikeDocument, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "document.spike.json").write_text(
        json.dumps(document.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    rows: list[str] = []
    for block in document.blocks:
        attributes = html.escape(json.dumps(block.source.attributes, ensure_ascii=False))
        image_path = block.source.attributes.get("local_image_path") or (
            block.source.attributes.get("src") if block.kind == "image" else None
        )
        preview = (
            f'<a href="{html.escape(str(image_path))}"><img class="preview" '
            f'src="{html.escape(str(image_path))}" alt="Source preview"></a>'
            if image_path
            else ""
        )
        rows.append(
            "<tr>"
            f"<td>{block.order}</td>"
            f"<td><code>{html.escape(block.kind)}</code></td>"
            f"<td>{preview}{html.escape(block.text)}</td>"
            f"<td><code>{html.escape(block.source.locator)}</code><br>{attributes}</td>"
            f"<td>{html.escape('; '.join(block.warnings))}</td>"
            "</tr>"
        )

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(document.title or document.slug)} — extraction review</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #202124; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border: 1px solid #d0d7de; padding: .55rem; text-align: left; vertical-align: top; }}
th {{ position: sticky; top: 0; background: #f6f8fa; }}
td:nth-child(1) {{ width: 4rem; }}
td:nth-child(2) {{ width: 7rem; }}
td:nth-child(4) {{ width: 25%; overflow-wrap: anywhere; }}
code {{ font-size: .85em; }}
.preview {{ display: block; max-width: min(32rem, 100%); max-height: 24rem; margin: 0 0 .65rem; }}
</style>
</head>
<body>
<h1>{html.escape(document.title or document.slug)}</h1>
<p><a href="{html.escape(document.source_url)}">Requested source</a> ·
{len(document.blocks)} blocks · {len(document.narration_units)} narration units</p>
<table>
<thead><tr><th>#</th><th>Kind</th><th>Extracted content</th><th>Source</th><th>Warnings</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
</body>
</html>
"""
    (output_dir / "review.html").write_text(page, encoding="utf-8")
