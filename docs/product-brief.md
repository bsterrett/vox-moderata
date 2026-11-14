# Product brief

## Problem

Conventional text-to-speech and prerecorded narration impose a timeline on the
reader. Dense material does not have a uniform cognitive cost: one sentence can
be absorbed immediately while the next requires replay, inspection of a figure,
or a quiet pause. Most audio players make those actions cumbersome because they
navigate by elapsed time, provide weak controls when the phone is locked, and
separate the narration from the document's visuals and links.

## Product intent

Help a reader understand difficult material while listening by making the pace
and unit of progression feel as controllable as visual reading.

Success is not simply finishing more audio. The product should reduce the effort
needed to stop, think, revisit a meaningful unit, inspect supporting material,
and resume in context.

## Terminology

For text and PDF sources, the first pipeline stage is **content extraction and
structuring**, not transcription. Transcription would be needed later for audio
or video sources. Keeping those concerns separate will make quality failures
easier to diagnose.

## Core experience hypothesis

1. The reader shares or pastes a URL.
2. The app extracts a structured document while preserving provenance.
3. The reader selects a section and starts listening.
4. The app speaks a semantic unit, usually a sentence, and maintains an explicit
   position in the source.
5. The reader can switch at any point between continuous playback and stopping
   after every sentence.
6. Previous, replay, pause, and next operate on semantic units. Important actions
   remain available through browser media controls, including lock-screen and
   headset controls where the browser and operating system allow.
7. Opening the app reveals the currently spoken text and nearby figures, links,
   citations, equations, and headings.
8. Progress is saved so the reader can resume reliably, including on another
   signed-in device once synchronization is introduced.

## Delivery sequence

### Milestone 1 — Local document-to-audio pipeline

The first implementation does not need to be a phone app. It should:

- Accept a public webpage or PDF URL, with arXiv as an important case.
- Extract an ordered, inspectable narration plan that retains source boundaries,
  headings, links, figures, captions, citations, and extraction warnings.
- Detect meaningful text inside images and place it intentionally in the reading
  order. Image-derived text must remain distinguishable from body text.
- Segment narration into sentence-level units.
- Generate ordinary audio files plus an ordered playlist or equivalent artifact
  that can be tried in existing local audio software.
- Preserve enough intermediate output that a human can diagnose whether a bad
  result came from fetching, extraction, OCR, ordering, segmentation, or speech.
- Avoid silently narrating navigation, advertisements, malformed equations, or
  low-confidence OCR as if they were source prose.

### Milestone 2 — Local structure-aware player

A lightweight local player should exercise the product interaction before hosted
deployment. It should support:

- Switching immediately between continuous playback and stopping at every
  sentence. Stop-after-sentence is the provisional default.
- Sentence-level replay, previous, and next controls.
- Highlighting the active sentence and showing nearby links, figures, and
  captions.
- Inspecting equations and tables rather than forcing a literal narration when
  the generated speech would be misleading.

Discovery status as of 2026-11-13: a disposable local spike exercises the first
two milestones across the acceptance corpus, including source-linked sentence
audio, both progression modes, screenshot OCR, inline figures and links, PDF
figure/table crops, and saved browser progress. This is evidence for product
testing, not adoption of its Python, parser, OCR, speech, player, or data-model
choices.

### Milestone 3 — Hosted mobile web experience

Deploy the experience as an HTTPS web application that works from the same URL
on an Android phone and a computer. Test background playback, screen sleep,
one-handed controls, browser media sessions, lock-screen and headset actions,
and installability on the user's actual phone. Add private storage, authentication,
and synchronized reading position only after the single-device reading loop is
useful enough to retain.

### Milestone 4 — Native Android fallback

Do not plan a native Android build merely because the primary device is a phone.
Consider it after mobile web testing only if browser constraints materially harm
background playback, media controls, offline use, document import, performance,
or another core part of the comprehension experience.

## Important qualities

- **Fast control:** common actions should take one deliberate input.
- **Stable position:** playback and the visible document must never disagree
  about the active unit.
- **Source fidelity:** quoted text and scientific notation should not be silently
  rewritten by an AI system.
- **Recoverability:** interruption, sleep, a phone call, or app termination should
  not lose the reader's place.
- **Accessibility:** controls, focus order, contrast, type size, and spoken labels
  should work for a wide range of readers.
- **Privacy:** the app should disclose when document content leaves the device and
  should avoid retaining content on third-party services unnecessarily.
- **Inspectability:** every narrated unit should be traceable to body text,
  image-derived text, metadata, or an explicit generated cue.

## Narration preparation

Speech input is not simply the extracted text. A provider-neutral preparation
stage should retain exact source text while producing a deliberate narration
plan. It has three separate responsibilities:

1. Preserve and repair structure using source evidence, including quotation,
   citation, footnote, OCR-line, heading, table, equation, and link boundaries.
2. Apply reader-facing policies such as whether references are read, deferred,
   or briefly announced and whether dense material pauses for inspection.
3. Let each speech adapter render the same semantic plan using its supported
   pronunciation, prosody, timing, and markup features.

Every changed or omitted span must remain anchored in the visible source. Dense
tables and complex notation may change the activity from listening to inspection
rather than being flattened into misleading speech. Audio cache identity must
include the final prepared request and relevant preparation/policy version so a
change regenerates only affected units.

The current reference policy keeps bibliography citations and footnotes quiet in
speech but accessible on demand from the source. A dense table is announced and
then receives a provisional two-second, user-interruptible pause before continuous
playback resumes. Quotation boundaries are preserved semantically, but the
audible quotation style remains open.

## Risks to test early

- Scientific PDF extraction can scramble reading order, equations, footnotes,
  tables, and multi-column layouts.
- Browser extraction may be blocked, paywalled, or return navigation and ads
  instead of the article.
- OCR can recover words while still placing them at the wrong point in the
  narration. Context and transitions matter in addition to OCR accuracy.
- Sentence segmentation is ambiguous around citations, abbreviations, formulas,
  and headings.
- Mobile browsers and operating systems restrict background work and customize
  lock-screen media controls; behavior must be tested through screen sleep and
  task switching on the target phone.
- Speech engines vary in latency, cost, pronunciation, offline support, and the
  precision with which playback position can be synchronized to text.
- Source access and storage may have copyright or publisher-terms implications;
  the product should import material the reader is authorized to access rather
  than act as a redistribution service.

## Current scope choices

- Public webpages and PDF-form papers are the initial inputs; arXiv will be a
  common source. Authenticated pages and scanned PDFs are not initial promises.
- Both continuous and stop-after-sentence playback are required, with switching
  available within a document.
- Cloud extraction, OCR, and speech services are permitted. Privacy, offline
  operation, predictable cost, and ownership of generated audio remain important
  evaluation criteria rather than hard constraints.
- Initial visual support should show active text and relevant figures, captions,
  citations, and links. Equations and tables should be inspectable but need not be
  narrated literally by default.
- Notes, highlights, bookmarks, questions, and comprehension checks are deferred
  explicitly and should be revisited after the core reading loop is validated.
- Hosted mobile web is the first deployment target, with desktop access through
  the same application. Native Android is a contingent fallback rather than the
  next planned implementation.
- Cross-device saved position is a desired experience. Identity, private storage,
  synchronization, conflict handling, and offline behavior remain open design
  questions.
- The representative documents and their expected behaviors are maintained in
  `docs/acceptance-corpus.md`.
