# TTS reading companion

This repository is the starting point for a mobile-first web app that helps people
understand scientific papers and other dense material by combining speech with
reader-controlled pacing and the original document's structure and visuals.

The working name `TTS` is only a repository label; no product name has been
chosen.

## Status

Product discovery with a working, disposable local spike. The spike captures
public webpages and PDFs, preserves source structure and links, OCRs article
screenshots, emits exact sentence spans, generates sentence-level Windows SAPI
audio, and builds a mobile-sized local player. No production framework, parser,
OCR engine, speech vendor, cloud provider, or canonical data model has been
selected. The next deployment target is a hosted web experience usable from the
same URL on Android and desktop; native Android is a fallback if browser limits
become material.

## Product direction

The app should let a reader provide a URL, turn the source into a structured
document, and move through it in meaningful units rather than arbitrary seconds
of audio. The reader should be able to pause to think, replay or skip a sentence
or paragraph, and view relevant text, figures, citations, and links without
losing their place.

See:

- [`docs/product-brief.md`](docs/product-brief.md) for the current problem and
  proposed first release.
- [`docs/decisions.md`](docs/decisions.md) for decisions that have and have not
  yet been made.
- [`docs/acceptance-corpus.md`](docs/acceptance-corpus.md) for the initial source
  documents and the extraction behaviors they exercise.
- [`docs/research/2026-11-13-pipeline-options.md`](docs/research/2026-11-13-pipeline-options.md)
  for the first parser, OCR, segmentation, and speech-provider investigation.
- [`docs/research/2026-11-13-spike-results.md`](docs/research/2026-11-13-spike-results.md)
  for measured corpus results, known failures, and the paid-test boundary.
- [`docs/cloud-test-auth.md`](docs/cloud-test-auth.md) for the least-privilege AWS
  handoff and optional later Google Cloud setup.

## Run the local spike

The project uses Python 3.12 managed by `uv`. Generated source snapshots, models,
audio, and review artifacts live under ignored `runs/`, `.cache/`, and `.tools/`
directories.

```powershell
$projectRoot = (Get-Location).Path
$env:UV_CACHE_DIR = Join-Path $projectRoot '.cache\uv'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $projectRoot '.tools\python'
$env:HF_HOME = Join-Path $projectRoot '.cache\huggingface'
uv sync
uv run pytest -q
uv run dense-reader ingest-web-corpus
uv run dense-reader ingest-pdf --url 'https://arxiv.org/pdf/2310.18512' --slug 'preventing-hidden-reasoning-pdf'
uv run dense-reader ocr-images --run-dir 'runs\critical-look-at-lean4'
uv run dense-reader synthesize-sapi --run-dir 'runs\critical-look-at-lean4'
uv run dense-reader build-listening-sample
uv run dense-reader synthesize-polly-sample --include-speech-marks --max-cost-usd 1
uv run dense-reader build-listening-comparison
uv run dense-reader prepare-narration-sample
```

Each synthesized run contains:

- `document.spike.json` with ordered blocks, narration units, provenance, and warnings;
- `review.html` for extraction inspection;
- `audio/manifest.json` and `audio/playlist.m3u8`;
- `player.html`, which opens directly in a desktop browser and uses a mobile layout;
- `audit/audit.json` and `audit/audit.md` for unresolved review items.

The first paid cloud-voice experiment is complete. A dedicated assumable AWS
role generated the 20-unit Polly Neural Joanna sample plus Speech Marks for an
estimated list-price cost of USD 0.078464. The local A/B page at
`runs/listening-sample/comparison.html` compares those files with Microsoft Zira,
keeps per-sample preferences and notes in browser local storage, and can download
them as a review JSON file. This is a candidate evaluation, not a speech-provider
selection.

The first provider comparison preferred Polly Joanna in all 14 reviewed cases.
Joanna is therefore the primary prototype voice, while Windows Zira remains a
free local development fallback rather than a hosted-web dependency. Narration
preparation now runs as a provider-neutral stage: it records narrow transformations,
semantic annotations, inspection dispositions, and unresolved warnings before a
speech adapter is selected. Its no-audio review is generated at
`runs/narration-preparation/review.html`.

The four changed stress cases also have an original-versus-prepared Joanna page
at `runs/narration-preparation/comparison.html`. The targeted rerun cost an
estimated USD 0.018176 at list price; unchanged cases were not regenerated.
