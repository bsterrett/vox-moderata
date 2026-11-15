# Narration preparation spike — 2026-11-14

## Purpose

Improve comprehension before spending on another voice comparison. The stage is
provider-neutral and keeps exact source text separate from prepared speech.

## Layer boundaries

1. **Structure and deterministic preparation** retains quotation scope, confirmed
   citation and footnote references, OCR line geometry, and narrow unambiguous
   numeric transformations.
2. **Narration policy** decides what the reader hears, defers, or must inspect.
3. **Provider rendering** maps the semantic plan to a voice's supported prosody,
   pronunciation, markup, request format, and timing metadata.

The first layer may identify a bibliographic citation; whether it is read inline,
briefly announced, or kept quiet is a policy choice. A Polly adapter must not
reinterpret the document to compensate for missing structure.

## Implemented discovery behavior

- Expand a numeric multiplier range only in a narrow confirmed context, currently
  `10–100x human speed` → `10 to 100 times human speed`.
- Defer a trailing numeric marker only when source-link metadata confirms a
  footnote or note target. Unlinked decimals and suffixes remain unchanged.
- Annotate paired inline quotations without yet forcing audible quote words.
- Preserve quote-block scope across multiple sentence units.
- Identify parenthetical author/year bibliography citations and support inline,
  briefly announced, and deferred variants. Quiet, on-demand citation and
  footnote handling is now the selected default.
- Route the human-classified OCR table to a short inspection cue without
  generating a potentially inaccurate summary.
- Retain complex mathematical notation and flag it for an explicit later policy.
- Group OCR text using bounding-box rows. Repeated separated columns identify a
  likely table; prose grouping uses line spacing, punctuation, and standalone ISO
  dates rather than flattening every line with spaces.

Every transformation records the original, replacement, reason, rule, and source
offset when available. Generated artifacts remain disposable spike formats.

Scope as of this spike: these rules run only over the 20-item listening sample
through `prepare-narration-sample`. The per-document SAPI players still speak the
segmenter's output, so citation removal, note-marker deferral, and dense-table
announcements are not yet applied there. Footnote bodies are the exception: the
segmenter itself marks them for on-demand display. Connecting this stage to the
main pipeline is an open implementation step.

## Verification

The automated suite covers source preservation, multiplier counterexamples,
confirmed versus unlinked note markers, three citation modes, quotation
annotation, table inspection, OCR table detection, wrapped prose, date/heading
separation, and multi-sentence quote scope. The preserved real LessWrong images
were also evaluated without rerunning OCR: the date, heading, and prose now form
separate chunks, and the three-column resource table is detected as tabular.

`runs/narration-preparation/review.html` shows the current 20-case before/after
plan without audio. After the reader policies were selected, only the four
changed cases were sent to Polly Joanna for an original-versus-prepared listening
page at `runs/narration-preparation/comparison.html`. That targeted audio plus
Speech Marks pass cost an estimated USD 0.018176; unchanged cases were not
regenerated.

## Reader policy choices

- Citations and footnotes stay quiet but are available on demand. Footnote bodies
  are omitted from linear narration and rendered as expandable exact source text.
- Quotation rendering remains undecided. Semantic boundaries are retained so
  subtle prosody and explicit cues can both be tested later.
- Dense tables are announced, followed by a provisional two-second pause, then
  continuous playback resumes. Pressing pause during that interval cancels the
  automatic advance.
