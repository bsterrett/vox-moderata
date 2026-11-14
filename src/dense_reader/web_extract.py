from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from lxml import etree
from trafilatura import extract

from .models import Block, SourceRef


@dataclass(slots=True)
class ImageCandidate:
    order: int
    src: str
    alt: str
    title: str
    width: str | None
    height: str | None
    nearby_text: str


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
                src=urljoin(source_url, raw_src),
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


def blocks_from_xml(xml: str, source_url: str) -> tuple[str | None, list[Block]]:
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(xml.encode("utf-8"), parser=parser)
    title = root.get("title")
    blocks: list[Block] = []
    tag_kinds = {
        "head": "heading",
        "p": "paragraph",
        "quote": "quote",
        "item": "list_item",
        "graphic": "image",
        "table": "table",
        "code": "code",
    }

    for element in root.iter():
        local_name = etree.QName(element).localname
        if local_name not in tag_kinds:
            continue
        if local_name in {"p", "quote", "item"} and any(
            etree.QName(child).localname in tag_kinds for child in element.iterdescendants()
        ):
            continue

        if local_name == "graphic":
            text = (element.get("alt") or element.get("title") or "").strip()
        else:
            text = " ".join("".join(element.itertext()).split())

        attributes = {str(key): str(value) for key, value in element.attrib.items()}
        links: list[dict[str, str]] = []
        seen_links: set[tuple[str, str]] = set()
        for descendant in element.iterdescendants():
            if etree.QName(descendant).localname != "ref" or not descendant.get("target"):
                continue
            link = {
                "text": " ".join("".join(descendant.itertext()).split()),
                "url": urljoin(source_url, descendant.get("target")),
            }
            identity = (link["text"], link["url"])
            if identity not in seen_links:
                seen_links.add(identity)
                links.append(link)
        if links:
            attributes["links"] = links
        if local_name == "graphic" and attributes.get("src"):
            attributes["src"] = urljoin(source_url, attributes["src"])
        if not text and local_name != "graphic":
            continue

        order = len(blocks)
        blocks.append(
            Block(
                id=f"block-{order:05d}",
                order=order,
                kind=tag_kinds[local_name],
                text=text,
                source=SourceRef(
                    source_kind="html",
                    source_url=source_url,
                    locator=root.getroottree().getpath(element),
                    attributes=attributes,
                ),
            )
        )
    return title, blocks
