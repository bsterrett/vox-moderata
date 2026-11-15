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


def test_audio_paths_follow_the_actual_sample_and_manifest_locations(tmp_path) -> None:
    from dense_reader.cli import page_relative_dir

    runs = tmp_path / "runs"
    page_path = runs / "pages" / "comparison.html"
    sample = {
        "items": [
            {
                "sample_id": "sample-01",
                "category": "citation",
                "document_slug": "paper",
                "unit_id": "unit-1",
                "spoken_text": "A citation example.",
                "local_audio_path": "../paper/audio/unit-1.wav",
                "source": {},
            }
        ]
    }
    polly = {
        "voice": "Matthew",
        "region": "us-west-2",
        "total_estimated_cost_usd": 0.01,
        "items": [{"sample_id": "sample-01", "audio_path": "sample-01-abc.mp3"}],
    }

    write_listening_comparison(
        sample,
        polly,
        page_path,
        local_audio_prefix=page_relative_dir(runs / "listening-sample", page_path),
        polly_audio_prefix=page_relative_dir(runs / "listening-sample" / "polly-matthew", page_path),
    )

    page = page_path.read_text(encoding="utf-8")
    assert '"localAudio": "../paper/audio/unit-1.wav"' in page
    assert '"pollyAudio": "../listening-sample/polly-matthew/sample-01-abc.mp3"' in page
