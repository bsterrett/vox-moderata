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

- **Progression mode:** **stop after each sentence** (`manual`) or
  **continuous**. Neither is preferred: the player opens in the last mode used,
  starting in stop-after-each-sentence on first use.
- **Audio format A / B:** one audio file per sentence (A), or one track per
  section with silence between sentences (B). Both are being compared on the
  phone.
- **Pause between sentences / pause after tables:** the reader's timing settings,
  in real seconds, for the silence after an ordinary sentence and after a table
  announcement in continuous mode. A pause after a table is interruptible: Play or
  Pause during it stops there.
- **Stretched silence:** how the player sets a pause's length: the silence already
  in the audio is played more slowly to lengthen it, or skipped to shorten it.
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
- **Conversion leftover:** text a LaTeX-to-HTML converter left behind when it could
  not run a command, such as “listing[Listing][List of Listings]”. Shown collapsed,
  never narrated.
- **Quiet references:** citations and footnotes are not spoken but stay available
  from the source (decision 2026-11-14).
- **Narration aid:** labelled AI-generated material, such as a table description,
  offered alongside the source and never in place of it (decision 2026-11-14).

## Hosted release and access

- **Hosted bundle:** a versioned, validated set of structured document, narration,
  audio, figures, and provenance files published from a local run for private
  playback. Its manifest explicitly lists the allowed objects; it is not a
  recursive copy of the run directory.
- **Publication:** uploading and verifying an immutable hosted bundle, then
  making it discoverable by updating the private library catalog.
- **Source version:** the identity of the captured source content used by a
  bundle. A changed source is a different version even when its URL is unchanged.
- **Narration revision:** the version of preparation and segmentation represented
  by a bundle; it can change while the source version stays the same.
- **Progress revision:** a server-issued version used to reject stale position
  writes from another device. It is separate from the document's versions.
- **Owner:** the project owner: the primary reader, the administrator, the one
  who pays, and the only one who deploys. Only the owner approves speech above a
  limit.
- **Contributor:** anyone other than the owner who proposes changes to the
  public repository (since 2026-12-07), as pull requests that the owner reviews
  and merges. Contributing gives no access to the hosted reader or the AWS
  account.
- **Invited reader:** someone the owner gave a login to the hosted reader (since
  2026-11-18), identified by their Cognito user ID and, in exports, a short label
  such as `R1`. "Reader" alone means anyone using the reader, the owner included.
- **Library (a reader's):** the published documents a reader may open: those
  their own queue items became, plus, for the owner, documents published by hand.
- **Processing queue:** sources readers add from the reader's library page,
  waiting for a queue worker to prepare, voice, and publish them. Each
  **queue item** is *queued*, *processing*, *published*, *failed*, or *needs
  approval* (its Polly estimate is above a per-document cap or an invited
  reader's allowance). Each reader sees only their own items, except that the
  owner also sees other readers' items while they wait for approval.
- **Shared source:** a queue item that was published by pointing at the document
  already prepared for the same source. `reused_from` identifies the originating
  queue item, or `DOC#<id>` for a document published by hand. Sharing incurs no
  new speech cost.
- **Migration receipt:** a digest of one verified legacy document partition,
  recorded at cutover so later edits and deletions stay with the reader.
- **Queue worker:** a program that claims and processes queue items, fetching only
  public addresses: `dense-reader process-queue`, run on the owner's computer.
- **Cloud worker:** the queue worker as a scheduled Lambda function (deployed
  2026-12-28, for the owner's sources only). Each scheduled run is a **pass**. It
  leaves PDFs, and sources it cannot finish, for the computer.
- **Working files:** what preparing one queue item produces: the capture, the
  document policy, the prepared document, and its audio. On the computer they are in
  `runs/queue/<item id>/`; the cloud worker saves its own under `work/<item id>/` in
  the content bucket for 180 days.
- **Claim token:** a unique value on each queue claim. Progress writes require
  the current token, so a run whose claim was taken over cannot save results.
- **Spend ledger:** the record of every paid request (Polly speech, and GPT-6 Luna
  once it is used) and
  their running total, held against the owner's **spend allowance**, the overall
  limit on that total. Each request's cost is charged before it is made, so no
  run passes the allowance. Kept in the state table's `QUEUE` partition since
  2026-12-08 (`dense-reader ledger`); before that, in
  `runs/polly-spend-ledger.jsonl` on the owner's computer, which remains as a
  record.
- **Document policy (narration policy file):** the per-document rules for which
  sections are announced and skipped and how LaTeX is read aloud. Reviewed by hand
  for the Hidden Messages paper; written by Claude for sources processed on the
  owner's computer, and by GPT-6 Luna in the cloud queue worker.
- **Builder role:** the short-lived AWS identity assumed by local agents to
  publish artifacts, prepare speech, and request project infrastructure changes.
- **Deployment role:** the AWS identity CloudFormation assumes to provision and
  update only the project's allowed infrastructure.
- **Runtime role:** the AWS identity used by the hosted API for its limited data
  and logging operations; it cannot deploy infrastructure.
- **Worker role:** the AWS identity of the cloud worker. It reaches only the queue and
  spend ledger, published documents and working files, Polly, and GPT-6 Luna.
- **Bootstrap:** the initial administrator setup of roles, permission limits,
  and prerequisites needed before agents can provision the application.
- **Resource binding:** an administrator-supplied resource ID used to restrict
  a role's IAM grants to that exact resource. The roles-only setup defers grants
  for CloudFront, HTTP API, and Cognito until those bindings exist.

These hosted concepts are defined by the
[first-pass design](first-hosted-version.md); implementation details remain
proposed until recorded as accepted decisions.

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
