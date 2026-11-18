from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from lxml import etree
from trafilatura import extract

from .models import Block, SourceRef


TAG_KINDS = {
    "head": "heading",
    "p": "paragraph",
    "quote": "quote",
    "item": "list_item",
    "graphic": "image",
    "table": "table",
    "code": "code",
}
# Elements whose own text can surround nested blocks, such as a list item that
# introduces a sub-list or a paragraph with an inline screenshot.
TEXT_CONTAINERS = {"head", "p", "quote", "item"}
# A list item's own text that is only its bullet or number.
LIST_MARKER = re.compile(
    r"[•◦▪▫‣∙·○●■□–—*-]|\(?(?:\d{1,3}|[A-Za-z]|[ivxlcdm]{1,6}|[IVXLCDM]{1,6})[.)]"
)
# A footnote's link back to its reference, such as LessWrong's "^" or "↩︎".
BACKLINK_MARKER = re.compile(r"\^|↩[\ufe0e\ufe0f]?")


# A figure embedded as <object data="….svg">, as arXiv's HTML papers often do.
SVG_OBJECT = re.compile(r"<object\b([^>]*)>(.*?)</object>", re.IGNORECASE | re.DOTALL)
OBJECT_ATTRIBUTE = re.compile(r"([a-zA-Z-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
# Trafilatura keeps only images whose address looks like a raster file, so a
# rewritten SVG figure carries this marker through extraction; it is removed again
# when the figure becomes a block.
SVG_MARKER = "#dense-reader-svg.png"


@dataclass(slots=True)
class ImageCandidate:
    order: int
    src: str
    alt: str
    title: str
    width: str | None
    height: str | None
    nearby_text: str


def svg_objects_as_images(html: str) -> str:
    """Rewrite SVG <object> figures as <img>, so extraction keeps them as figures.

    Only objects that declare an SVG type or point at an .svg file change; the rest
    of the page is left exactly as captured.
    """

    def replace(match: re.Match) -> str:
        attributes = {name.lower(): first or second for name, first, second in OBJECT_ATTRIBUTE.findall(match.group(1))}
        data = attributes.get("data", "")
        is_svg = attributes.get("type", "").lower() == "image/svg+xml" or data.lower().split("?")[0].endswith(".svg")
        if not data or not is_svg:
            return match.group(0)
        kept = {name: attributes[name] for name in ("width", "height", "class", "id") if attributes.get(name)}
        alt = attributes.get("aria-label") or attributes.get("title") or "Refer to caption"
        extra = "".join(f' {name}="{escape(value, quote=True)}"' for name, value in kept.items())
        source = escape(data.split("#")[0] + SVG_MARKER, quote=True)
        return f'<img src="{source}" alt="{escape(alt, quote=True)}"{extra}>'

    return SVG_OBJECT.sub(replace, html)


def inventory_images(html: str, source_url: str) -> list[ImageCandidate]:
    soup = BeautifulSoup(html, "lxml")
    candidates: list[ImageCandidate] = []
    for index, image in enumerate(soup.find_all("img")):
        raw_src = image.get("src") or image.get("data-src") or ""
        if not raw_src:
            continue
        parent = image.parent
        nearby = parent.get_text(" ", strip=True) if parent else ""
        candidates.append(
            ImageCandidate(
                order=index,
                src=urljoin(source_url, raw_src.removesuffix(SVG_MARKER)),
                alt=(image.get("alt") or "").strip(),
                title=(image.get("title") or "").strip(),
                width=image.get("width"),
                height=image.get("height"),
                nearby_text=nearby[:500],
            )
        )
    return candidates


def title_from_html(html: str) -> str | None:
    soup = BeautifulSoup(html, "lxml")
    for selector, attribute in (
        ('meta[property="og:title"]', "content"),
        ('meta[name="twitter:title"]', "content"),
    ):
        element = soup.select_one(selector)
        value = (element.get(attribute) or "").strip() if element else ""
        if value:
            return value
    if soup.title and soup.title.string:
        value = soup.title.string.strip()
        if value:
            return value
    return None


def extract_variants(html: str, source_url: str, output_dir: Path) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    html = svg_objects_as_images(html)
    common = {
        "url": source_url,
        "include_comments": False,
        "include_formatting": True,
        "include_links": True,
        "include_images": True,
        "include_tables": True,
        "with_metadata": True,
        "deduplicate": False,
    }
    variants: dict[str, str] = {}
    for name, options in {
        "balanced": {},
        "precision": {"favor_precision": True},
        "recall": {"favor_recall": True},
    }.items():
        xml = extract(html, output_format="xml", **common, **options)
        if not xml:
            raise RuntimeError(f"Trafilatura returned no {name} extraction for {source_url}")
        variants[name] = xml
        (output_dir / f"{name}.xml").write_text(xml, encoding="utf-8")

        markdown = extract(html, output_format="markdown", **common, **options)
        (output_dir / f"{name}.md").write_text(markdown or "", encoding="utf-8")

    images = inventory_images(html, source_url)
    (output_dir / "raw-image-inventory.json").write_text(
        json.dumps([asdict(item) for item in images], indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return variants


def _localname(node: Any) -> str | None:
    """Return an element's local tag name, or None for comments and processing instructions."""
    return etree.QName(node).localname if isinstance(node.tag, str) else None


def _normalized(parts: list[str]) -> str:
    return " ".join("".join(parts).split())


def _is_block_level(node: Any) -> bool:
    name = _localname(node)
    if name not in TAG_KINDS:
        return False
    # Trafilatura nests inline code inside paragraphs; only multi-line code is a block.
    return name != "code" or "\n" in "".join(node.itertext())


def _contains_block_level(node: Any) -> bool:
    return any(_is_block_level(descendant) for descendant in node.iterdescendants())


def _content_events(node: Any) -> Iterator[tuple[str, str, Any]]:
    """Yield a container's own text and its nested blocks in document order.

    Events are ("text", text, inline_node_or_None) and ("block", "", element).
    Wrappers such as <list> are descended into so their nested blocks keep their place.
    """
    if node.text:
        yield "text", node.text, None
    for child in node:
        if _localname(child) is None:
            pass
        elif _is_block_level(child):
            yield "block", "", child
        elif _contains_block_level(child):
            yield from _content_events(child)
        else:
            yield "text", "".join(child.itertext()), child
        if child.tail:
            yield "text", child.tail, None


def _links(nodes: list[Any], source_url: str) -> list[dict[str, str]]:
    links: list[dict[str, str]] = []
    seen_links: set[tuple[str, str]] = set()
    for node in nodes:
        for descendant in node.iter():
            if _localname(descendant) != "ref" or not descendant.get("target"):
                continue
            link = {
                "text": " ".join("".join(descendant.itertext()).split()),
                "url": urljoin(source_url, descendant.get("target")),
            }
            identity = (link["text"], link["url"])
            if identity not in seen_links:
                seen_links.add(identity)
                links.append(link)
    return links


def blocks_from_xml(xml: str, source_url: str) -> tuple[str | None, list[Block]]:
    """Convert Trafilatura XML into ordered blocks without dropping or duplicating text.

    A paragraph, list item, quote, or heading that contains nested blocks is split
    around them: its own text becomes blocks of the same kind (marked with
    ``container_segment``) placed before and after the nested blocks. A list item's
    bare bullet, number, or footnote backlink is kept as ``item_marker`` (with its
    links) on the next block instead of becoming a spoken unit. Tables are atomic,
    so text inside them is emitted once.

    Blocks inside a split quote record ``quote_container`` (the quote's locator), and
    paragraphs there become ``quote`` blocks, so a multi-paragraph quotation stays
    distinct from the author's prose. Blocks inside a split list item record
    ``item_container`` so a multi-paragraph footnote can be recognized as one note.
    """
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(xml.encode("utf-8"), parser=parser)
    tree = root.getroottree()
    title = root.get("title")
    blocks: list[Block] = []
    pending_markers: list[tuple[str, list[Any]]] = []
    open_containers: list[tuple[str, str]] = []

    def innermost(container_name: str) -> str | None:
        return next((path for name, path in reversed(open_containers) if name == container_name), None)

    def is_item_marker(text: str, nodes: list[Any]) -> bool:
        if LIST_MARKER.fullmatch(text):
            return True
        return bool(BACKLINK_MARKER.fullmatch(text)) and any(
            "fnref" in link["url"].casefold() for link in _links(nodes, source_url)
        )

    def append_block(
        element: Any,
        kind: str,
        text: str,
        link_nodes: list[Any],
        extra_attributes: dict[str, Any] | None = None,
    ) -> None:
        attributes: dict[str, Any] = {str(key): str(value) for key, value in element.attrib.items()}
        if pending_markers:
            attributes["item_marker"] = " ".join(marker for marker, _ in pending_markers)
            link_nodes = [node for _, nodes in pending_markers for node in nodes] + link_nodes
            pending_markers.clear()
        links = _links(link_nodes, source_url)
        if links:
            attributes["links"] = links
        if kind == "image" and attributes.get("src"):
            attributes["src"] = urljoin(source_url, attributes["src"].removesuffix(SVG_MARKER))
        attributes.update(extra_attributes or {})
        quote_path = innermost("quote")
        if quote_path:
            attributes["quote_container"] = quote_path
            if kind == "paragraph":
                kind = "quote"
        item_path = innermost("item")
        if item_path:
            attributes["item_container"] = item_path
        order = len(blocks)
        blocks.append(
            Block(
                id=f"block-{order:05d}",
                order=order,
                kind=kind,
                text=text,
                source=SourceRef(
                    source_kind="html",
                    source_url=source_url,
                    locator=tree.getpath(element),
                    attributes=attributes,
                ),
            )
        )

    def visit_container(element: Any, name: str) -> None:
        parts: list[str] = []
        link_nodes: list[Any] = []
        segment = 0

        def flush() -> None:
            nonlocal segment
            text = _normalized(parts)
            nodes = list(link_nodes)
            parts.clear()
            link_nodes.clear()
            if not text:
                return
            if name == "item" and is_item_marker(text, nodes):
                pending_markers.append((text, nodes))
                return
            append_block(element, TAG_KINDS[name], text, nodes, {"container_segment": segment})
            segment += 1

        open_containers.append((name, tree.getpath(element)))
        try:
            for event, text, node in _content_events(element):
                if event == "block":
                    flush()
                    visit(node)
                else:
                    parts.append(text)
                    if node is not None:
                        link_nodes.append(node)
            flush()
            if pending_markers:
                # A marker with no following block is still source text; keep it as a block.
                marker = " ".join(marker for marker, _ in pending_markers)
                nodes = [node for _, marker_nodes in pending_markers for node in marker_nodes]
                pending_markers.clear()
                append_block(element, TAG_KINDS[name], marker, nodes, {"container_segment": segment})
        finally:
            open_containers.pop()

    def visit(element: Any) -> None:
        name = _localname(element)
        if name is None:
            return
        if name not in TAG_KINDS:
            for child in element:
                visit(child)
            return
        if name in TEXT_CONTAINERS and _contains_block_level(element):
            visit_container(element, name)
            return
        if name == "graphic":
            text = (element.get("alt") or element.get("title") or "").strip()
        else:
            text = " ".join("".join(element.itertext()).split())
        if not text and name != "graphic":
            return
        append_block(element, TAG_KINDS[name], text, [element])

    visit(root)
    return title, blocks
