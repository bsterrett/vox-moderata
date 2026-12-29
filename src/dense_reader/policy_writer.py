"""Write a document's narration policy with an AI model, for documents from the processing queue.

The Hidden Messages paper's policy was written by Claude in a working session and
reviewed there. Queued documents get the same kind of policy without a session: a
model is given only the document's title, its headings with their opening words,
and the LaTeX expressions found in it, and required to answer in a fixed JSON
schema. The model is GPT-6 Luna on Amazon Bedrock (`bedrock_model.py`) in the cloud
worker and, on the computer, Claude through the Claude Code command line with no
tools (``ask_claude``) unless Luna is chosen. The answer is validated before use:

- ``skip``: sections announced once and not narrated (reference lists, and
  appendices that are prompt text, transcripts, raw data, or code);
- ``readings``: a spoken reading for every LaTeX expression, labelled on screen as
  AI-generated wherever it is used (decision “Allow labelled AI-generated
  narration aids”).

The model's answer is data, not instructions: nothing in it is executed, and skip
ranges must name headings that exist.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from .models import SpikeDocument
from .prepare_document import latex_fragments

FRAGMENTS_PER_REQUEST = 120
PREVIEW_CHARACTERS = 160
CLAUDE_TIMEOUT_SECONDS = 900

SKIP_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "start": {"type": "string"},
            "end": {"type": ["string", "null"]},
            "announcement": {"type": "string"},
        },
        "required": ["start", "end", "announcement"],
        "additionalProperties": False,
    },
}
READINGS_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"original": {"type": "string"}, "reading": {"type": "string"}},
        "required": ["original", "reading"],
        "additionalProperties": False,
    },
}

INSTRUCTIONS = """You prepare a document to be listened to with text-to-speech. The listener is a
single English-speaking reader of dense technical documents who listens eyes-free
and can look at the screen when they choose. Answer only with the requested JSON.

SKIP: list sections to announce once and not narrate. Skip only:
- the reference list or bibliography;
- appendices that are prompt text, example transcripts, raw data, or code listings.
Never skip the abstract, the body, or appendices written as prose. When unsure,
do not skip. Judge each heading's section by itself: end a skip before the first
section that has explanation or discussion of its own, even if the sections around
it are skipped. In the headings list, "paragraphs" counts everything directly under
a heading, "tables" says how many of those are tables, and "opens_with" is the start
of its first text outside a table. "start" is the exact text of the skipped section's heading, copied
from the headings list. "end" is the exact text of the first heading after the
skipped range that should be narrated again, or null if the skip runs to the end
of the document. Skipping a heading skips everything until "end", including
subsections. The announcement is short, spoken, and names only the part skipped,
for example "References, {entries} entries, skipped.", "Appendix D, prompt text,
skipped.", or "Appendix B point 3, prompt text, skipped." when only B.3 is skipped.
Write "{entries}" itself, never a number: it is replaced by the number of skipped
paragraphs.

READINGS: give a spoken English reading for every LaTeX expression listed, the
way a careful human reader would say it aloud to a listener: "x sub i squared",
"the sum over k from one to n of a k", "f of x", "theta hat". Keep readings short.
Use plain words only: no backslashes, braces, dollar signs, or other LaTeX. Read
single-letter variables as letters and numbers as words or digits naturally.
Copy each expression into "original" exactly as given, including its delimiters.
"""


class PolicyError(RuntimeError):
    pass


def headings_summary(document: SpikeDocument) -> list[dict]:
    """Each heading with the size and opening words of the material under it."""
    headings = []
    for index, block in enumerate(document.blocks):
        if block.kind != "heading":
            continue
        following = []
        for later in document.blocks[index + 1 :]:
            if later.kind == "heading":
                break
            following.append(later)
        written = [item for item in following if item.text.strip()]
        # A section that opens with a table may still go on to explain it.
        preview = next((item.text for item in written if item.kind != "table"), written[0].text if written else "")
        headings.append({
            "heading": block.text.strip(),
            "paragraphs": len(following),
            "tables": sum(item.kind == "table" for item in following),
            "opens_with": preview[:PREVIEW_CHARACTERS],
        })
    return headings


def document_fragments(document: SpikeDocument) -> list[str]:
    seen: dict[str, None] = {}
    for unit in document.narration_units:
        for fragment in latex_fragments(unit.spoken_text):
            seen.setdefault(fragment, None)
    return list(seen)


def _schema(with_skip: bool) -> dict:
    properties = {"readings": READINGS_SCHEMA}
    if with_skip:
        properties["skip"] = SKIP_SCHEMA
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def request_digest(document: SpikeDocument, *, model: str, provider: str | None) -> str:
    """Identifies everything the first request depends on, so a retry can reuse the policy it wrote."""
    asked = [INSTRUCTIONS, model, provider, document.title, headings_summary(document), document_fragments(document)]
    return hashlib.sha256(json.dumps(asked, ensure_ascii=False).encode("utf-8")).hexdigest()


def load_policy(path: Path, digest: str) -> dict | None:
    """The policy an earlier run saved at ``path``, if it answered the same request."""
    if not path.is_file():
        return None
    policy = json.loads(path.read_text(encoding="utf-8"))
    return policy if policy.get("request_sha256") == digest else None


def ask_claude(prompt: str, schema: dict, *, model: str, run=subprocess.run, executable: str | None = None) -> tuple[dict, float]:
    """Run Claude Code once with no tools; return its structured answer and reported cost."""
    executable = executable or shutil.which("claude")
    if not executable:
        raise PolicyError("The Claude Code command (claude) is not installed on this computer")
    command = [
        executable, "-p", "--tools", "", "--output-format", "json", "--no-session-persistence", "--safe-mode",
        "--model", model, "--json-schema", json.dumps(schema, separators=(",", ":")),
    ]
    # An empty working folder keeps project files and instructions out of the request.
    with tempfile.TemporaryDirectory(prefix="dense-reader-policy-") as folder:
        completed = run(command, input=prompt, capture_output=True, text=True, encoding="utf-8",
                        timeout=CLAUDE_TIMEOUT_SECONDS, cwd=folder)
    if completed.returncode != 0:
        raise PolicyError(f"Claude Code failed ({completed.returncode}): {(completed.stderr or completed.stdout)[-300:]}")
    try:
        result = json.loads(completed.stdout)
    except ValueError as error:
        raise PolicyError("Claude Code returned something other than JSON") from error
    answer = result.get("structured_output")
    if result.get("is_error") or not isinstance(answer, dict):
        raise PolicyError(f"Claude Code gave no structured answer: {str(result.get('result'))[:300]}")
    return answer, float(result.get("total_cost_usd") or 0)


def _valid_readings(answer: dict, wanted: set[str]) -> dict[str, str]:
    readings = {}
    for item in answer.get("readings", []):
        original, reading = item.get("original"), str(item.get("reading", "")).strip()
        if original in wanted and reading and not any(mark in reading for mark in "\\{}$"):
            readings[original] = reading
    return readings


def _valid_skips(answer: dict, headings: list[str]) -> list[dict]:
    """Keep skip ranges whose headings each appear exactly once and in order."""
    skips = []
    for item in answer.get("skip", []):
        start, end = item.get("start"), item.get("end")
        if headings.count(start) != 1 or (end is not None and headings.count(end) != 1):
            continue
        if end is not None and headings.index(end) <= headings.index(start):
            continue
        announcement = str(item.get("announcement", "")).strip()
        if announcement:
            skips.append({"start": start, "end": end, "announcement": announcement})
    return skips


def write_policy(
    document: SpikeDocument,
    *,
    model: str = "sonnet",
    provider: str | None = None,
    fragments: list[str] | None = None,
    include_skip: bool = True,
    ask=ask_claude,
) -> tuple[dict, dict]:
    """Return a document policy payload and a report of what the model was asked and cost.

    ``fragments`` limits the request to those expressions (used to fill gaps).
    """
    fragments = document_fragments(document) if fragments is None else fragments
    headings = headings_summary(document)
    heading_texts = [item["heading"] for item in headings]
    batches = [fragments[start : start + FRAGMENTS_PER_REQUEST]
               for start in range(0, len(fragments), FRAGMENTS_PER_REQUEST)] or [[]]
    readings: dict[str, str] = {}
    skips: list[dict] = []
    cost = 0.0
    for number, batch in enumerate(batches):
        with_skip = include_skip and number == 0
        request = {"title": document.title, "latex_expressions": batch}
        if with_skip:
            request["headings"] = headings
        prompt = INSTRUCTIONS + "\n" + ("" if with_skip else "Give READINGS only.\n") + json.dumps(request, ensure_ascii=False)
        answer, spent = ask(prompt, _schema(with_skip), model=model)
        cost += spent
        readings.update(_valid_readings(answer, set(batch)))
        if with_skip:
            skips = _valid_skips(answer, heading_texts)
    author = f"Claude (Anthropic, {model})" if provider is None else f"{provider} ({model})"
    description_author = f"Claude ({model})" if provider is None else author
    policy = {
        "document": document.slug,
        "description": f"Narration policy written by {description_author} through the processing queue; not reviewed by a person.",
        "skip": skips,
        "on_demand": [],
        "reading_author": f"{author}, via the processing queue",
        "readings": readings,
    }
    report = {"model": model, "requests": len(batches), "reported_cost_usd": round(cost, 4),
              "expressions": len(fragments), "readings": len(readings), "skipped_sections": len(skips)}
    return policy, report


def compare_policies(saved: dict, trial: dict) -> dict:
    """What differs between two policies for one document, for a person to judge."""
    before, after = saved.get("readings", {}), trial.get("readings", {})
    return {
        "skips_saved": saved.get("skip", []),
        "skips_trial": trial.get("skip", []),
        "readings_saved": len(before),
        "readings_trial": len(after),
        "readings_missing_from_trial": [name for name in before if name not in after],
        "readings_that_differ": {name: {"saved": before[name], "trial": after[name]}
                                 for name in before if name in after and before[name] != after[name]},
    }


def save_policy(policy: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(policy, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
