from dense_reader.models import Block, SourceRef
from dense_reader.segment import segment_blocks
from dense_reader.html_ingest import extraction_is_weak, extraction_score
from dense_reader.web_extract import blocks_from_xml, title_from_html


def make_block(text: str, kind: str = "paragraph") -> Block:
    return Block(
        id="block-00000",
        order=0,
        kind=kind,
        text=text,
        source=SourceRef(source_kind="test", source_url="https://example.test", locator="fixture"),
    )


def spoken(block: Block) -> list[str]:
    return [unit.spoken_text for unit in segment_blocks([block])]


def test_scientific_abbreviations_and_decimal_do_not_split_early() -> None:
    assert spoken(make_block("Roger et al. report 3.2 bits per KB. This is the result.")) == [
        "Roger et al. report 3.2 bits per KB.",
        "This is the result.",
    ]


def test_initial_and_page_abbreviation_do_not_split_early() -> None:
    assert spoken(make_block("J. Smith discusses the proof on p. 55. The argument follows.")) == [
        "J. Smith discusses the proof on p. 55.",
        "The argument follows.",
    ]


def test_heading_remains_one_unit() -> None:
    units = segment_blocks([make_block("2.1 Definitions", kind="heading")])
    assert len(units) == 1
    assert units[0].kind == "heading"
    assert units[0].spoken_text == "2.1 Definitions"


def test_source_block_identity_survives_segmentation() -> None:
    units = segment_blocks([make_block("First sentence. Second sentence.")])
    assert [unit.block_id for unit in units] == ["block-00000", "block-00000"]
    assert all(unit.source.locator == "fixture" for unit in units)
    assert [
        (unit.source.attributes["character_start"], unit.source.attributes["character_end"])
        for unit in units
    ] == [(0, 16), (16, 32)]
    assert "".join(unit.text for unit in units) == "First sentence. Second sentence."


def test_extraction_quality_rejects_numeric_title_and_tiny_result() -> None:
    tiny = [make_block("414")]
    assert extraction_is_weak("414", tiny)
    assert extraction_score("414", tiny) < extraction_score("Article title", [make_block("x" * 3000)])


def test_open_graph_title_is_preferred() -> None:
    markup = '<html><head><title>Fallback</title><meta property="og:title" content="Article"></head></html>'
    assert title_from_html(markup) == "Article"


def test_image_ocr_adds_explicit_source_transitions() -> None:
    block = make_block("screenshot.png", kind="image")
    block.source.attributes["src"] = "https://example.test/screenshot.png"
    units = segment_blocks(
        [block],
        image_ocr={block.id: [{"text": "Quoted text. Second sentence.", "confidence": 0.95}]},
    )
    assert [unit.kind for unit in units] == [
        "image_transition",
        "image_text",
        "image_text",
        "image_transition",
    ]
    assert units[0].source.source_kind == "generated"
    assert units[1].source.source_kind == "image_ocr"


def test_quote_block_retains_scope_across_sentence_units() -> None:
    units = segment_blocks([make_block("First quoted sentence. Second quoted sentence.", kind="quote")])

    assert len(units) == 2
    assert units[0].source.attributes["quotation_start"] is True
    assert units[0].source.attributes["quotation_end"] is False
    assert units[1].source.attributes["quotation_start"] is False
    assert units[1].source.attributes["quotation_end"] is True


def test_footnote_body_is_quiet_and_marked_for_on_demand_display() -> None:
    block = make_block("6 Supporting detail.↩︎", kind="list_item")
    block.source.attributes["links"] = [
        {"text": "↩︎", "url": "https://example.test/article#fnref:6"}
    ]

    units = segment_blocks([block])

    assert units == []
    assert block.source.attributes["narration_disposition"] == "on_demand"
    assert block.source.attributes["reference_kind"] == "footnote"
    assert block.source.attributes["reference_label"] == "6"


def test_quotation_boundaries_span_every_block_of_one_quote() -> None:
    xml = (
        "<doc><quote><p>First paragraph. Still quoted.</p>"
        "<list><item>A quoted item.</item></list></quote><p>The author resumes.</p></doc>"
    )
    _, blocks = blocks_from_xml(xml, "https://example.test/article")

    units = segment_blocks(blocks)

    assert [
        (unit.source.attributes.get("quotation_start"), unit.source.attributes.get("quotation_end"))
        for unit in units
    ] == [(True, False), (False, False), (False, True), (None, None)]


def test_lesswrong_style_footnotes_are_quiet_and_numbered_from_body_links() -> None:
    xml = (
        "<doc><p>A claim.<hi rend='#sup'><ref target='https://example.test#fnabc'>[1]</ref></hi></p>"
        "<list><item><hi rend='#sup'><ref target='https://example.test#fnrefabc'>^</ref></hi>"
        "<p>First note paragraph.</p><p>Second note paragraph.</p></item></list></doc>"
    )
    _, blocks = blocks_from_xml(xml, "https://example.test/article")

    units = segment_blocks(blocks)

    assert [unit.text for unit in units] == ["A claim.[1]"]
    notes = [block.source.attributes for block in blocks[1:]]
    assert [note["narration_disposition"] for note in notes] == ["on_demand", "on_demand"]
    assert [note["reference_label"] for note in notes] == ["1", "1"]
    assert [note.get("reference_continuation", False) for note in notes] == [False, True]


def test_caret_link_without_footnote_target_is_narrated() -> None:
    block = make_block("A list item.", kind="list_item")
    block.source.attributes["links"] = [{"text": "^", "url": "https://example.test/top"}]

    assert [unit.text for unit in segment_blocks([block])] == ["A list item."]


def test_web_block_preserves_links_for_inspection() -> None:
    xml = (
        '<doc title="Example"><p>Read <ref target="/paper">the paper</ref> '
        'and <ref target="#note">its note</ref>.</p></doc>'
    )
    _, blocks = blocks_from_xml(xml, "https://example.test/article")

    assert blocks[0].text == "Read the paper and its note."
    assert blocks[0].source.attributes["links"] == [
        {"text": "the paper", "url": "https://example.test/paper"},
        {"text": "its note", "url": "https://example.test/article#note"},
    ]


def test_sentence_suffixes_remain_attached_without_losing_source_text() -> None:
    text = 'First sentence. Quoted sentence."'
    units = segment_blocks([make_block(text)])

    assert [unit.spoken_text for unit in units] == ["First sentence.", 'Quoted sentence."']
    assert "".join(unit.text for unit in units) == text


def test_footnote_backlink_is_retained_but_not_spoken() -> None:
    units = segment_blocks([make_block("A footnote sentence.↩︎")])

    assert units[0].text == "A footnote sentence.↩︎"
    assert units[0].spoken_text == "A footnote sentence."
    assert "omitted from speech" in units[0].warnings[0]


def test_numeric_note_marker_stays_with_its_sentence() -> None:
    units = segment_blocks([make_block("Footnote sentence.[1]")])

    assert len(units) == 1
    assert units[0].spoken_text == "Footnote sentence.[1]"


def test_raw_url_is_retained_in_source_but_replaced_in_speech() -> None:
    text = "Code is at https://example.test/project."
    units = segment_blocks([make_block(text)])

    assert units[0].text == text
    assert units[0].spoken_text == "Code is at link available."
    assert "raw URL retained" in units[0].warnings[0]


def test_every_backlink_arrow_form_is_omitted_from_speech() -> None:
    for text in ["A note.↩", "A note.↩︎", "A note.↩️", "A note. ↩︎ ↩︎2"]:
        units = segment_blocks([make_block(text)])

        assert "".join(unit.text for unit in units) == text
        assert units[-1].spoken_text.endswith("A note.")
        assert "↩" not in " ".join(unit.spoken_text for unit in units)


def test_arrow_inside_a_sentence_is_kept() -> None:
    units = segment_blocks([make_block("Press ↩ to confirm the proof.")])

    assert units[0].spoken_text == "Press ↩ to confirm the proof."


def test_generated_placeholder_is_marked_as_generated_not_source_text() -> None:
    block = make_block("Table available for inspection.", kind="table")
    block.source.attributes["generated_placeholder"] = True

    units = segment_blocks([block])

    assert units[0].kind == "placeholder"
    assert units[0].source.source_kind == "generated"
    assert units[0].source.attributes["announced_source_kind"] == "test"


def test_extracted_table_text_keeps_its_source_kind() -> None:
    units = segment_blocks([make_block("Stage Time 5 h", kind="table")])

    assert units[0].source.source_kind == "test"
