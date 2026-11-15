from dense_reader.audit import audit_document
from dense_reader.models import Block, SourceRef, SpikeDocument
from dense_reader.segment import segment_blocks


def test_audit_confirms_lossless_segmentation_and_provenance() -> None:
    source = SourceRef(
        source_kind="html",
        source_url="https://example.test/article",
        locator="/doc/p[1]",
        attributes={"links": [{"text": "source", "url": "https://example.test/source"}]},
    )
    block = Block(
        id="block-00000",
        order=0,
        kind="paragraph",
        text="First sentence. Second sentence.",
        source=source,
    )
    document = SpikeDocument(
        slug="example",
        source_url=source.source_url,
        resolved_url=source.source_url,
        title="Example",
        blocks=[block],
        narration_units=segment_blocks([block]),
    )

    audit = audit_document(document)

    assert audit["issue_counts"] == {}
    assert audit["link_count"] == 1


def _footnote_document() -> SpikeDocument:
    source = SourceRef(
        source_kind="html",
        source_url="https://example.test/article",
        locator="/doc/list/item[1]",
        attributes={"links": [{"text": "↩︎", "url": "https://example.test/article#fnref:6"}]},
    )
    block = Block(id="block-00000", order=0, kind="list_item", text="6 Supporting detail.↩︎", source=source)
    return SpikeDocument(
        slug="example",
        source_url=source.source_url,
        resolved_url=source.source_url,
        title="Example",
        blocks=[block],
        narration_units=segment_blocks([block]),
    )


def test_audit_accepts_quiet_footnote_bodies() -> None:
    audit = audit_document(_footnote_document())

    assert audit["issue_counts"] == {}
    assert audit["on_demand_block_count"] == 1


def test_audit_flags_on_demand_block_that_is_still_narrated() -> None:
    document = _footnote_document()
    narrated = segment_blocks(
        [Block(id="block-00000", order=0, kind="paragraph", text="6 Supporting detail.", source=document.blocks[0].source)]
    )
    document.narration_units = narrated

    audit = audit_document(document)

    assert audit["issue_counts"] == {"on_demand_block_narrated": 1}
