from dense_reader.models import NarrationUnit, SourceRef
from dense_reader.narration import NarrationPolicy, prepare_unit


def make_unit(
    text: str,
    *,
    spoken_text: str | None = None,
    source_kind: str = "html",
    attributes: dict | None = None,
) -> NarrationUnit:
    return NarrationUnit(
        id="unit-00000",
        order=0,
        kind="sentence",
        text=text,
        spoken_text=spoken_text if spoken_text is not None else text,
        block_id="block-00000",
        source=SourceRef(
            source_kind=source_kind,
            source_url="https://example.test",
            locator="fixture",
            attributes=attributes or {},
        ),
    )


def test_multiplier_range_is_expanded_without_changing_source() -> None:
    unit = make_unit("The system operates at 10–100x human speed.")

    prepared = prepare_unit(unit)

    assert prepared.source_text == unit.text
    assert prepared.spoken_text == "The system operates at 10 to 100 times human speed."
    assert prepared.transformations[0].rule == "expand_multiplier_range"


def test_multiplier_rule_does_not_change_dimensions_versions_or_variables() -> None:
    texts = ["The image is 1920x1080.", "Use version 1-2x-beta.", "Let 1–2x be the interval."]

    assert [prepare_unit(make_unit(text)).spoken_text for text in texts] == texts


def test_confirmed_linked_footnote_marker_is_deferred() -> None:
    text = "It could be considerably further out.6"
    unit = make_unit(
        text,
        attributes={"links": [{"text": "6", "url": "https://example.test#fn:6"}]},
    )

    prepared = prepare_unit(unit)

    assert prepared.spoken_text == "It could be considerably further out."
    assert prepared.transformations[0].rule == "defer_linked_footnote_marker"


def test_unlinked_decimal_like_suffix_is_not_removed() -> None:
    text = "The measured value was .6"
    assert prepare_unit(make_unit(text)).spoken_text == text


def test_bibliographic_citation_modes_preserve_source() -> None:
    text = "The method works well (Wei et al., 2022; Smith, 2023)."
    unit = make_unit(text)

    deferred = prepare_unit(unit)
    announced = prepare_unit(unit, policy=NarrationPolicy(citation_mode="announce"))
    inline = prepare_unit(unit, policy=NarrationPolicy(citation_mode="inline"))

    assert deferred.source_text == text
    assert deferred.spoken_text == "The method works well."
    assert announced.spoken_text == "The method works well, citation available."
    assert inline.spoken_text == text
    assert any(item.kind == "bibliographic_citation" for item in deferred.annotations)


def test_nonbibliographic_parenthetical_is_retained() -> None:
    text = "The model (when enabled) runs quickly."
    assert prepare_unit(make_unit(text)).spoken_text == text


def test_quote_scope_is_annotated_and_explicit_mode_is_available() -> None:
    text = "This is a “country of geniuses in a datacenter.”"
    unit = make_unit(text)

    semantic = prepare_unit(unit)
    explicit = prepare_unit(unit, policy=NarrationPolicy(quote_mode="explicit"))

    assert semantic.spoken_text == text
    assert semantic.annotations[0].kind == "quotation"
    assert explicit.spoken_text == "This is a quote, country of geniuses in a datacenter., end quote"


def test_dense_table_is_routed_to_inspection() -> None:
    unit = make_unit("Stage Reported wall time Peak memory 5 h 153 GB")

    prepared = prepare_unit(unit, context_kind="ocr_table")

    assert prepared.disposition == "inspect"
    assert prepared.pause_recommended
    assert prepared.pause_after_seconds == 2.0
    assert prepared.spoken_text == "A dense table is available for inspection."


def test_merged_ocr_header_is_flagged_without_guessing_boundaries() -> None:
    unit = make_unit(
        "2026-04-02 Soundness without compromise Lean has a small trusted kernel.",
        source_kind="image_ocr",
    )

    prepared = prepare_unit(unit)

    assert prepared.spoken_text == unit.text
    assert any("date" in warning for warning in prepared.warnings)


def _segmented_table_units() -> list[NarrationUnit]:
    from dense_reader.models import Block
    from dense_reader.segment import segment_blocks

    def row(texts: list[str], top: int) -> list[dict]:
        return [
            {"text": text, "confidence": 0.99, "box": [[left, top], [left + 80, top], [left + 80, top + 30], [left, top + 30]]}
            for text, left in zip(texts, (0, 300, 600))
        ]

    ocr_lines = row(["Stage", "Time", "Memory"], 0) + row(["Build", "5 h", "153 GB"], 60) + row(["Replay", "14 h", "230 GB"], 120)
    source = SourceRef(source_kind="html", source_url="https://example.test", locator="fixture")
    image = Block(id="block-00000", order=0, kind="image", text="table.png", source=source)
    pdf_source = SourceRef(
        source_kind="pdf",
        source_url="https://example.test",
        locator="#/tables/0",
        attributes={"generated_placeholder": True},
    )
    pdf_table = Block(id="block-00001", order=1, kind="table", text="Table available for inspection.", source=pdf_source)
    units = segment_blocks([image, pdf_table], image_ocr={"block-00000": ocr_lines})
    return [unit for unit in units if unit.kind == "placeholder"]


def test_segmenter_and_preparation_share_one_table_policy() -> None:
    from dense_reader.narration import TABLE_PAUSE_SECONDS

    ocr_table, pdf_table = _segmented_table_units()

    for unit in (ocr_table, pdf_table):
        assert unit.source.attributes["narration_disposition"] == "inspect"
        assert unit.source.attributes["pause_after_seconds"] == TABLE_PAUSE_SECONDS
        prepared = prepare_unit(unit)
        assert prepared.disposition == "inspect"
        assert prepared.pause_after_seconds == TABLE_PAUSE_SECONDS
        assert prepared.spoken_text == unit.spoken_text
        assert prepared.transformations == []
    assert ocr_table.spoken_text == "A dense table is available for inspection."
    assert pdf_table.spoken_text == "Table available for inspection."
