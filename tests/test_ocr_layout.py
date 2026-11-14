from dense_reader.ocr_layout import looks_like_table, prose_chunks


def line(text: str, left: int, top: int, right: int, bottom: int) -> dict:
    return {
        "text": text,
        "confidence": 0.99,
        "box": [[left, top], [right, top], [right, bottom], [left, bottom]],
    }


def test_repeated_columns_are_identified_as_a_table() -> None:
    lines = [
        line("Stage", 0, 0, 100, 30),
        line("Time", 300, 0, 380, 30),
        line("Memory", 600, 0, 720, 30),
        line("Build", 0, 60, 100, 90),
        line("5 h", 300, 60, 380, 90),
        line("153 GB", 600, 60, 720, 90),
        line("Replay", 0, 120, 100, 150),
        line("14 h", 300, 120, 380, 150),
        line("230 GB", 600, 120, 720, 150),
    ]

    assert looks_like_table(lines)


def test_wrapped_prose_is_not_identified_as_a_table() -> None:
    lines = [
        line("The first sentence wraps onto", 0, 0, 400, 30),
        line("another line.", 0, 40, 180, 70),
        line("The second sentence follows.", 0, 90, 420, 120),
    ]

    assert not looks_like_table(lines)


def test_date_heading_and_wrapped_body_are_separate_chunks() -> None:
    lines = [
        line("2026-04-02", 0, 0, 120, 30),
        line("Soundness without compromise", 0, 100, 400, 140),
        line("Lean has a small trusted kernel. Multiple", 0, 210, 600, 250),
        line("implementations exist.", 0, 265, 300, 305),
    ]

    assert [chunk.text for chunk in prose_chunks(lines)] == [
        "2026-04-02",
        "Soundness without compromise",
        "Lean has a small trusted kernel. Multiple implementations exist.",
    ]
