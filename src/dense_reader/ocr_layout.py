from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median


ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SENTENCE_END = re.compile(r"[.!?][\"”’)]*$")


@dataclass(slots=True)
class OCRCell:
    index: int
    text: str
    left: float
    right: float
    top: float
    bottom: float

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)


@dataclass(slots=True)
class OCRRow:
    cells: list[OCRCell]

    @property
    def top(self) -> float:
        return min(cell.top for cell in self.cells)

    @property
    def bottom(self) -> float:
        return max(cell.bottom for cell in self.cells)

    @property
    def center_y(self) -> float:
        return median(cell.center_y for cell in self.cells)

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)

    @property
    def text(self) -> str:
        return " ".join(cell.text for cell in sorted(self.cells, key=lambda cell: cell.left))

    @property
    def line_indices(self) -> list[int]:
        return [cell.index for cell in sorted(self.cells, key=lambda cell: cell.left)]


@dataclass(slots=True)
class OCRChunk:
    text: str
    line_indices: list[int]
    line_texts: list[str]


def rows_from_lines(lines: list[dict]) -> list[OCRRow]:
    cells: list[OCRCell] = []
    for index, line in enumerate(lines):
        text = str(line.get("text") or "").strip()
        box = line.get("box")
        if not text or not box:
            continue
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        cells.append(
            OCRCell(
                index=index,
                text=text,
                left=min(xs),
                right=max(xs),
                top=min(ys),
                bottom=max(ys),
            )
        )

    rows: list[OCRRow] = []
    for cell in sorted(cells, key=lambda item: (item.center_y, item.left)):
        matching = next(
            (
                row
                for row in reversed(rows[-3:])
                if abs(row.center_y - cell.center_y) <= 0.5 * max(row.height, cell.height)
            ),
            None,
        )
        if matching is None:
            rows.append(OCRRow(cells=[cell]))
        else:
            matching.cells.append(cell)
    return sorted(rows, key=lambda row: (row.center_y, min(cell.left for cell in row.cells)))


def looks_like_table(lines: list[dict]) -> bool:
    rows = rows_from_lines(lines)
    if len(rows) < 3:
        return False
    typical_height = median(row.height for row in rows)
    columnar_rows = 0
    for row in rows:
        cells = [cell for cell in sorted(row.cells, key=lambda cell: cell.left) if len(cell.text) > 1]
        if len(cells) < 2:
            continue
        if any(right.left - left.right > typical_height * 1.5 for left, right in zip(cells, cells[1:])):
            columnar_rows += 1
    return columnar_rows >= 3


def prose_chunks(lines: list[dict]) -> list[OCRChunk]:
    rows = rows_from_lines(lines)
    if not rows:
        texts = [str(line.get("text") or "").strip() for line in lines]
        populated = [(index, text) for index, text in enumerate(texts) if text]
        if not populated:
            return []
        return [
            OCRChunk(
                text=" ".join(text for _, text in populated),
                line_indices=[index for index, _ in populated],
                line_texts=[text for _, text in populated],
            )
        ]
    typical_height = median(row.height for row in rows)
    large_gap = typical_height * 0.9
    chunks: list[OCRChunk] = []
    buffer: list[OCRRow] = []

    def flush() -> None:
        if not buffer:
            return
        ordered_cells = [
            cell
            for row in buffer
            for cell in sorted(row.cells, key=lambda item: item.left)
            if cell.text.strip()
        ]
        chunks.append(
            OCRChunk(
                text=" ".join(cell.text for cell in ordered_cells),
                line_indices=[cell.index for cell in ordered_cells],
                line_texts=[cell.text for cell in ordered_cells],
            )
        )
        buffer.clear()

    for index, row in enumerate(rows):
        text = row.text.strip()
        if not text:
            continue
        previous_gap = row.top - rows[index - 1].bottom if index else 0
        next_gap = rows[index + 1].top - row.bottom if index + 1 < len(rows) else 0
        if buffer and previous_gap > large_gap:
            flush()
        if ISO_DATE.fullmatch(text):
            flush()
            buffer.append(row)
            flush()
            continue
        buffer.append(row)
        if SENTENCE_END.search(text) or (len(text) <= 120 and next_gap > large_gap):
            flush()
    flush()
    return chunks
