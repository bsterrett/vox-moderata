# TTS reading companion

This repository is an early, working prototype of a mobile-first web app that
helps people understand scientific papers and other dense material by combining
speech with reader-controlled pacing and the original document's structure and
visuals.

The local folder is labelled `TTS` and the GitHub repository is named
`vox-moderata`; no product name has been chosen.

## Status

Product discovery with a working, disposable spike, built for one
English-speaking reader who listens eyes-free first, and since 2026-11-18 for a
few readers that reader invites. The local pipeline captures
public webpages and PDFs, preserves source structure and links, OCRs article
screenshots, emits exact sentence spans, prepares narration, and generates
sentence-level audio. A private hosted reader on AWS plays published documents
on the owner's phone and computer, with lock-screen controls. The AWS stack is
adopted provisionally; no production framework, parser, OCR engine, speech
vendor, or canonical data model has been selected. Native Android remains a
fallback if browser limits become material.

Polly Neural Joanna is the lead prototype voice, and Windows Zira is the free
local fallback. `prepare-document` applies narration preparation (quiet
references, table announcements, and a reviewed per-document policy) to whole
documents; players built directly by `synthesize-sapi` still use the
segmenter's spoken text. Experiment details and costs are in
[`docs/research/`](docs/research/).

## Current focus

The private hosted reader is live on AWS (CloudFront, Cognito sign-in, an HTTP
API with one Lambda, and private S3 storage). It holds the Hidden Messages paper,
prepared for listening (references and prompt appendices announced and skipped,
AI-written equation readings) and voiced in Polly Joanna. The owner's first listen
on the Pixel, on 2026-11-15, went well; the
[phone test record](docs/research/2026-11-14-phone-lock-screen-test.md#results)
has the feedback and the changes made from it.

Notes on sentences (marked Research or Feedback) and cross-device resume are
deployed (2026-11-15); switching devices is not yet tried. Speed, the pause
between sentences, and the pause after tables are continuous sliders
(2026-11-17). The speed slider centers 1×, giving slower speeds half the track.
The reader's library page takes links to new sources (arXiv, web pages, PDF
links); `process-queue` on the owner's computer prepares, voices, and publishes
them (2026-11-17). The invited-reader API and site are live as of 2026-11-18,
with one invited account configured. Each reader has their own library, positions,
notes, and spending limits. The [invitation guide](docs/invite-a-reader.md)
covers adding a reader. Since 2026-12-28 a cloud worker runs every five minutes for the
owner's queued web pages and arXiv HTML papers, so those should not need the computer; it
has not prepared a source yet ([what remains](docs/queue-without-the-computer.md#turning-it-on)).
PDFs and invited readers' sources still wait for the computer.
Not built yet: compressed audio, and PDF conversion in the cloud. Polly spending so
far is about USD 2.50 of a USD 10 allowance, kept in the spend ledger; the USD 50/month hosting target is a
planning and alert threshold.
Unresolved choices are on the [decision log's Open list](docs/decisions.md#open).

Recently finished: the Polly-versus-Zira listening comparison, the narration
preparation sample, and extraction fixes that stop silent text loss and keep
quotations and footnotes distinct.

Local agents provision and change the hosting infrastructure with a separate
builder role. The [hosted design](docs/first-hosted-version.md),
[role specification](docs/aws-builder-role.md),
[role setup](docs/aws-builder-setup.md), and
[foundation setup](docs/aws-foundation-setup.md) describe the service scope,
permission boundaries, and the administrator steps already taken.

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
- [`docs/glossary.md`](docs/glossary.md) for the terms shared by the docs and code.
- [`docs/research/2026-11-13-pipeline-options.md`](docs/research/2026-11-13-pipeline-options.md)
  for the first parser, OCR, segmentation, and speech-provider investigation.
- [`docs/research/2026-11-13-spike-results.md`](docs/research/2026-11-13-spike-results.md)
  for measured corpus results, known failures, and the paid-test boundary.
- [`docs/cloud-test-auth.md`](docs/cloud-test-auth.md) for the least-privilege AWS
  handoff and optional later Google Cloud setup.
- [`docs/first-hosted-version.md`](docs/first-hosted-version.md) and
  [`docs/aws-builder-role.md`](docs/aws-builder-role.md) for the first hosted
  release design and local-agent provisioning role.
- [`docs/aws-builder-setup.md`](docs/aws-builder-setup.md) for the executable
  administrator handoff and verification status.

## Run the local spike

The spike runs on Windows with Python 3.12 managed by `uv`. It also needs:

- Windows PowerShell, which ships with Windows, for the free SAPI voice
  (PowerShell 7 is used instead when `pwsh.exe` is on `PATH`);
- an installed Microsoft Edge or Google Chrome, used to render pages whose static
  HTML is unusable (the LessWrong source needs this) and to run the player's
  playback/navigation tests, which are skipped when neither browser is installed.

Generated source snapshots, models, audio, and review artifacts live under ignored
`runs/`, `.cache/`, and `.tools/` directories. [`.env.example`](.env.example) lists
the environment variables used below.

```powershell
$projectRoot = (Get-Location).Path
$env:UV_CACHE_DIR = Join-Path $projectRoot '.cache\uv'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $projectRoot '.tools\python'
$env:HF_HOME = Join-Path $projectRoot '.cache\huggingface'
uv sync
uv run pytest -q

# Capture and extract the acceptance corpus, then OCR the LessWrong screenshots.
uv run dense-reader ingest-web-corpus
uv run dense-reader ingest-pdf --url 'https://arxiv.org/pdf/2310.18512' --slug 'preventing-hidden-reasoning-pdf'
uv run dense-reader ocr-images --run-dir 'runs\critical-look-at-lean4'

# Generate local audio, a player, and an audit for every run. The long essay
# alone produces several hundred sentence files, so this step takes a while.
$runs = 'adolescence-of-technology', 'critical-look-at-lean4',
    'preventing-hidden-reasoning-html', 'preventing-hidden-reasoning-pdf'
foreach ($run in $runs) {
    uv run dense-reader synthesize-sapi --run-dir "runs\$run"
    uv run dense-reader audit-run --run-dir "runs\$run"
}
uv run dense-reader compare-runs `
    --reference-run 'runs\preventing-hidden-reasoning-html' `
    --candidate-run 'runs\preventing-hidden-reasoning-pdf' `
    --output-dir 'runs\comparisons\preventing-hidden-reasoning-html-vs-pdf'

# Build the provider-neutral listening sample and the no-audio preparation review.
uv run dense-reader build-listening-sample
uv run dense-reader prepare-narration-sample
```

### Test the player on a phone

`synthesize-sapi` also builds format B section tracks. After changing the player
or the track builder, `build-player --run-dir <run>` rebuilds both from the
existing audio. To listen on a phone on the same Wi-Fi network:

```powershell
uv run dense-reader serve --run-dir 'runs\critical-look-at-lean4'
```

The command prints the address to open on the phone. Windows asks once whether
Python may accept network connections; allow private networks only. The server
answers only home-network addresses. The
[phone test protocol](docs/research/2026-11-14-phone-lock-screen-test.md) lists
what to check.

### Publish to the private hosted reader

These commands use the `dense-reader-builder` profile (`AWS_CONFIG_FILE` must
point at the ignored `.aws/config`) and read the administrator's foundation
outputs from the ignored `.aws/dense-reader-hosting.json`. The Polly step prints
its cost without `--execute`, and refuses work past the run cap or the owner's
spend allowance. The spend ledger lives in the state table: `ledger show` prints
the total and the allowance, `ledger allowance --allowance-usd 15` changes the
allowance, and `ledger import` copied the old `runs/polly-spend-ledger.jsonl`
into the table once (the file stays as a record).

```powershell
uv run dense-reader ledger show
uv run dense-reader prepare-document --run-dir 'runs\preventing-hidden-reasoning-html' `
    --output-dir 'runs\hidden-messages' --fetch-figures `
    --policy 'corpus\narration\preventing-hidden-reasoning-html.json'
uv run dense-reader synthesize-polly-run --run-dir 'runs\hidden-messages' --max-cost-usd 1 --execute
uv run dense-reader hosting-deploy
uv run dense-reader publish-site
uv run dense-reader publish-document --run-dir 'runs\hidden-messages' --document-id hidden-messages
```

`process-queue` handles sources queued from the reader's library page, by the
owner or an invited reader. It captures public sources,
has Claude (through the `claude` command, with no tools) write its narration
policy (or GPT-6 Luna on Amazon Bedrock, with `--policy-provider bedrock`; tell
invited readers before using it on their sources), prepares narration, and publishes it after Polly synthesis. A source
already prepared, including one published by hand, is reused. Queued pages
that require live browser rendering stop for manual review. A source whose
estimate is above `--max-document-usd` (default 2) waits for approval in the reader; an invited
reader's source waits above `--reader-max-document-usd` (default 2) or past
`--reader-allowance-usd` (default 5 in total), and only the owner approves it,
in the reader or with `--approve <item id>`.
The spend ledger's allowance caps the total.
`--list` shows the queue with each item's reader and ID, and `--once` processes a
single source.

```powershell
uv run dense-reader process-queue --list
uv run dense-reader process-queue
```

`try-policy --run-dir 'runs\queue\<item id>'` has GPT-6 Luna write the policy of a
source that already has one and compares the two; it asks only with `--execute`, and
changes nothing published.

`export-notes --document-id hidden-messages` writes feedback notes from every
reader, labelled by reader, as Markdown into the ignored `runs/notes/`.
`--kind research` or `all` exports the owner's notes only, unless `--reader R1`
(a label from `Readers` in `.aws/dense-reader-hosting.json`) names someone else.

Invited readers are added in an administrator session; see
[docs/invite-a-reader.md](docs/invite-a-reader.md).

`hosting-deploy` creates or updates the `dense-reader-dev` stack through change
sets run by the deployment role. Creating the stack takes two steps (storage and
sign-in client, then the API function and routes); updates upload the API code
first and take one step, so the reader keeps working during a deploy. It deploys the
cloud queue worker only if `.aws/dense-reader-hosting.json` has `CloudWorker`:
`"owner"` (the owner's sources), `"all"` (invited readers' too), or `"paused"`. Follow
[Turning it on](docs/queue-without-the-computer.md#turning-it-on) first. Document
bundles are immutable; the library catalog changes last.

### Rebuild after code changes

After changing segmentation code, `resegment-run --run-dir <run>` rebuilds
narration units from the preserved blocks and OCR without refetching; rerun
`synthesize-sapi` and `audit-run` afterwards. `reprocess-pdf-run` does the same for
a preserved PDF, and `reprocess-html-run` re-extracts a preserved HTML capture
(for example, after an extraction fix) without refetching it.

### Optional paid Polly comparison

These steps call Amazon Polly through the least-privilege role in
[`docs/cloud-test-auth.md`](docs/cloud-test-auth.md). Without `--execute`, the
command only prints the worst-case list-price estimate. With it, the cost cap is
checked before any request, and outputs already in the cache are reused rather
than requested again.

```powershell
$env:AWS_CONFIG_FILE = Join-Path $projectRoot '.aws\config'
uv run dense-reader synthesize-polly-sample --include-speech-marks --max-cost-usd 1
uv run dense-reader synthesize-polly-sample --include-speech-marks --max-cost-usd 1 --execute
uv run dense-reader build-listening-comparison

uv run dense-reader synthesize-polly-sample --include-speech-marks --max-cost-usd 1 --execute `
    --sample 'runs\narration-preparation\changed-sample.json' `
    --output-dir 'runs\narration-preparation\polly-joanna'
uv run dense-reader build-narration-comparison
```

The comparison pages are written to `runs/listening-sample/comparison.html` and
`runs/narration-preparation/comparison.html`. They keep preferences and notes in
browser storage and can export them as review JSON files, which are ignored by
version control.

Each synthesized run contains:

- `document.spike.json` with ordered blocks, narration units, provenance, and warnings;
- `review.html` for extraction inspection;
- `audio/manifest.json` and `audio/playlist.m3u8`;
- `audio/sections.json` and `audio/sections/`, one track per section (format B);
- `player.html`, which opens directly in a desktop browser and uses a mobile layout;
- `audit/audit.json` and `audit/audit.md` for unresolved review items.

`prepare-narration-sample` also writes a no-audio before-and-after review to
`runs/narration-preparation/review.html`.

## Contributing

Contributions are welcome as pull requests. [`AGENTS.md`](AGENTS.md) holds the
project's working rules and [`docs/decisions.md`](docs/decisions.md) the
decisions behind them. No AWS access is needed: the local spike runs without
it, and only the owner deploys the hosted reader or runs paid Polly tests. Keep
credentials, AWS account and resource IDs, live addresses, and anything that
identifies a reader out of commits.

## License

Released under the [MIT License](LICENSE). Contributions are accepted under the
same license.
