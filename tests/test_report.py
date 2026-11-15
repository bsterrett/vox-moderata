from dense_reader.models import Block, SourceRef, SpikeDocument
from dense_reader.report import safe_href, write_document


def test_safe_href_allows_web_mail_and_relative_targets_only() -> None:
    assert safe_href("https://example.test/a") == "https://example.test/a"
    assert safe_href("mailto:author@example.test") == "mailto:author@example.test"
    assert safe_href("images/block-00001.png") == "images/block-00001.png"
    assert safe_href("javascript:alert(1)") is None
    assert safe_href("java\tscript:alert(1)") is None
    assert safe_href(" JavaScript:alert(1)") is None
    assert safe_href("data:text/html,hi") is None
    assert safe_href(None) is None


def test_review_page_does_not_link_unsafe_image_sources(tmp_path) -> None:
    block = Block(
        id="block-00000",
        order=0,
        kind="image",
        text="Screenshot",
        source=SourceRef(
            source_kind="html",
            source_url="https://example.test",
            locator="/doc/graphic[1]",
            attributes={"src": "javascript:alert(1)"},
        ),
    )
    document = SpikeDocument(
        slug="example",
        source_url="javascript:alert(2)",
        resolved_url="https://example.test",
        title="Example",
        blocks=[block],
        narration_units=[],
    )

    write_document(document, tmp_path)

    page = (tmp_path / "review.html").read_text(encoding="utf-8")
    assert 'href="javascript' not in page
    assert 'src="javascript' not in page
    assert "Requested source: javascript:alert(2)" in page
