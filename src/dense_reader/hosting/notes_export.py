"""Export notes from the hosted reader as Markdown.

Feedback notes are about this app and are meant for agents working on it; research
notes are about the document. Each note belongs to the reader who wrote it, and the
export says which (decision “Let invited readers use the hosted reader, starting
with one friend”). By default the command exports feedback from every reader, but
research notes only from the owner; another reader's research notes are exported
only when that reader is named. The default output folder (`runs/notes/`) is
ignored by version control, so nothing personal is committed unless the owner
chooses to.
"""

from __future__ import annotations

from datetime import UTC, datetime

from .api import state_key
from .stack import STATE_TABLE

KIND_TITLES = {"feedback": "Feedback notes", "research": "Research notes", "all": "Notes"}


def fetch_notes(table, reader_sub: str, document_id: str) -> list[dict]:
    notes, start = [], None
    while True:
        page = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={":pk": state_key(reader_sub, document_id), ":prefix": "NOTE#"},
            **({"ExclusiveStartKey": start} if start else {}),
        )
        notes.extend(page.get("Items", []))
        start = page.get("LastEvaluatedKey")
        if not start:
            return sorted(notes, key=lambda note: note["id"])


def readers_to_export(labels: dict[str, str], kind: str, reader: str | None) -> dict[str, str]:
    """Whose notes an export covers: the named reader, else everyone for feedback and the owner otherwise.

    ``labels`` maps each reader's user ID to a label; the owner's label is "owner".
    """
    if reader:
        chosen = {sub: label for sub, label in labels.items() if label == reader}
        if not chosen:
            raise ValueError(f"No reader is labelled {reader!r}; known: {', '.join(sorted(labels.values()))}")
        return chosen
    if kind == "feedback":
        return dict(labels)
    return {sub: label for sub, label in labels.items() if label == "owner"}


def render_markdown(title: str, document_id: str, kind: str, notes: list[dict]) -> str:
    chosen = sorted((note for note in notes if kind == "all" or note["kind"] == kind), key=lambda note: note["id"])
    readers = sorted({note["reader"] for note in chosen if note.get("reader")})
    lines = [
        f"# {KIND_TITLES[kind]}: {title}",
        "",
        f"Exported {datetime.now(UTC).date().isoformat()} from the hosted reader (`{document_id}`); "
        f"{len(chosen)} note{'s' if len(chosen) != 1 else ''}, oldest first"
        + (f", from {', '.join(readers)}." if readers else "."),
    ]
    for note in chosen:
        anchor = note["anchor"]
        labels = [label for label in (note.get("reader"), note["kind"] if kind == "all" else None) if label]
        label = "".join(f" · {item}" for item in labels)
        lines += [
            "",
            f"## Sentence {int(anchor['unit_index']) + 1}{label} · {str(note['created_at'])[:16].replace('T', ' ')} UTC",
            "",
            *[f"> {line}" for line in str(anchor["sentence"]).splitlines() or [""]],
            "",
            str(note["text"]).strip(),
        ]
        if note.get("updated_at") and note["updated_at"] != note["created_at"]:
            lines += ["", f"_Edited {str(note['updated_at'])[:16].replace('T', ' ')} UTC._"]
    return "\n".join(lines) + "\n"


def state_table(session):
    return session.resource("dynamodb").Table(STATE_TABLE)
