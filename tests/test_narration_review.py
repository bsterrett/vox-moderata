import json

from dense_reader.models import NarrationUnit, SourceRef, SpikeDocument
from dense_reader.narration_review import build_narration_review


def test_narration_review_writes_provider_neutral_preview(tmp_path) -> None:
    run_dir = tmp_path / "runs" / "example"
    run_dir.mkdir(parents=True)
    source = SourceRef(
        source_kind="html",
        source_url="https://example.test",
        locator="fixture",
    )
    document = SpikeDocument(
        slug="example",
        source_url="https://example.test",
        resolved_url="https://example.test",
        title="Example",
        blocks=[],
        narration_units=[
            NarrationUnit(
                id="unit-00000",
                order=0,
                kind="sentence",
                text="It runs at 10–100x human speed.",
                spoken_text="It runs at 10–100x human speed.",
                block_id="block-00000",
                source=source,
            )
        ],
    )
    (run_dir / "document.spike.json").write_text(
        json.dumps(document.to_dict()), encoding="utf-8"
    )
    sample_path = tmp_path / "sample.json"
    sample_path.write_text(
        json.dumps(
            {
                "items": [
                    {
                        "sample_id": "sample-01",
                        "category": "numbers",
                        "document_slug": "example",
                        "unit_id": "unit-00000",
                        "source": {},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    result = build_narration_review(
        sample_path,
        tmp_path / "runs",
        tmp_path / "output",
    )

    assert result["items"][0]["spoken_text"] == "It runs at 10 to 100 times human speed."
    assert (tmp_path / "output" / "prepared-sample.json").is_file()
    changed = json.loads(
        (tmp_path / "output" / "changed-sample.json").read_text(encoding="utf-8")
    )
    assert changed["item_count"] == 1
    assert changed["billed_character_count_per_synthesis_pass"] == len(
        "It runs at 10 to 100 times human speed."
    )
    assert "No audio was generated" in (tmp_path / "output" / "review.html").read_text(
        encoding="utf-8"
    )
