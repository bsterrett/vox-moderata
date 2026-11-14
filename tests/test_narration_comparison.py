from dense_reader.narration_comparison import write_narration_comparison


def test_narration_comparison_contains_original_and_revised_audio(tmp_path) -> None:
    sample = {
        "items": [
            {
                "sample_id": "sample-04",
                "category": "numbers",
                "source_text": "10–100x human speed",
                "input_spoken_text": "10–100x human speed",
                "spoken_text": "10 to 100 times human speed",
                "pause_after_seconds": 0,
                "preparation": {"transformations": [{"rule": "expand_multiplier_range"}]},
            }
        ]
    }
    original = {"items": [{"sample_id": "sample-04", "audio_path": "old.mp3"}]}
    revised = {
        "voice": "Joanna",
        "total_estimated_cost_usd": 0.01,
        "items": [{"sample_id": "sample-04", "audio_path": "new.mp3"}],
    }

    output = tmp_path / "comparison.html"
    write_narration_comparison(sample, original, revised, output)

    page = output.read_text(encoding="utf-8")
    assert "../listening-sample/polly-joanna/old.mp3" in page
    assert "polly-joanna/new.mp3" in page
    assert "10 to 100 times human speed" in page
    assert "Download reviews" in page
