# Project guidance

## Purpose

Build a mobile-first web reading companion for dense documents. It should combine
speech with user-controlled pacing, structure-aware navigation, and immediate
access to the text, figures, and links that support understanding.

The audience is the project owner, an English-speaking reader listening eyes-free
first, plus readers the owner invites to try the hosted reader (one friend so far).
Invited readers get the owner's features with their own library, notes, and
spending limits. Do not build further for other users (sign-up, sharing, billing)
until the decision log says so; see `docs/product-brief.md` for the scope and
non-goals.

## Current phase

This project is in product discovery. Do not commit the project to a framework,
speech vendor, parser, cloud provider, or data model until the relevant product
decision is recorded in `docs/decisions.md`.

## Product principles

- Optimize for comprehension rather than uninterrupted playback.
- Treat sentence, paragraph, heading, figure, equation, citation, and link
  boundaries as first-class data.
- Make pause, replay, previous, next, and resume easy with one hand and, where
  the platform permits it, from the lock screen or a headset.
- Keep the current spoken passage visibly anchored in the source document.
- Preserve source fidelity. Make omitted, transformed, or unparseable material
  apparent instead of silently discarding it.
- Deploy as a hosted mobile web experience first, with desktop access through the
  same application. Consider native Android only if browser constraints become
  material in real use.
- Preserve reading position across devices. Private sign-in and cross-device
  resume are required in the first hosted slice, which plays documents prepared
  locally; the mechanisms remain undecided. See `docs/first-hosted-version.md`
  for the proposed architecture.
- Treat imported documents, reading history, and notes as private user data,
  belonging to the reader who created them. Keep invited readers' email addresses
  out of the repository.

## Engineering expectations

- Keep secrets out of the repository and provide `.env.example` entries when a
  service needs configuration.
- Prefer small, replaceable adapters around document extraction and speech
  providers so early vendor choices do not become the application architecture.
- Add tests for structure preservation and playback/navigation state before
  expanding the ingestion formats.
- Update the product brief and decision log when implementation changes their
  assumptions.
- When a decision replaces or narrows an earlier policy, search `README.md`,
  `AGENTS.md`, and `docs/` for the old wording and update every occurrence in the
  same change, and note the change in the older decision-log entry. Dated notes
  under `docs/research/` are historical records: leave them as written unless a
  short note is needed to keep them from misleading.
- Use the terms defined in `docs/glossary.md`, and add a term there when code or
  docs introduce a new concept.
- Commit and push coherent milestone work to the configured project remote as a
  routine part of implementation. Ask before publishing only when intent or
  scope is unclear, a problem is detected, or the change warrants additional
  caution.
- Before each commit, review the staged diff, keep generated and private data out
  of version control, run proportionate tests, and perform a redacted secret
  scan when credentials or configuration could be affected.
