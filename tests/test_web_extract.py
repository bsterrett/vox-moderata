from dense_reader.web_extract import blocks_from_xml


URL = "https://example.test/article"


def kinds_and_texts(xml: str) -> list[tuple[str, str]]:
    _, blocks = blocks_from_xml(xml, URL)
    return [(block.kind, block.text) for block in blocks]


def test_inline_code_stays_inside_its_paragraph() -> None:
    assert kinds_and_texts("<doc><p>Call <code>foo()</code> before bar.</p></doc>") == [
        ("paragraph", "Call foo() before bar."),
    ]


def test_inline_code_in_heading_is_not_emitted_twice() -> None:
    assert kinds_and_texts("<doc><head>Using <code>simp</code></head></doc>") == [
        ("heading", "Using simp"),
    ]


def test_multiline_code_inside_paragraph_keeps_surrounding_text_in_order() -> None:
    xml = "<doc><p>Before the listing.<code>x = 1\ny = 2</code>After the listing.</p></doc>"

    assert kinds_and_texts(xml) == [
        ("paragraph", "Before the listing."),
        ("code", "x = 1 y = 2"),
        ("paragraph", "After the listing."),
    ]


def test_inline_image_splits_paragraph_without_losing_text() -> None:
    xml = '<doc><p>Intro text <graphic src="shot.png" alt="Screenshot"/> trailing text.</p></doc>'
    _, blocks = blocks_from_xml(xml, URL)

    assert [(block.kind, block.text) for block in blocks] == [
        ("paragraph", "Intro text"),
        ("image", "Screenshot"),
        ("paragraph", "trailing text."),
    ]
    assert blocks[1].source.attributes["src"] == "https://example.test/shot.png"
    assert [block.source.attributes.get("container_segment") for block in blocks] == [0, None, 1]


def test_list_item_text_before_a_nested_list_is_kept() -> None:
    xml = (
        "<doc><list><item>Parent <ref target='/a'>text</ref>"
        "<list><item>Child</item></list></item></list></doc>"
    )
    _, blocks = blocks_from_xml(xml, URL)

    assert [(block.kind, block.text) for block in blocks] == [
        ("list_item", "Parent text"),
        ("list_item", "Child"),
    ]
    assert blocks[0].source.attributes["links"] == [{"text": "text", "url": "https://example.test/a"}]


def test_bullet_marker_is_kept_on_next_block_instead_of_spoken() -> None:
    xml = "<doc><list><item>•<p>First point.</p></item><item>2.<p>Second point.</p></item></list></doc>"
    _, blocks = blocks_from_xml(xml, URL)

    assert [(block.kind, block.text) for block in blocks] == [
        ("paragraph", "First point."),
        ("paragraph", "Second point."),
    ]
    assert [block.source.attributes["item_marker"] for block in blocks] == ["•", "2."]


def test_footnote_backlink_marker_keeps_its_link() -> None:
    xml = (
        "<doc><list><item><hi rend='#sup'><ref target='https://example.test#fnrefabc'>^</ref></hi>"
        "<p>Footnote body.</p></item></list></doc>"
    )
    _, blocks = blocks_from_xml(xml, URL)

    assert [(block.kind, block.text) for block in blocks] == [("paragraph", "Footnote body.")]
    assert blocks[0].source.attributes["item_marker"] == "^"
    assert blocks[0].source.attributes["links"] == [{"text": "^", "url": "https://example.test#fnrefabc"}]


def test_unlinked_caret_is_ordinary_text() -> None:
    xml = "<doc><list><item>^<p>Body.</p></item></list></doc>"

    assert kinds_and_texts(xml) == [("list_item", "^"), ("paragraph", "Body.")]


def test_marker_without_following_block_is_not_dropped() -> None:
    xml = "<doc><list><item><p>Body.</p>3.</item></list></doc>"

    assert kinds_and_texts(xml) == [("paragraph", "Body."), ("list_item", "3.")]


def test_table_text_is_emitted_once() -> None:
    xml = "<doc><table><row><cell><p>Cell text</p></cell></row></table></doc>"

    assert kinds_and_texts(xml) == [("table", "Cell text")]


def test_block_quote_paragraphs_keep_their_order() -> None:
    xml = "<doc><quote><p>First quoted.</p><p>Second quoted.</p></quote><p>After.</p></doc>"

    assert kinds_and_texts(xml) == [
        ("paragraph", "First quoted."),
        ("paragraph", "Second quoted."),
        ("paragraph", "After."),
    ]
