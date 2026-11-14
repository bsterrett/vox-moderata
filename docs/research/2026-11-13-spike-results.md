# Local pipeline spike results — 2026-11-13

## Outcome

The first milestone works end to end without a paid service: source capture,
structured extraction, screenshot OCR, exact source-span segmentation,
sentence-level WAV generation, playlists, extraction reviews, automated audits,
and mobile-sized structure-aware players. The outputs remain research artifacts;
they do not settle a production stack or vendor.

## Corpus measurements

| Run | Blocks | Narration units | Headings | Images | Tables | Retained links | Local audio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Adolescence of Technology | 230 | 810 | 20 | 0 | 0 | 232 | 8,123.7 s |
| Critical look at Lean4 | 52 | 165 | 9 | 4 | 0 | 23 | 1,218.2 s |
| Paper: arXiv HTML | 303 | 534 | 42 | 11 | 3 | 71 | 4,843.3 s |
| Paper: PDF via Docling | 299 | 537 | 51 | 8 | 3 | 7 | 4,461.1 s |

Together these runs contain 2,046 sentence-addressable files and about 5 hours
11 minutes of local baseline audio. The players were exercised in a 390 × 844
headless Edge viewport. The browser smoke test covers manual and continuous
progression, next, replay, the two-step previous behavior, speed changes, inline
links and visuals, and saved progress after reload.

## Web extraction

- Trafilatura cleanly extracted the Dario Amodei essay: the current automated
  audit reports only two unusually long spoken units and no provenance or
  lossless-segmentation errors.
- LessWrong's static response was an error-like page with title `414`. The
  browser-rendered fallback recovered the 52-block article, its correct Open
  Graph title, four in-body screenshots, and 23 links while excluding comment
  images and reaction icons.
- Link targets initially disappeared even though link text survived. The adapter
  now records link text and absolute URL on each containing block, and the player
  exposes them beside the passage.

## Screenshot OCR

RapidOCR recovered 89 lines from the four LessWrong screenshots. Reported mean
confidence by image was 0.994, 0.996, 0.985, and 0.955. The result includes 33
image-text narration units and eight explicit transition units. Each image-text
unit retains OCR provenance and confidence; the current screenshot-article audit
has no automated review items.

Confidence is not a correctness proof. A person still needs to compare the OCR
against the source screenshots before an OCR provider can be adopted. The sticky
mobile preview and full-size image link make that review possible while listening.

## PDF and HTML comparison

The automated heading comparison matches 41 of the HTML reference's 42 headings
to the PDF output without ordering inversions. It exposes these disagreements:

- Docling misses the Appendix G heading.
- Docling promotes ten prompt labels—such as `System:`, `User:`, `Encoder`, and
  `Decoder`—to section headings.
- HTML contains 11 image blocks while Docling identifies eight figures.
- Both representations identify three tables.

The PDF adapter now saves all eight figure crops and all three table crops at
twice the PDF point resolution. It retains five blocks containing seven embedded
or literal links. Bibliographic citation links are still substantially more
complete in arXiv HTML.

## Segmentation and narration policy

pySBD runs only inside prose-like blocks. Its non-destructive character spans are
retained exactly: rejoining the unit source strings reproduces every prose block.
Detached closing quotes, numeric note suffixes, and footnote-return symbols are
merged into the preceding sentence. The return symbol remains in source text but
is not spoken. Raw URLs remain inspectable and are spoken as “link available.”

Current audit review counts are:

- Essay: two long units.
- LessWrong article: zero items.
- arXiv HTML: 21 items—11 silent but visible images, three long units, and seven
  unusually short units from paper markup or prompt examples.
- PDF: 13 items—eight silent but visible figures, one long unit, and four short
  units.

Equations, citation phrasing, footnote placement, prompt/code narration, and
table summarization still need explicit listening policies. Their source material
is visible rather than silently discarded.

## Local speech baseline

Windows SAPI with Microsoft Zira Desktop produced one WAV per narration unit.
The manifest records voice, rate, exact spoken input, content hash, synthesis
hash, duration, provenance, and warnings. Cache identity includes text, voice,
rate, and provider, so correcting one unit or changing a setting does not reuse
stale audio or require regenerating unrelated units.

This baseline validates mechanics and caching, not voice quality. It has no word
or sentence timing metadata within a unit and is not the expected production
voice.

## First paid comparison and spend boundary

`corpus/listening-sample.json` selects 20 units spanning headings, ordinary and
technical prose, quotations, numbers, citations, math-like markup, OCR prose, an
OCR table, a figure caption, a table placeholder, a link cue, and generated image
transitions. The generated sample is 2,452 billable characters and 188.5 seconds
with the local voice.

At currently published US list prices, outside any account-specific free tier:

| Proposed request | Published rate | Estimated sample cost |
| --- | ---: | ---: |
| Amazon Polly Neural audio | $16 / 1M characters | $0.039232 |
| Amazon Polly Neural audio plus a separate Speech Marks pass | $32 / 1M characters combined | $0.078464 |
| Google Chirp 3 HD audio | $30 / 1M characters | $0.073560 |

Amazon states that speech and Speech Marks are separately billed and that cached
audio may be replayed without another synthesis charge. Google documents a
0-to-1-million-character free allowance for Chirp 3 HD, but billing must be
enabled; actual account charges therefore depend on account state. Azure's public
page documents a 0.5-million-character monthly F0 allowance but does not expose a
stable numeric pay-as-you-go price in the retrieved page.

Sources:

- [Amazon Polly pricing](https://aws.amazon.com/polly/pricing/)
- [Amazon Polly FAQ](https://aws.amazon.com/polly/faqs/)
- [Amazon Polly Neural voices](https://docs.aws.amazon.com/polly/latest/dg/neural-voices.html)
- [Google Cloud Text-to-Speech pricing](https://cloud.google.com/text-to-speech/pricing)
- [Google Cloud supported voices](https://docs.cloud.google.com/text-to-speech/docs/list-voices-and-types)
- [Azure Speech pricing](https://azure.microsoft.com/en-us/pricing/details/speech/)

The authorized Amazon Polly Neural `Joanna` run completed through a dedicated,
least-privilege AWS role. Audio plus sentence and word Speech Marks required 40
provider requests over two passes, submitting 4,904 characters. The list-price
estimate recorded in the manifest is USD 0.078464; an account's final bill may be
lower if a free allowance applies. The run produced 20 MP3 files (969,136 bytes)
and 20 Speech Marks files containing 410 timing records. A verified cached rerun
made zero synthesis requests and added USD 0.00 to the estimate.

`runs/listening-sample/comparison.html` presents each Polly file beside the same
Microsoft Zira input, with mobile-responsive controls, playback speed, a per-item
preference, and free-form notes saved to local browser storage and downloadable
as JSON. Headless Edge verification found all 20 comparisons and all 40 audio
paths, decoded both audio formats, confirmed that review state survives reload,
and validated review export. Human listening is now the gating input.

Google `en-US-Chirp3-HD-Aoede` remains an optional second comparator. Setting up
Google billing and credentials is deferred until the Polly comparison shows that
a second paid engine is worth testing.

### Whole-document Polly projection

The current narration units can also project full-document cost without making a
provider request. At the published USD 16 per million characters for Joanna
Neural, audio and Speech Marks are separately billed passes:

| Current extracted representation | Characters per pass | Audio only | Audio + Speech Marks |
| --- | ---: | ---: | ---: |
| Adolescence of Technology webpage | 130,092 | $2.08 | $4.16 |
| Hidden Reasoning PDF | 60,541 | $0.97 | $1.94 |
| Hidden Reasoning arXiv HTML | 63,145 | $1.01 | $2.02 |

These are list-price projections before any free tier or credits and exclude the
small costs of future storage, delivery, and application infrastructure. Cached
audio can be replayed without another Polly synthesis charge.

## Known gaps before hosted mobile web deployment

- Human listening and OCR review are still required; automated confidence and
  browser smoke tests do not measure comprehension.
- The PDF heading hierarchy requires correction or routing to arXiv HTML when
  available. Representation choice must remain visible to the user.
- Figure-to-passage association is currently based on an explicit Docling caption
  reference when available and otherwise the next narrated block; this is a
  review heuristic, not a settled data model.
- Footnote text is extracted, but reference-to-note association and deferred
  playback are not implemented.
- Mathematical notation and tables need concise, source-visible narration rules.
- Background playback, browser media sessions, screen-sleep recovery,
  lock-screen/headset behavior, and one-handed use need testing on the actual
  Android phone. Native Android remains a fallback if these fail materially.
- Notes, highlights, bookmarks, questions, and comprehension checks remain
  intentionally deferred.

## First listening feedback

The first user listen-through of the PDF player confirmed that the basic player
behavior matches the intended first test. It also identified narration quality as
the next product risk: the local SAPI voice is droning and unnatural, raw citation
phrasing is disruptive, and recurring paper structures need more graceful
policies. The cloud sample intentionally retains citation and math-like stress
cases so voice quality can be evaluated separately from later text-to-speech
transformations.

AWS authentication uses a local source profile only to assume the dedicated
`DenseReaderPollyTestRole`. The role's least-privilege policy grants only
`polly:DescribeVoices` and `polly:SynthesizeSpeech`, and no AWS credential is
stored in the repository.

## Provider comparison feedback — 2026-11-14

The user reviewed 14 of the 20 paired samples and preferred Polly Joanna in all
14. Finishing the remaining voice pairs was unnecessary because the result was
already consistent. Polly was repeatedly described as clearer and more natural;
the perceived compression difference is a synthesis-quality observation rather
than literal file compression because Zira was stored as PCM WAV while Polly was
stored as MP3.

The listening review also separated provider quality from narration-preparation
failures:

- `10–100x` needs an evidence-backed multiplier rendering such as “10 to 100
  times.”
- The `6` after `further out.6` is a linked note marker, not a decimal or part of
  the claim.
- OCR had flattened a date, heading, and body sentence before TTS.
- Quotation cadence can matter even when every word is pronounced correctly.
- The dense OCR table is an inspection task, not useful linear narration.

The new provider-neutral preparation spike records transformations and semantic
annotations without modifying exact source text. Its OCR layout step groups
preserved bounding boxes into rows, keeps date/heading/prose boundaries, and
detects repeated tabular columns. The no-audio 20-case preview changes four
spoken inputs: multiplier expansion, linked-note deferral, dense-table inspection,
and bibliographic-citation deferral. References now default to quiet/on-demand.
Dense tables use a two-second interruptible pause before continuous playback
resumes. Quotation rendering remains undecided.

Only those four changed inputs were then synthesized with the same Polly Joanna
voice and settings. Audio plus Speech Marks required eight requests and 1,136
characters across both passes, for an additional USD 0.018176 list-price estimate.
The original-versus-prepared mobile comparison validates all eight audio files
and local review export. Total estimated Polly usage across both experiments is
USD 0.096640 before any free tier or credits.
