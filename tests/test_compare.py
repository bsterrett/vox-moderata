from dense_reader.compare import compare_documents
from dense_reader.models import Block, SourceRef, SpikeDocument


def _document(slug: str, headings: list[str]) -> SpikeDocument:
    source = SourceRef(source_kind="test", source_url="https://example.test", locator="test")
    blocks = [
        Block(id=f"block-{index}", order=index, kind="heading", text=text, source=source)
        for index, text in enumerate(headings)
    ]
    return SpikeDocument(
        slug=slug,
        source_url=source.source_url,
        resolved_url=source.source_url,
        title=headings[0],
        blocks=blocks,
        narration_units=[],
    )


def test_comparison_exposes_missing_and_spurious_headings() -> None:
    reference = _document("html", ["1 Introduction", "Appendix G Examples"])
    candidate = _document("pdf", ["1 INTRODUCTION", "System:"])

    result = compare_documents(reference, candidate)

    assert len(result["heading_matches"]) == 1
    assert result["reference_only_headings"][0]["text"] == "Appendix G Examples"
    assert result["candidate_only_headings"][0]["text"] == "System:"
