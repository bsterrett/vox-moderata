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

## Audience and scope

The primary audience is the project owner: one English-speaking reader on their
own Android phone and computer. Since 2026-11-18 the owner can also invite readers
to try the hosted reader and give feedback, starting with one friend. Invited
readers get the same features, with their own library, positions, notes, and
spending limits; nothing else is built for them yet. Since 2026-12-07 the source
is public and open to contributors; contributing does not change this audience.

- **Eyes-free first.** The main situation is listening with the phone locked or in
  a pocket. The screen is for optional inspection: the reader should be able to
  take the phone out to look at a table, figure, or equation, then carry on.
- **English only** for the foreseeable future.
- **Not goals for now:** self-registration, sharing or redistributing documents
  or audio beyond each reader's own library, languages other than English, and
  work whose only purpose is serving other users, such as billing or onboarding.
  A reader who queues a source another reader already has gets the same prepared
  document, since each asked for it themselves. A way to discover what others are
  reading may come later.

### North star

Listening to a document should yield as much useful understanding as reading it.
This is a direction rather than a measured target; no effort goes into measuring
it yet.

## Terminology

For text and PDF sources, the first pipeline stage is **content extraction and
structuring**, not transcription. Transcription would be needed later for audio
or video sources. Keeping those concerns separate will make quality failures
easier to diagnose. [`docs/glossary.md`](glossary.md) defines the terms shared by
the docs and code.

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
8. Progress is saved so the reader can resume reliably on another signed-in
   device; synchronization is required in the first hosted slice.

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
  sentence. Neither mode is the default; the player remembers the last one used.
- Sentence-level replay, previous, and next controls.
- Equal space on the speed slider for slowing down and speeding up, with 1× at
  the midpoint. The owner usually slows papers down to follow the reasoning.
- Highlighting the active sentence and showing nearby links, figures, and
  captions.
- Inspecting equations and tables rather than forcing a literal narration when
  the generated speech would be misleading.

Discovery status as of 2026-11-13: a disposable local spike exercises the first
two milestones across the acceptance corpus, including source-linked sentence
audio, both progression modes, screenshot OCR, inline figures and links, PDF
figure/table crops, and saved browser progress. This is evidence for product
testing, not adoption of its Python, parser, OCR, speech, player, or data-model
choices. By 2026-11-14 Polly Joanna had become the lead prototype voice, and
narration preparation had been tried on a 20-item listening sample; see the
decision log.

### Milestone 3 — Hosted mobile web experience

Deploy the experience as an HTTPS web application that works from the same URL
on an Android phone and a computer. The first hosted slice plays documents and
audio prepared on the owner's computer and published to a private library;
links queued from the phone, processed on the owner's computer, arrived on
2026-11-17; cloud processing of web pages was deployed on 2026-12-28. Include private sign-in and
synchronized reading position in this first hosted version, as selected on
2026-11-14. The computer need not remain running after publication.

Test background playback, screen sleep, one-handed controls, browser media
sessions, lock-screen and headset actions, and installability on the user's
actual phone. The [first-pass architecture](first-hosted-version.md) proposes AWS
components, with USD 50/month as the initial usage-dependent planning and alert
target; technical adoption and deployment remain pending. Local agents must be
able to provision and change the project's infrastructure through the
[separate builder role](aws-builder-role.md).

### Milestone 4 — Native Android fallback

Do not plan a native Android build merely because the primary device is a phone.
Consider it after mobile web testing only if browser constraints materially harm
background playback, media controls, offline use, document import, performance,
or another core part of the comprehension experience.

## Important qualities

- **Fast control:** common actions should take one deliberate input.
- **Stable position:** playback and the visible document must never disagree
  about the active unit.
- **Source fidelity:** source text is never silently altered. AI-generated
  material, such as a description of a table, a spoken rendering of notation, or
  a decision to skip markup, is allowed when it is labelled as generated, traceable
  to the source it describes, and offered alongside the original rather than in
  place of the reader's own inspection.
- **Recoverability:** interruption, sleep, a phone call, or app termination should
  not lose the reader's place.
- **Accessibility:** controls, focus order, contrast, type size, and spoken labels
  should work eyes-free and one-handed for the primary reader, which also keeps
  the app usable by others if it is shared later.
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
rather than being flattened into misleading speech. A labelled AI-generated
description may accompany that announcement, but it supplements the table or
notation instead of standing in for it. Large language models are expected to
help here, within the narration-policy layer. Audio cache identity must
include the final prepared request and relevant preparation/policy version so a
change regenerates only affected units.

The current reference policy keeps bibliography citations and footnotes quiet in
speech but accessible on demand from the source. A dense table is announced and
then receives a provisional two-second, user-interruptible pause before continuous
playback resumes. Because listening is eyes-free first, the pause has to leave time
to take out the phone and look; two seconds is probably too short, and the
behavior remains open. Quotation boundaries are preserved semantically, but the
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
  than act as a redistribution service. With the owner and a few invited readers
  this mainly governs what is cached: each library holds only sources its reader
  queued. Sharing the app more widely would need a deliberate answer.

## Current scope choices

- The owner plus a few invited readers, English-speaking, eyes-free first; see
  Audience and scope.
- Public webpages and PDF-form papers are the initial inputs; arXiv will be a
  common source. Queued pages that require browser rendering need manual review
  on the owner’s computer. Authenticated pages and scanned PDFs are not initial promises.
- Labelled AI-generated aids, such as table descriptions, notation renderings, and
  decisions about skipping markup, are permitted under the source-fidelity rule.
- The first hosted slice publishes audio prepared on the computer. Whether a
  later cloud pipeline generates whole documents or works ahead of the reading
  position remains open, as does the per-document cost ceiling.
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
- Private sign-in and cross-device saved position are required in the first
  hosted version. Their mechanisms and conflict handling remain proposed in the
  first-pass design; offline document downloads are deferred for this slice.
- The representative documents and their expected behaviors are maintained in
  `docs/acceptance-corpus.md`.
