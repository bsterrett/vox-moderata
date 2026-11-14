# Pipeline options research — 2026-11-13

## Question

What is the smallest local experiment that can turn the initial acceptance
corpus into inspectable, sentence-addressable audio without prematurely making a
production architecture or provider choice?

## Recommendation in brief

Implementation update: the local spike used RapidOCR with ONNX Runtime for the
first screenshot pass because it was already compatible with the Docling-based
environment and recovered all four clean screenshots. PaddleOCR remains the
planned independent OCR comparator if review finds a material error; this does
not adopt RapidOCR for production.

Build an evidence-gathering spike in Python, provisioned with `uv`, with one
replaceable adapter per stage:

1. Preserve the fetched source before transforming it.
2. Use Trafilatura as the first webpage extractor and Mozilla Readability as a
   comparison oracle when extraction differs.
3. Use Docling as the first PDF parser and compare the arXiv paper against both
   GROBID output and arXiv's experimental HTML representation.
4. Use a local OCR adapter first (RapidOCR in the implemented pass), retain
   PaddleOCR as an independent local comparator, and retain Google Cloud Vision
   as a cloud comparison if local OCR is not reliable enough.
5. Segment prose blocks with pySBD, without allowing sentence segmentation to
   flatten headings, lists, quotations, captions, equations, or tables.
6. Generate one audio artifact per narration unit behind a provider-neutral
   speech adapter. Amazon Polly Neural is the leading first provider to test;
   Google Chirp 3 HD or Azure Speech should be included in a small listening
   comparison before a provider is adopted.

These are experiment candidates, not established project decisions.

## Why a routed pipeline

The three acceptance sources have materially different structures:

- A long-form webpage needs boilerplate removal without losing headings,
  quotations, footnotes, links, or inline images.
- The LessWrong post needs image discovery, OCR, and an intentional transition
  between body prose and screenshot-derived text.
- A scientific PDF needs layout recovery, multi-column reading order, formulas,
  figures, tables, citations, and page-level provenance.

One parser may expose a common interface later, but forcing every source through
one extraction implementation would make source-specific failures difficult to
see and correct.

## Candidate matrix

| Stage | First spike candidate | Comparator or fallback | Reason to test first | Principal uncertainty |
| --- | --- | --- | --- | --- |
| Web article extraction | Trafilatura | Mozilla Readability | Trafilatura can retain metadata, headings, formatting, tables, links, and image attributes in structured output. | Whether footnotes and screenshot positions survive its content heuristics on the two target sites. |
| Scientific PDF parsing | Docling | GROBID | Docling exposes reading order, formulas, tables, figures, captions, page bounding boxes, confidence information, and JSON/Markdown exports. | Actual ordering and formula quality on the Roger–Greenblatt PDF; model download and CPU cost. |
| Academic structure reference | GROBID | arXiv experimental HTML | GROBID has mature TEI output for scholarly full text, citations, references, and PDF coordinates. | It is heavier to run, and a TEI-centric representation may not preserve pictures as conveniently as Docling. |
| Screenshot OCR | PaddleOCR | Google Cloud Vision | PaddleOCR can run locally and exposes text, confidence, and bounding geometry. | Clean screenshots should be easy, but reading order, code, and UI fragments still need measurement. |
| Sentence segmentation | pySBD on individual prose blocks | spaCy custom sentencizer or Stanza | pySBD has explicit abbreviation and numerical-reference handling and does not require a statistical model. | Scientific citations, footnotes, equations, and OCR errors require corpus-specific tests. |
| Speech synthesis | Amazon Polly Neural | Google Chirp 3 HD and Azure Speech | Polly Neural supports SSML plus sentence and word speech marks, ordinary audio formats, and caching/replay. | Perceived voice quality and technical-term pronunciation must be judged by listening; speech marks require a separate billed request. |

## Web extraction findings

Trafilatura is a strong first fit because it can preserve links and image
attributes and emit HTML, Markdown, XML, or XML-TEI instead of only flattened
text. Its precision and recall modes also give the spike a controlled way to
investigate missing content versus excess boilerplate. The official documentation
warns that enabling additional elements affects extraction heuristics, so the
experiment should save and compare configurations rather than assume one setting
works universally.

Sources:

- [Trafilatura extraction and CLI options](https://trafilatura.readthedocs.io/en/stable/usage-cli.html)
- [Trafilatura extraction overview](https://trafilatura.readthedocs.io/en/stable/extraction-overview.html)

Mozilla Readability is useful as a second opinion and possible JavaScript fallback.
It returns article HTML, makes relative image and hyperlink URLs absolute when
given the source URL, and deliberately does not sanitize output. If it is used,
scripts should remain disabled during parsing and output must be sanitized before
display.

Source: [Mozilla Readability](https://github.com/mozilla/readability)

The spike should preserve three artifacts separately:

- The fetched response and final resolved URL.
- The extractor's structured output.
- A narration plan derived from that output.

This separation lets a later run change narration policy without refetching or
silently changing the source snapshot.

## Scientific PDF findings

Docling is the leading PDF candidate because its document representation retains
the properties this product needs: predicted reading order, figures and captions,
tables, formulas represented as LaTeX, and page/bounding-box provenance. It is
MIT-licensed, requires Python 3.10 or newer, downloads models once, and can run
offline afterward.

Sources:

- [Docling capabilities and local quickstart](https://docling.ai/)
- [Docling document representation](https://docling-project.github.io/docling/concepts/docling_document/)

GROBID should be used as a comparison for academic structure rather than the first
universal parser. It is designed specifically for technical and scientific PDFs,
returns TEI, and can attach coordinates to paragraphs, sentences, figures,
formulas, references, and bibliographic structures. Its service-oriented setup is
heavier, but it provides a valuable independent answer when Docling's reading
order or citation structure looks suspicious.

Sources:

- [GROBID documentation](https://github.com/grobidOrg/grobid/blob/master/doc/index.md)
- [GROBID PDF coordinates](https://github.com/grobidOrg/grobid/blob/master/doc/Coordinates-in-PDF.md)

For the arXiv test, experimental HTML is a reference representation, not a reason
to skip PDF extraction. The comparison should report disagreements in heading
hierarchy, paragraph order, captions, citations, equations, and appendices.

## OCR and screenshot placement findings

OCR accuracy and narration placement are separate questions. The LessWrong spike
should retain, for every article-body image:

- The original image URL and body position.
- Image dimensions and available `alt` or title text.
- OCR lines with bounding polygons and confidence values.
- The selected reading order.
- The decision to narrate, expose visually only, or ignore as decorative.
- Separate generated transition units before and after narrated image text.

PaddleOCR is the first local candidate. Its document-layout models distinguish
text, titles, figures, captions, formulas, footnotes, tables, headers, footers,
and sidebars, which is useful if a screenshot contains more than a single quote.

Source: [PaddleOCR layout detection](https://www.paddleocr.ai/main/en/version3.x/module_usage/layout_detection.html)

Google Cloud Vision is a useful paid comparison because its response retains a
text hierarchy and bounding geometry. It should receive downloaded source bytes,
not depend on Google fetching the third-party image URL, because the official
documentation warns that remote hosts may block or throttle such requests.

Source: [Google Cloud Vision OCR](https://docs.cloud.google.com/vision/docs/ocr)

## Sentence segmentation findings

Segmentation must happen inside already-classified source blocks. A heading,
caption, list item, screenshot transition, equation placeholder, or table
placeholder should be an explicit narration unit before prose sentence detection
runs. This prevents a language model or punctuation rule from erasing document
structure.

pySBD is the first candidate because it is rule-based, supports 22 languages, and
has explicit handling for abbreviations, numbers, quotations, parentheses, and
numeric references. spaCy remains useful if custom boundary rules become central;
its Sentencizer exposes sentence-start annotations and configurable punctuation.

Sources:

- [pySBD repository and examples](https://github.com/nipunsadvilkar/pySBD)
- [spaCy Sentencizer](https://spacy.io/api/sentencizer/)

The spike should manually annotate a small boundary set from all three sources.
It must include initials, abbreviations, decimals, citations, quotation endings,
footnote markers, numbered lists, acronyms, code fragments, and OCR mistakes.

## Speech synthesis findings

### Leading first-spike candidate: Amazon Polly Neural

Polly's Neural engine supports SSML, MP3/OGG/PCM output, and sentence, word, and
SSML speech marks. Speech marks contain audio timestamps and byte offsets into the
input text. This is a good match for later highlighting and provides a way to
verify the alignment between narration text and audio.

The current published price is $16 per million characters for Neural speech or
Speech Marks. Audio and Speech Marks are separate requests, so requesting both
should be treated as two billable passes. Polly permits generated speech to be
cached and replayed at no additional synthesis charge.

Sources:

- [Polly Neural voices and feature compatibility](https://docs.aws.amazon.com/polly/latest/dg/neural-voices.html)
- [Polly speech-mark output](https://docs.aws.amazon.com/polly/latest/dg/output.html)
- [Polly pricing](https://aws.amazon.com/polly/pricing/)

Polly Long-form supports all speech marks but currently costs $100 per million
characters and is available only in `us-east-1`; it is better treated as a
quality comparator than the default. Polly Generative costs less than Long-form
but currently does not support speech marks.

### Comparators

Azure Speech raises word, punctuation, and sentence boundary events with audio
offsets and input-text offsets, and supports SSML bookmarks. Its HD voice variants
have feature-specific SSML limitations, so the exact tested voice matters.

Sources:

- [Azure speech synthesis events](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/how-to-speech-synthesis)
- [Azure HD voice SSML support](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/high-definition-voices)

Google Cloud TTS supports SSML marks and returned timepoints for compatible
voices. Chirp 3 HD is attractive as a voice-quality comparator and now documents
some synchronous SSML and pronunciation controls as preview features, but other
Google voice-list documentation still describes more restrictive Chirp behavior.
That moving compatibility surface should be verified by an actual request before
we depend on timepoints or SSML.

Sources:

- [Google Cloud TTS SSML timepoints](https://docs.cloud.google.com/text-to-speech/docs/ssml)
- [Chirp 3 HD controls](https://docs.cloud.google.com/text-to-speech/docs/chirp3-hd)
- [Google Cloud TTS pricing](https://cloud.google.com/text-to-speech/pricing)

The existing OpenAI Speech API is not a good new dependency for this spike. The
official OpenAI documentation says its current Speech API models are deprecated
and scheduled to shut down on January 6, 2027, with migration to a Realtime API
workflow. Realtime speech may be worth revisiting later, but adopting a retiring
request-to-file endpoint for a new batch pipeline would create immediate migration
work.

Source: [OpenAI text-to-speech guide](https://developers.openai.com/api/docs/guides/text-to-speech)

## Audio artifact strategy

The first spike should generate one file per narration unit rather than one opaque
document-length file. It should also emit an ordered playlist and a manifest that
maps each audio file to:

- Stable narration-unit identifier.
- Exact spoken input.
- Original source span or generated-cue reason.
- Voice, engine, speed, and synthesis settings.
- Content hash and provider request identifier.
- Duration and any returned timing metadata.

Individual files make selective correction and regeneration cheap, preserve
sentence navigation, and avoid using elapsed-time offsets as the source of truth.
The provider adapter should be able to generate MP3 for easy local listening and
retain a lossless or raw option for later assembly experiments.

## Local environment implications

The workstation currently has:

- `uv 0.11.26`
- Node.js `v24.22.1`
- OpenJDK `21.0.11`

It currently does not expose a usable Python interpreter, npm, Docker, or FFmpeg
on `PATH`. `uv` can manage an isolated Python runtime and project environment, so
the recommended Python spike does not require changing the system Python setup.
GROBID is possible with the installed Java runtime, but the absence of Docker
makes it less convenient as the first parser. FFmpeg is not required to evaluate
per-sentence audio and can be deferred until concatenation or transcoding is
actually needed.

## Proposed experiment

### Phase A — Extraction and ordering

1. Snapshot the two webpages and the arXiv PDF with resolved URLs and content
   hashes.
2. Run Trafilatura against both webpages with links, images, formatting, metadata,
   and structured output enabled.
3. Run Docling against the arXiv PDF and retain JSON, Markdown, pictures, and
   provenance.
4. Run PaddleOCR against each article-body screenshot in the LessWrong post.
5. Produce a local review report showing every extracted block in order beside
   its source kind, source location, warning state, and image preview where
   applicable.
6. Run GROBID on the arXiv PDF only if Docling output is ambiguous, or as the
   planned independent comparison after the basic path works.

### Phase B — Segmentation

1. Hand-label a representative boundary sample from all three documents.
2. Run pySBD only within prose-like blocks.
3. Record false splits and missed splits as regression fixtures.
4. Add the smallest source-independent boundary rules needed; avoid silently
   rewriting source text to make segmentation easier.

### Phase C — Speech

1. Select roughly 20 narration units covering ordinary prose, abbreviations,
   citations, numbers, technical names, quoted text, OCR text, a heading, and a
   generated screenshot transition.
2. Generate sentence-level audio with one Polly Neural voice.
3. Generate the same sample with one quality comparator, preferably Google Chirp
   3 HD or Azure Speech.
4. Evaluate naturalness, pronunciation, consistency across separately generated
   sentences, latency, metadata usefulness, regeneration behavior, and measured
   cost.
5. Adopt a speech provider only after listening to the samples.

## Acceptance measures for the spike

- Every narration unit has a traceable source or an explicit generated-cue reason.
- No article navigation or site chrome appears in the narration plan.
- Every meaningful LessWrong screenshot is represented in source order, with OCR
  confidence and visible transition units.
- The arXiv PDF's major sections, paragraph order, figures, captions, and
  appendices agree with the HTML reference or have explicit discrepancies.
- Sentence-boundary errors in the hand-labeled sample are reported as test
  failures rather than manually hidden in generated output.
- A single corrected unit can be re-segmented and re-synthesized without changing
  unrelated audio files.
- The generated files play in ordinary local audio software in continuous order.

## Decision gates after the experiment

The spike should provide enough evidence to record separate decisions for:

- Python as the initial pipeline implementation language.
- Trafilatura or another webpage extractor.
- Docling, GROBID, or a routed PDF strategy.
- Local versus cloud screenshot OCR.
- Sentence-segmentation implementation and regression corpus.
- Initial speech provider, voice, output format, and caching policy.
