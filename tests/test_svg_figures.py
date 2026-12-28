"""SVG figures, which arXiv's HTML papers often embed as <object> elements."""

import json
from pathlib import Path

import pytest

from dense_reader import prepare_document as preparation
from dense_reader.hosting.bundle import CONTENT_TYPES
from dense_reader.models import Block, SourceRef, SpikeDocument
from dense_reader.web_extract import SVG_MARKER, extract_variants, svg_objects_as_images

PAGE = """<!doctype html><html><head><title>Paper</title></head><body><article>
<h1>A paper about figures</h1>
<p>{text}</p>
<figure id="S5.F2"><object type="image/svg+xml" data="2410.03768v2/codec.svg" class="ltx_graphics" width="181"
 height="94"></object><figcaption>Figure 2: Success rates for each codec.</figcaption></figure>
<p>{text}</p>
<figure><img src="2410.03768v2/diagram.png" alt="Refer to caption"><figcaption>Figure 1: The setup.</figcaption></figure>
<p>{text}</p>
<object data="applet.swf"></object>
</article></body></html>"""


def test_svg_objects_become_images_and_nothing_else_changes() -> None:
    html = '<p>a</p><object type="image/svg+xml" data="x/fig.svg?v=2#top" title="Plot"></object><object data="b.swf"></object>'
    rewritten = svg_objects_as_images(html)
    assert rewritten == f'<p>a</p><img src="x/fig.svg?v=2{SVG_MARKER}" alt="Plot"><object data="b.swf"></object>'
    # An address ending in .svg counts even without a declared type; quotes are escaped.
    assert svg_objects_as_images("<object data='a\".svg'></object>") == (
        f'<img src="a&quot;.svg{SVG_MARKER}" alt="Refer to caption">'
    )


def test_extraction_keeps_svg_figures_with_their_real_address(tmp_path) -> None:
    from dense_reader.html_ingest import select_best_variant

    text = "This sentence gives the extractor enough prose to treat the page as an article. " * 6
    variants = extract_variants(PAGE.format(text=text), "https://arxiv.org/html/2410.03768", tmp_path)
    _, blocks, _ = select_best_variant(variants, "https://arxiv.org/html/2410.03768")
    sources = [block.source.attributes["src"] for block in blocks if block.kind == "image"]
    assert sources == ["https://arxiv.org/html/2410.03768v2/codec.svg", "https://arxiv.org/html/2410.03768v2/diagram.png"]
    inventory = json.loads((tmp_path / "raw-image-inventory.json").read_text(encoding="utf-8"))
    assert all(SVG_MARKER not in item["src"] for item in inventory)


def _figure_document(source: str) -> SpikeDocument:
    block = Block(id="block-1", order=0, kind="image", text="Refer to caption",
                  source=SourceRef(source_kind="html", source_url="https://example.org/", locator="/img",
                                   attributes={"src": source}))
    return SpikeDocument(slug="paper", source_url="https://example.org/", resolved_url="https://example.org/",
                         title="Paper", blocks=[block], narration_units=[])


@pytest.mark.parametrize("content,kept", [
    (b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/></svg>', True),
    (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', False),
    (b'<svg xmlns="http://www.w3.org/2000/svg"><rect onload="alert(1)"/></svg>', False),
    (b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"><rect/></a></svg>', False),
])
def test_svg_figures_are_copied_only_without_active_content(monkeypatch, tmp_path, content, kept) -> None:
    def capture(url, target, timeout_seconds):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(content)

    import dense_reader.capture

    monkeypatch.setattr(dense_reader.capture, "capture_url", capture)
    document = _figure_document("https://example.org/fig.svg")
    assert preparation.fetch_figures(document, tmp_path) == int(kept)
    attributes = document.blocks[0].source.attributes
    assert (attributes.get("local_image_path") == "images/block-1.svg") is kept
    assert (tmp_path / "images" / "block-1.svg").exists() is kept
    assert ("figure_omitted" in attributes) is not kept


def test_bundles_serve_svg_as_an_image() -> None:
    assert CONTENT_TYPES[".svg"] == "image/svg+xml"
