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
