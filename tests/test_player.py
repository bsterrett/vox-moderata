from dense_reader.models import Block, NarrationUnit, SourceRef, SpikeDocument
from dense_reader.player import write_player


def test_player_includes_on_demand_references_and_interruptible_table_pause(tmp_path) -> None:
    source = SourceRef(
        source_kind="test",
        source_url="https://example.test",
        locator="fixture",
    )
    reference_source = SourceRef(
        source_kind="test",
        source_url="https://example.test",
        locator="footnote",
        attributes={
            "narration_disposition": "on_demand",
            "reference_kind": "footnote",
            "reference_label": "6",
        },
    )
    document = SpikeDocument(
        slug="example",
        source_url="https://example.test",
        resolved_url="https://example.test",
        title="Example",
        blocks=[
            Block(id="block-0", order=0, kind="paragraph", text="Table cue", source=source),
            Block(id="block-1", order=1, kind="list_item", text="6 Supporting detail", source=reference_source),
        ],
        narration_units=[
            NarrationUnit(
                id="unit-0",
                order=0,
                kind="placeholder",
                text="A dense table is available for inspection.",
                spoken_text="A dense table is available for inspection.",
                block_id="block-0",
                source=SourceRef(
                    source_kind="generated",
                    source_url="https://example.test",
                    locator="fixture",
                    attributes={"pause_after_seconds": 2.0},
                ),
            )
        ],
    )
    manifest = {
        "units": [
            {
                "unit_id": "unit-0",
                "kind": "placeholder",
                "text": "A dense table is available for inspection.",
                "spoken_text": "A dense table is available for inspection.",
                "block_id": "block-0",
                "audio_path": "audio/unit-0.wav",
                "source": {
                    "source_kind": "generated",
                    "source_url": "https://example.test",
                    "locator": "fixture",
                    "attributes": {"pause_after_seconds": 2.0},
                },
            }
        ]
    }

    write_player(document, manifest, tmp_path)

    page = (tmp_path / "player.html").read_text(encoding="utf-8")
    assert '"narration_disposition": "on_demand"' in page
    assert '"pause_after_seconds": 2.0' in page
    # Navigation behavior itself is exercised in tests/test_player_navigation.py.
    assert "const PlayerNavigation" in page
    assert "__NAVIGATION_JS__" not in page
    assert "Footnote" in page
