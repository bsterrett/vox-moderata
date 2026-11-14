# Decision log

Record durable product and technical decisions here. Each entry should include
the date, decision, reasons, alternatives considered, and consequences.

## Established

### 2026-10-08 — Mobile-first, Android-primary product

The primary experience is for the user's Android phone, with computer access as
a possible companion experience. This establishes a product priority, not a
framework choice. The phone remains the primary usage context, but the
Android-primary deployment implication is superseded by the hosted-web decision
below.

### 2026-10-08 — Comprehension is the optimization target

The product will favor reader-controlled pacing, semantic navigation, and source
context over seamless, uninterrupted audio playback.

### 2026-11-13 — Start with a local pipeline before user-facing deployment

The first technical target is a local, inspectable pipeline that turns public
webpages and PDF papers into structured narration units and playable audio
artifacts. A lightweight local structure-aware player follows so extraction and
narration behavior can be evaluated before committing to a deployment stack.

This sequence tests the highest-risk content problems before adding mobile
lifecycle and media-control complexity. It does not determine the implementation
language or framework. The initial artifacts should remain usable with ordinary
local audio software and easy for a human to inspect.

### 2026-11-13 — Public webpages and PDF papers are the initial inputs

Public long-form webpages, digitally generated PDF papers, and arXiv URLs are in
scope. Authenticated publisher pages, scanned PDFs, local-file sharing, and other
media may be added later but are not initial acceptance requirements.

When an arXiv abstract URL offers HTML, PDF, and source representations, the
pipeline may choose the best structured representation internally, but it must
preserve the requested source and report which representation it used. PDF
extraction must still be tested rather than hidden by HTML availability.

### 2026-11-13 — Provide two switchable sentence progression modes

The reader must be able to switch within a document between continuous playback
and stopping after each sentence. Stop-after-sentence is the provisional default
for the structure-aware player because comprehension, not passive completion, is
the product's distinguishing goal. The local pipeline should retain individual
sentence audio units so both modes remain possible.

### 2026-11-13 — Use a provisional semantic control mapping

For the player and any browser or operating-system media controls:

- Play/pause starts or stops narration; at a stopped sentence boundary, play
  advances into the next sentence.
- Next advances to the next sentence.
- Previous restarts the current sentence. A second previous action within two
  seconds moves to the preceding sentence.
- A visible replay control restarts the current sentence directly.
- Volume buttons continue to control volume and are not repurposed.

This is deliberately temporary and should be tuned through use rather than
treated as settled interaction design.

### 2026-11-13 — Cloud processing is permitted but must be visible

Document content and generated speech may be sent to cloud services. Provider
retention, privacy, offline behavior, cost, latency, and ownership or reuse of
generated audio remain selection criteria. The product should identify which
stages use external services and avoid unnecessary retransmission or regeneration.

### 2026-11-13 — Use explicit source transitions for image-derived text

Meaningful text in screenshots belongs in the narration plan, but it must retain
an image-derived source marker. The initial behavior is to announce a transition
such as “The article now shows a screenshot. It reads…” before OCR-derived text
and a corresponding return to the article body afterward. Later testing may
shorten or omit a cue when the surrounding sentence clearly introduces the image
as a quotation, but the source boundary must remain represented in the data.

### 2026-11-13 — Defer annotation and comprehension features

Notes, highlights, bookmarks, questions, and comprehension checks are outside the
first implementation. They remain a documented follow-up area rather than being
rejected from the product.

### 2026-11-13 — Use a provisional free/local extraction spike

For the research spike only, use Python 3.12 managed by `uv`, Trafilatura for
webpage extraction, Docling for the first PDF pass, RapidOCR with ONNX Runtime for
the first screenshot OCR pass, and pySBD for sentence-boundary experiments. Use
the installed Windows SAPI voice to validate sentence-level audio artifacts before
testing a paid cloud voice. PaddleOCR remains an OCR comparator rather than an
installed dependency; RapidOCR was sufficient to test source ordering and the
four clean acceptance screenshots with a smaller local setup.

These choices authorize an experiment, not the production architecture. Each
stage must remain behind a small adapter, generated corpus data must stay outside
version control, and adoption decisions will be recorded separately after the
acceptance corpus has been inspected. Mozilla Readability, GROBID, and a second
OCR engine remain comparison candidates rather than initial dependencies.

### 2026-11-13 — Use a disposable spike document format

The experiment may serialize ordered blocks and narration units as JSON so its
outputs can be inspected and tested. This format is explicitly non-canonical: it
must include a schema label containing the word `spike`, preserve source-kind and
locator information, and may be replaced without a migration commitment after
the experiment.

### 2026-11-13 — Separate exact source spans from spoken transformations

Every narration unit in the spike retains its exact source substring and
character start/end offsets within the containing block. `spoken_text` may differ
for an explicit listening policy—currently raw URLs and footnote-navigation
backlinks are replaced or omitted—but each transformation must add a warning and
the original must remain inspectable.

This prevents sentence cleanup, OCR handling, or speech preparation from silently
becoming a source-text rewrite. The exact field names remain part of the
disposable spike format rather than a canonical model decision.

### 2026-11-13 — Authorize a bounded paid speech comparison

The user authorized up to USD 1.00 for the current listening experiment. The
prepared 20-unit sample may be sent to cloud speech services, initially Amazon
Polly Neural `Joanna` with Speech Marks and optionally Google Chirp 3 HD
`Aoede`. This authorizes a bounded experiment, not adoption of either vendor.

Every adapter must calculate a worst-case list-price estimate before making a
request, refuse work above the supplied cap, record actual requested characters,
and cache results by provider, engine, voice, settings, and spoken input. Provider
credentials stay outside the repository.

The initial Joanna experiment completed for an estimated USD 0.078464 using a
dedicated least-privilege role. This is evidence for the pending listening
evaluation and does not select AWS or Joanna for the product.

### 2026-11-13 — Deploy a hosted mobile web experience before native Android

The first user-facing deployment target is an HTTPS web application that works
on the user's Android phone and computer. The local browser spike was more useful
than expected, and a shared web application provides the shortest path to testing
the reading experience on the real phone while retaining desktop access.

Native Android is no longer the next planned target. It becomes a fallback if
device testing shows that browser constraints materially damage background
playback, screen-sleep recovery, media-session controls, offline use, document
import, performance, or another core behavior. Before choosing a web framework or
AWS hosting architecture, the next deployed spike should test these constraints
directly and keep infrastructure replaceable.

Persisted reading position across phone and computer is a desired capability of
the hosted experience. This establishes the product behavior, not an identity,
database, synchronization, or conflict-resolution design.

### 2026-11-14 — Prioritize Polly Joanna for prototype speech and retain Zira locally

Amazon Polly Neural Joanna was preferred over Microsoft Zira in all 14 reviewed
samples. The repeated reasons were clearer perceived audio and more natural
inflection, although Zira occasionally conveyed clause or quotation cadence more
effectively. Joanna is therefore the lead voice for prototype listening work.

Zira remains useful as a free Windows development fallback for pipeline and
control testing. It is not assumed to be available to a hosted mobile web
deployment. This decision prioritizes prototype effort; it does not adopt AWS or
Joanna as the production provider, and paid synthesis remains budget-capped and
cached.

### 2026-11-14 — Prepare narration independently from speech providers

Narration preparation is separated into three replaceable layers: deterministic
structure and normalization, reader-selectable narration policy, and provider-
specific rendering. Exact source text and provenance remain unchanged. Each
spoken replacement or omission records its source span, rule, reason, and
generated status; semantic annotations such as quotation and citation boundaries
remain available even when the plain spoken text is unchanged.

Initial deterministic work may repair only evidence-backed cases, such as a
confirmed multiplier range or a numeric marker whose source link proves it is a
footnote. Ambiguous notation remains unchanged and visible. OCR layout must use
preserved line geometry rather than flattening all detected lines before sentence
segmentation. Dense tables may be routed to inspection without attempting an
unapproved generated summary.

Quiet citation/footnote handling is selected below. The semantic-quotation
setting remains provisional because no audible quotation style has been chosen.
Stable resume identity must eventually survive resegmentation; sequential spike
unit numbers are not accepted as the final cross-device position key.

### 2026-11-14 — Keep references quiet and use an interruptible table pause

Bibliographic citations and footnotes should normally stay silent while remaining
available on demand from the visibly anchored source. Confirmed note markers are
removed from prepared speech, footnote bodies are excluded from the linear
narration sequence, and the player exposes their exact text as expandable
reference material. Substantive attribution in prose and figure or section
references are separate cases and are not silently removed by this rule.

Dense tables should receive a short announcement, followed by a provisional
two-second pause in continuous mode, and then playback should continue. During
the pause, the ordinary play/pause control cancels automatic continuation so the
reader can inspect the visible table. The duration is intentionally tunable and
does not belong to a speech provider.

## Open

- Product name
- Implementation language and framework for the local pipeline
- Extraction, OCR, and speech providers
- Whether and when Polly Joanna warrants comparison with a second cloud voice
- Exact intermediate document and narration-plan schema
- Whether local files join URL import before the hosted-web milestone
- Timing and discoverability details for the provisional control mapping
- Storage and synchronization model
- Whether quotations normally use subtle semantic/prosody cues or explicit
  “quote/end quote” cues
- Detailed narration policies for equations, code, and figure references
- When deferred annotation and comprehension features should be reconsidered
