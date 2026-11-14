from dense_reader.listening_comparison import write_listening_comparison


def test_comparison_page_contains_both_audio_sources(tmp_path) -> None:
    sample = {
        "items": [
            {
                "sample_id": "sample-01",
                "category": "citation",
                "document_slug": "paper",
                "unit_id": "unit-1",
                "spoken_text": "A citation example.",
                "local_audio_path": "../paper/local.wav",
                "source": {"source_url": "https://example.test"},
            }
        ]
    }
    polly = {
        "voice": "Joanna",
        "region": "us-west-2",
        "total_estimated_cost_usd": 0.01,
        "items": [{"sample_id": "sample-01", "audio_path": "sample-01.mp3"}],
    }
    output = tmp_path / "comparison.html"

    write_listening_comparison(sample, polly, output)

    page = output.read_text(encoding="utf-8")
    assert "../paper/local.wav" in page
    assert "polly-joanna/sample-01.mp3" in page
    assert "Citation, math, OCR" in page
    assert "Download reviews" in page
