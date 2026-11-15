from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


BlockKind = Literal[
    "heading",
    "paragraph",
    "quote",
    "list_item",
    "image",
    "table",
    "code",
    "unknown",
]

UnitKind = Literal[
    "heading",
    "sentence",
    "image_transition",
    "image_text",
    "placeholder",
]

# Block warning recorded when an extractor substitutes announcement text for a
# figure, table, or formula that has no source text of its own.
GENERATED_PLACEHOLDER_WARNING = "placeholder text generated for non-prose source item"


@dataclass(slots=True)
class SourceRef:
    source_kind: str
    source_url: str
    locator: str
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Block:
    id: str
    order: int
    kind: BlockKind
    text: str
    source: SourceRef
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class NarrationUnit:
    id: str
    order: int
    kind: UnitKind
    text: str
    spoken_text: str
    block_id: str
    source: SourceRef
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class SpikeDocument:
    slug: str
    source_url: str
    resolved_url: str
    title: str | None
    blocks: list[Block]
    narration_units: list[NarrationUnit]
    warnings: list[str] = field(default_factory=list)
    schema: str = "dense-reader-spike-v1"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SpikeDocument":
        blocks = [
            Block(
                **{
                    **block,
                    "source": SourceRef(**block["source"]),
                }
            )
            for block in payload.get("blocks", [])
        ]
        units = [
            NarrationUnit(
                **{
                    **unit,
                    "source": SourceRef(**unit["source"]),
                }
            )
            for unit in payload.get("narration_units", [])
        ]
        return cls(
            schema=payload.get("schema", "dense-reader-spike-v1"),
            slug=payload["slug"],
            source_url=payload["source_url"],
            resolved_url=payload["resolved_url"],
            title=payload.get("title"),
            blocks=blocks,
            narration_units=units,
            warnings=list(payload.get("warnings", [])),
        )
