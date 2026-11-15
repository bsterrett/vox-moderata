# Glossary

Terms shared by the docs and the spike code. Field names in `code` are from the
disposable spike format (`dense-reader-spike-v1`) and may change; the concepts
should not change without a decision-log entry.

## Sources and runs

- **Source:** the document the reader asked for, identified by its requested URL.
  A source may have several representations, such as arXiv HTML and PDF.
- **Capture:** the saved bytes of a fetched or browser-rendered source plus a
  `*.capture.json` record of the URL, time, status, and hash. Later stages work
  from captures, not from the live page.
- **Run:** one source processed into `runs/<slug>/`: captures, extractor output,
  `document.spike.json`, audio, player, review page, and audit. Runs are generated
  and ignored by version control.
- **Acceptance corpus:** the documents in [`acceptance-corpus.md`](acceptance-corpus.md)
  whose behaviors the pipeline must make inspectable.

## Pipeline stages

- **Extraction (content extraction and structuring):** turning a capture into
  ordered blocks. It is not transcription, which would apply only to audio or
  video sources.
- **OCR:** reading text from images. Its output is **image-derived text**, which
  always stays distinguishable from body text.
- **Segmentation:** splitting blocks into narration units, usually sentences,
  while recording each unit's exact character span.
- **Narration preparation:** the provider-neutral stage between segmentation and
  speech. It has three layers:
  1. **Structure and normalization:** deterministic, evidence-backed repairs and
     annotations.
  2. **Narration policy:** choices about what the reader hears, defers, or
     inspects. Labelled AI-generated aids belong here.
  3. **Provider rendering:** mapping the plan onto one speech provider's features.
  It currently runs only on the 20-item listening sample.
- **Synthesis:** producing audio for each unit with a speech provider. Outputs are
  cached by a **synthesis hash** of provider, voice, settings, and spoken text.
- **Audit:** automated checks of a run for provenance gaps, lossy segmentation,
  and suspicious units. Its findings are review items, not proof of correctness.

## Data model

- **Block:** one ordered piece of extracted content with a `kind`: `heading`,
  `paragraph`, `quote`, `list_item`, `image`, `table`, `code`, or `unknown`.
- **Narration unit (unit):** the smallest step of playback and navigation. Its
  `kind` is `heading`, `sentence`, `image_transition`, `image_text`, or
  `placeholder`.
- **Source text vs. spoken text:** a unit's `text` is the exact source substring;
  its `spoken_text` is what the voice says. Every difference is recorded as a
  warning or transformation.
- **Source kind:** where a unit's text came from: `html`, `pdf`, `image_ocr`, or
  `generated`.
- **Generated:** text the pipeline wrote rather than extracted, such as a
  screenshot **transition** (“The article now shows a screenshot. It reads:”) or a
  **placeholder** (“Table available for inspection.”). Generated units use source
  kind `generated` and record a `reason`.
- **Locator:** where a block sits in its source, such as an XML path or a Docling
  item reference.
- **Transformation:** a recorded change from source text to spoken text, with its
  rule, original, replacement, reason, and source offsets.
- **Annotation:** a recorded semantic span that does not change speech by itself,
  such as a quotation, a bibliographic citation, or complex notation.

## Narration behavior

- **Progression mode:** **stop after each sentence** (`manual`, the provisional
  default) or **continuous**.
- **Disposition:** how a unit or block takes part in listening:
  - **speak:** narrated in sequence;
  - **inspect:** announced, then left for the reader to look at, such as a dense
    table;
  - **on demand:** kept out of linear narration but available from the passage,
    such as a footnote body.

  The spike stores this in two fields: blocks and unit sources use
  `narration_disposition` (`on_demand`, `inspect`), and prepared narration uses
  `disposition` (`speak`, `inspect`). Merging them into one field is an open
  item in the decision log.
- **Quiet references:** citations and footnotes are not spoken but stay available
  from the source (decision 2026-11-14).
- **Narration aid:** labelled AI-generated material, such as a table description,
  offered alongside the source and never in place of it (decision 2026-11-14).

## Extraction attributes worth knowing

- `item_marker`: a list item's bullet, number, or footnote backlink (such as `•`,
  `1.`, or `^`), kept on the next block instead of being spoken.
- `container_segment`: the position of a text segment when a paragraph, list
  item, quote, or heading was split around nested blocks.
- `quote_container`: the locator of the quotation a block belongs to, so a
  multi-paragraph quotation is marked once from start to end.
- `item_container`: the locator of the list item a block came from, so all
  paragraphs of one footnote are treated as that footnote.
- `reference_kind`, `reference_label`, `reference_continuation`: how an on-demand
  footnote is shown in the player.
