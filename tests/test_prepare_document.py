import pytest

from dense_reader.models import Block, NarrationUnit, SourceRef, SpikeDocument
from dense_reader.prepare_document import DocumentPolicy, SkipRange, latex_fragments, prepare_document


def _document() -> SpikeDocument:
    source = SourceRef(source_kind="html", source_url="https://example.test", locator="/p")
    specs = [
        ("heading", "Results"),
        ("paragraph", r"We measure \(P_{1}\) before paraphrasing (Smith et al., 2022)."),
        ("table", "Dataset Entropy Length AlpacaEval 783 1274"),
        ("paragraph", "*footnotetext: Correspondence"),
        ("heading", "References"),
        ("list_item", "Smith, J. 2022. A paper."),
        ("list_item", "Jones, K. 2021. Another paper."),
        ("heading", "Appendix A"),
        ("paragraph", "Appendix prose."),
    ]
    def fresh() -> SourceRef:
        return SourceRef(source_kind=source.source_kind, source_url=source.source_url, locator=source.locator)

    blocks = [Block(id=f"block-{i}", order=i, kind=kind, text=text, source=fresh()) for i, (kind, text) in enumerate(specs)]
    units = []
    for block in blocks:
        kind = {"heading": "heading", "table": "placeholder"}.get(block.kind, "sentence")
        units.append(NarrationUnit(id=f"unit-{len(units):05d}", order=len(units), kind=kind, text=block.text,
                                   spoken_text=block.text, block_id=block.id, source=fresh()))
    return SpikeDocument(slug="paper", source_url="https://example.test", resolved_url="https://example.test",
                         title="Paper", blocks=blocks, narration_units=units)


POLICY = DocumentPolicy(
    skip=[SkipRange("References", "Appendix A", "References, {entries} entries, skipped.")],
    on_demand=["*footnotetext"],
    readings={r"\(P_{1}\)": "P one"},
    reading_author="test",
)


def test_policy_skips_sections_reads_notation_and_announces_tables() -> None:
    document = _document()
    prepared, report = prepare_document(document, document_policy=POLICY)
    spoken = {unit.block_id: unit.spoken_text for unit in prepared.narration_units}

    assert spoken["block-1"] == "We measure P one before paraphrasing."
    assert spoken["block-2"] == "A dense table is available for inspection."
    assert spoken["block-4"] == "References, 2 entries, skipped."
    assert {"block-3", "block-5", "block-6"}.isdisjoint(spoken)
    assert spoken["block-8"] == "Appendix prose."

    reading_unit = next(unit for unit in prepared.narration_units if unit.block_id == "block-1")
    assert reading_unit.text == document.narration_units[1].text  # exact source text is untouched
    assert reading_unit.source.attributes["ai_readings"] == [{"original": r"\(P_{1}\)", "reading": "P one"}]
    rules = [change["rule"] for change in reading_unit.source.attributes["transformations"]]
    assert rules == ["citation_defer", "ai_reading_of_notation"]

    table_unit = next(unit for unit in prepared.narration_units if unit.block_id == "block-2")
    assert table_unit.source.attributes["narration_disposition"] == "inspect"
    assert prepared.blocks[3].source.attributes["narration_disposition"] == "on_demand"
    assert prepared.blocks[5].source.attributes["narration_disposition"] == "skipped"
    assert [unit.order for unit in prepared.narration_units] == list(range(len(prepared.narration_units)))
    assert report["units_after"] == 6 and report["ai_readings_unused"] == []
    # The original document is not modified.
    assert len(document.narration_units) == 9
    assert "narration_disposition" not in document.blocks[5].source.attributes


def test_unread_notation_stops_preparation() -> None:
    policy = DocumentPolicy(skip=POLICY.skip, on_demand=POLICY.on_demand, readings={})
    with pytest.raises(ValueError, match=r"P_\{1\}"):
        prepare_document(_document(), document_policy=policy)


def test_policy_headings_must_match_exactly_once() -> None:
    policy = DocumentPolicy(skip=[SkipRange("Bibliography", None, "skipped")])
    with pytest.raises(ValueError, match="Bibliography"):
        prepare_document(_document(), document_policy=policy)


def test_latex_fragments() -> None:
    assert latex_fragments(r"a \(x\) b \[y+1\] c") == [r"\(x\)", r"\[y+1\]"]


def test_conversion_leftovers_stay_on_screen_but_are_not_read() -> None:
    document = _document()
    source = lambda: SourceRef(source_kind="html", source_url="https://example.test", locator="/p")  # noqa: E731
    leftover = Block(id="block-x", order=99, kind="paragraph", text="listing[Listing][List of Listings]", source=source())
    ordinary = Block(id="block-y", order=100, kind="paragraph", text="See [1] for details.", source=source())
    document.blocks[1:1] = [leftover, ordinary]
    for block in (leftover, ordinary):
        document.narration_units.insert(1, NarrationUnit(id=f"unit-{block.id}", order=0, kind="sentence", text=block.text,
                                                         spoken_text=block.text, block_id=block.id, source=source()))
    prepared, report = prepare_document(document, document_policy=POLICY)
    spoken = [unit.spoken_text for unit in prepared.narration_units]
    assert "listing[Listing][List of Listings]" not in spoken and "See [1] for details." in spoken
    kept = next(block for block in prepared.blocks if block.id == "block-x")
    assert kept.text == "listing[Listing][List of Listings]"  # still shown
    assert kept.source.attributes["reference_kind"] == "conversion_leftover"
    assert report["conversion_leftovers"] == 1
