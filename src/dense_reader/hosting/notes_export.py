"""Export the owner's notes from the hosted reader as Markdown.

Feedback notes are about this app and are meant for agents working on it; research
notes are about the document. The default output folder (`runs/notes/`) is ignored
by version control, so nothing personal is committed unless the owner chooses to.
"""

from __future__ import annotations

from datetime import UTC, datetime

from .stack import STATE_TABLE

KIND_TITLES = {"feedback": "Feedback notes", "research": "Research notes", "all": "Notes"}


def fetch_notes(table, document_id: str) -> list[dict]:
    notes, start = [], None
    while True:
        page = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={":pk": f"DOC#{document_id}", ":prefix": "NOTE#"},
            **({"ExclusiveStartKey": start} if start else {}),
        )
        notes.extend(page.get("Items", []))
        start = page.get("LastEvaluatedKey")
        if not start:
            return sorted(notes, key=lambda note: note["id"])


def render_markdown(title: str, document_id: str, kind: str, notes: list[dict]) -> str:
    chosen = [note for note in notes if kind == "all" or note["kind"] == kind]
    lines = [
        f"# {KIND_TITLES[kind]}: {title}",
        "",
        f"Exported {datetime.now(UTC).date().isoformat()} from the hosted reader (`{document_id}`); "
        f"{len(chosen)} note{'s' if len(chosen) != 1 else ''}, oldest first.",
    ]
    for note in chosen:
        anchor = note["anchor"]
        label = "" if kind != "all" else f" · {note['kind']}"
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
