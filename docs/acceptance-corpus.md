# Initial acceptance corpus

These sources are not merely demos. Each represents a distinct class of
extraction and narration behavior that the first pipeline must make inspectable.
The expected behaviors are initial hypotheses and should be refined from actual
listening.

## The Adolescence of Technology

Source: <https://darioamodei.com/essay/the-adolescence-of-technology>

Source type: long-form semantic webpage.

Behaviors to exercise:

- Remove site navigation while preserving the title, subtitle, date, table of
  contents, section hierarchy, prose, lists, quotations, and outbound links.
- Keep footnotes associated with their references without inserting long notes
  into the middle of a sentence unexpectedly.
- Preserve the distinction between the author's prose and block quotations.
- Segment a long document reliably and resume at stable source positions.
- Produce warnings if page updates make previously recorded source anchors
  impossible to resolve.

Initial listening policy:

- Do not read the table of contents during normal article playback.
- Announce section headings.
- Keep footnotes quiet: do not speak confirmed note markers, keep footnote bodies
  out of linear narration, and make each note's exact text available on demand
  (decision 2026-11-14, “Keep references quiet and use an interruptible table
  pause”, which replaced the earlier end-of-sentence footnote cue).
- Do not narrate raw URLs; preserve them for inspection.

## A critical look at Lean4

Source: <https://www.lesswrong.com/posts/zHhGa3iQBQcdSifFL/a-critical-look-at-lean4-1>

Source type: JavaScript-oriented article with essential screenshots of quoted
text and technical content.

Behaviors to exercise:

- Remove LessWrong chrome, scores, login controls, comment counts, and unrelated
  page content while retaining article metadata and structure.
- Discover meaningful images in the article body even when the body only exposes
  a filename or generic image label.
- Run OCR on screenshots, retain the original image URL and location, and expose
  OCR confidence or warnings for review.
- Place image-derived text after the body text that introduces it and before the
  body text that responds to it.
- Preserve an explicit boundary between article prose and screenshot text.
- Avoid treating diagrams or decorative images as prose merely because OCR finds
  incidental words.

Initial listening policy:

- Announce “The article now shows a screenshot. It reads…” before meaningful
  screenshot text and announce the return to the article afterward.
- Keep each transition as its own generated narration unit so it can be changed
  without altering source text or rerunning OCR.
- Never silently repair uncertain OCR. Mark low-confidence passages in the
  narration plan and make their audio easy to regenerate after correction.

## Preventing Language Models From Hiding Their Reasoning

Sources:

- Abstract: <https://arxiv.org/abs/2310.18512>
- PDF: <https://arxiv.org/pdf/2310.18512>
- Experimental HTML: <https://arxiv.org/html/2310.18512v2>

Source type: scientific paper available in several representations.

Behaviors to exercise:

- Resolve an arXiv abstract URL to available representations and record which one
  was used for each extraction result.
- Test PDF extraction even when structured HTML is available.
- Preserve title, authors, abstract, nested sections, lists, citations, footnotes,
  figure references, captions, tables, equations, and appendices.
- Avoid reading citation clusters and mathematical markup as distracting strings
  of punctuation.
- Associate figures and captions with nearby references while keeping them
  inspectable separately from prose.
- Make side-by-side comparison of HTML- and PDF-derived reading order possible.

Initial listening policy:

- Announce section headings and figure captions when the surrounding text makes
  the figure relevant.
- Use a concise verbal placeholder for an equation or table that cannot be
  rendered faithfully in speech, then keep the original available for inspection.
- Use human-friendly citation cues only when a citation is important to the
  sentence; do not read raw bracket clusters by default.

## Cross-source acceptance checks

For every source, the pipeline should make it possible to answer:

1. What exact source span produced this narration unit?
2. Is the unit source text, OCR-derived text, metadata, or a generated transition?
3. Why does this unit occur at this point in the narration order?
4. What warnings or confidence information apply to it?
5. Can the unit be corrected and regenerated without rebuilding unrelated audio?
6. Can a listener move between adjacent sentence units without relying on time
   offsets?

## Current spike observations — 2026-11-13

- The long essay produces 230 ordered blocks, 810 narration units, and 232
  retained links. Its automated audit reports two long sentences and no source
  loss or provenance failures.
- The LessWrong page requires the browser-rendered fallback. Four in-article
  screenshots yield 89 OCR lines, 33 image-text units, and explicit transitions;
  comment images and reaction icons are excluded.
- The paper's HTML and PDF representations agree on 41 headings in order and all
  three tables. The PDF pass misses Appendix G, promotes ten prompt labels to
  headings, and identifies eight figures versus the HTML reference's eleven.
- All narration-unit source strings rejoin exactly to their prose blocks. Spoken
  text deliberately replaces raw URLs with a link cue and omits footnote-return
  symbols while preserving both in the source and recording warnings.
- Four mobile-sized local players provide sentence controls, both progression
  modes, speed adjustment, inline links and visuals, and saved progress. Human
  comprehension, OCR correctness, pronunciation, and device ergonomics have not
  yet been evaluated.
