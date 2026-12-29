# Process the queue without the owner's computer (proposal)

Status: accepted by the owner on 2026-12-08 (see “Choices”). The decision log
records it as “Move the processing queue into AWS, with GPT-6 Luna writing
narration policies”. The glossary's *Processing queue*, *Queue worker*, and
*Document policy* entries change as each stage lands.

Progress on 2026-12-28: stages 1 and 2 are deployed. **The cloud worker runs every
five minutes for the owner's web pages and arXiv HTML papers.** It has not prepared
a source yet: its acceptance checks are next (“Turning it on”, step 5). PDFs and
invited readers' sources still need the owner's computer. Stage 3 is not started.
“Why” and “What the queue worker depends on today” describe the queue before this
change.

## Why

A link queued from the reader waits until someone runs `dense-reader
process-queue` on the owner's computer; while the computer is off, nothing is
prepared. The computer also holds the only copy of the Polly spend ledger, the
only way to approve an invited reader's source above a limit, and the AWS and
Claude sign-ins the worker uses.

The goal: a queued source is prepared, voiced, and published within minutes
whether or not the computer is on, without storing new long-lived secrets.

Out of scope: deployment, which stays on the owner's computer (decision
2026-12-07); hand-prepared documents; the local research tools (the Zira voice,
`serve`, the comparison pages, and `ocr-images`); and comparing other models for
the AI step, which is later evaluation work.

## What the queue worker depends on today

| Step | How it runs on the computer | Needed in the cloud? |
| --- | --- | --- |
| Capture | `httpx` inside `network_guard.public_only()`, then trafilatura and BeautifulSoup. A page that needs a live browser stops for manual review. | Yes; no browser |
| PDF conversion | Docling, which brings torch, torchvision, and transformers (about 0.5 GB of torch and 0.5 GB of downloaded models here) | Only for PDF sources |
| Narration policy | The `claude` command, signed in with the owner's Claude plan, Sonnet, no tools | Yes |
| Spend check | `runs/polly-spend-ledger.jsonl` | Yes |
| Synthesis | Polly through the builder role, whose source key is on the computer | Yes |
| Section tracks, player, bundle | Plain Python | Yes; already portable |
| Publication | S3 through the builder role | Yes |
| Approval above a limit | `process-queue --approve`, the only way for an invited reader's source | Sometimes |
| Owner and reader IDs | The ignored `.aws/dense-reader-hosting.json` | Yes |

Measured so far:

- Synthesis is quick. Polly requests for the 548-sentence queued arXiv paper
  spanned about 90 seconds, and for the 266-sentence Hidden Messages paper about
  55 seconds (spend ledger timestamps).
- Claude's policy took about 10 seconds and reported USD 0.05–0.07 per document
  (decision log, 2026-11-17 and 2026-11-18).
- Of the four sources queued by 2026-12-28, two were HTML (an arXiv paper and a web
  page) and two were PDFs. Stage 2 alone would have prepared only the first two, so
  stage 3 matters more than this proposal first assumed.
- The 56-minute paper took 4 minutes 14 seconds from claim to publication on the
  computer (state table timestamps). The four runs used 3,700 to 7,400 bytes of disk
  per spoken character.
- Docling's time and memory on a cloud CPU have not been measured.

## Recommendation

Run the queue worker as a second Lambda function in the `dense-reader-dev` stack,
in three stages. Each stage is useful on its own, and the computer stays a working
fallback throughout.

Both workers claim items the same way, with a conditional write that gives each
claim a unique token. Every progress write, including the one just before
publication, requires that token and restarts the two-hour clock after which
another worker may take the item over. A worker whose claim was taken over stops
at its next write, before it can publish. A takeover therefore needs one step to
run for two hours without a progress write. Each network request already has a
time limit (60 seconds for fetches and page loads, 15 minutes for each AI
request), and a cloud run ends at Lambda's 15-minute limit, so in practice only a
run on the computer that hangs, or spends two hours in one step such as PDF
conversion, is taken over. A cloud run that is nearly out of time stops by itself, saves its
working files, and puts the source back in the queue, so the next pass continues it
with the audio and policy it has already paid for. Two gaps remain:

- a fetch or speech request already under way when the claim is lost still
  completes, and its speech is paid for;
- a cloud run that is cut off anyway (it crashes, or one step outlasts the time kept
  for it) leaves its item marked as processing until the two hours pass, and loses
  audio it had not saved.

A source that runs out of time or is cut off four times is left for the computer.

### Stage 1: shared state, approvals, and the AI step

No new compute; the computer still processes the queue, but no longer holds the
only ledger, the only way to approve, or a model sign-in.

1. **Spend ledger in the state table** (built 2026-12-08,
   [spend_ledger.py](../src/dense_reader/spend_ledger.py)). A total item
   (`sk = "LEDGER#TOTAL"`) holds the running sum, the overall allowance, and a
   revision number. Each paid request's cost is added to the total by a write
   conditional on that revision before the request is made, and refused if it
   would pass the allowance, so two workers cannot pass it between them; a
   request that fails gives its cost back. Each request that returns becomes an
   entry keyed by the queue item or hand-run document that paid for it and the
   provider's request ID (`LEDGER#ITEM#<item id>#<request id>` or
   `LEDGER#DOC#<document>#<request id>`), so recording it twice keeps one copy.
   If a run stops between the two writes, the total is ahead of its entries by
   that request, never behind. Charging per request rather than reserving a
   document's whole estimate means nothing is left reserved when a run stops.
   `dense-reader ledger import` copies the old file's entries in once, and hand
   runs of `synthesize-polly-run` use the same ledger. Keys in the `QUEUE`
   partition need no change to the builder's permissions, as the migration
   receipt already showed. Raising the allowance is one write to the total
   (`dense-reader ledger allowance`), later perhaps a control in the reader.
   Each AI request is recorded the same way, with its cost from the reported
   token counts at the model's price. That cost is known only afterwards, so the
   most the request could cost (under two cents) is charged first and the
   difference given back. It counts toward the paying
   item's cost, and so toward the per-document limit and an invited reader's
   total, and toward the overall allowance; no request is made once the
   allowance is used up. Messages in the reader still call the total “speech”,
   since the AI step adds under a cent.
2. **Owner approval in the reader for any reader's source** (built 2026-12-08,
   [api.py](../src/dense_reader/hosting/api.py); live since
   2026-12-28). `GET /queue` used to return only the caller's own items, so the
   owner could not see an invited reader's source waiting for approval. The
   owner's view now adds other readers' sources while they wait for approval,
   marked as another reader's and described by their estimate rather than the
   message written to that reader. `PATCH /queue/{itemId}` accepts the owner's
   approval for them; the owner cannot retry or remove them. Invited readers
   still see and change only their own.
3. **The AI step through Bedrock, on the computer too** (built 2026-12-28,
   [bedrock_model.py](../src/dense_reader/bedrock_model.py)). With
   `--policy-provider bedrock`, `process-queue` writes
   policies with GPT-6 Luna through the adapter described in “The AI step” below,
   so the `claude` command and its sign-in are not needed. Claude stays the default
   on the computer until invited readers have been told of the change; after that,
   both workers use the same model, so a policy does not depend on which machine
   prepared the source. The builder role has the same Bedrock grant as the worker.

### Stage 2: a cloud worker for web pages and arXiv HTML

Built 2026-12-28 ([queue_worker.py](../src/dense_reader/hosting/queue_worker.py),
[worker_package.py](../src/dense_reader/hosting/worker_package.py));
deployed the same day.

- **Function.** Python 3.12, packaged as a zip like the API (no container), with
  only the capture, extraction, segmentation, preparation, synthesis, track, and
  bundle modules and their dependencies (httpx, BeautifulSoup, lxml, trafilatura,
  pysbd, and a pinned boto3 rather than the runtime's copy). They come from
  `uv.lock` as ready-made Linux wheels, so the package builds on Windows: 34 MB
  zipped and 76 MB unpacked, against Lambda's 250 MB limit. `cli.py` imports
  Docling, Playwright, RapidOCR, and the SAPI adapter at the top, so
  `ingest_html` moved into `html_ingest.py`. 3,008 MB of memory, the
  15-minute maximum timeout, 4,096 MiB of `/tmp` ephemeral storage, and reserved
  concurrency of one, so cloud invocations process one source at a time. An
  existing 56-minute paper's local queue run uses about 399 MiB; larger sources
  and temporary track files need more room than Lambda's 512 MiB default.
- **Trigger.** An EventBridge schedule starts a pass every five minutes (the
  owner's choice). A pass takes the next waiting source as long as enough of its
  15 minutes remain for another run (10 minutes, set from measured run times), so
  sources queued together do not each wait for the next pass. A pass that finds
  nothing ends within a second or two. A claim with no progress for two hours is
  taken over, as now. Scheduled starts that wait behind a long pass are dropped
  after a few minutes (the function's maximum event age), since the next one
  comes soon. Starting at once when a source is queued was considered (see
  “Alternatives considered”) and can be added later on top of the schedule.
- **AI step.** The same Bedrock adapter as the computer uses from stage 1, with
  the worker's own role.
- **Working files.** The run folder lives on the function's temporary disk. The
  capture, policy, preparation report, and prepared document are then
  copied to a private `work/<item id>/` prefix in the content bucket, so a
  failure can be diagnosed and a source can be re-extracted without fetching it
  again, as `runs/queue/` allows today. The sentence audio and figures of a source
  that was not published are copied too, so a retry, in the cloud or on the
  computer, reuses audio already paid for; a published source's are in its bundle
  already. A lifecycle rule deletes the files after 180 days. Lambda keeps
  `/tmp` between runs while the function stays warm, and a pass every five
  minutes keeps it warm, so the worker deletes its run folder once the files are
  copied and clears any folder left by an earlier run before it claims an item;
  the 4,096 MiB then needs to hold only one run. Measure peak `/tmp` use on a
  larger source before deployment, and fail clearly if the run cannot fit the
  configured limit.
- **Settings.** `CloudWorker` in the ignored `.aws/dense-reader-hosting.json` turns
  the worker on: `"owner"` processes only the owner's sources, `"all"` also the
  invited readers', and `"paused"` stops the schedule. Left out, `hosting-deploy`
  deploys no worker. The IDs of the readers it serves reach it as stack parameters
  (`OwnerSub`, `WorkerReaderSubs`); other readers' sources wait for the computer.
  The
  content bucket's name from an environment variable, since the worker cannot
  read stack outputs. Per-document limits stay as defaults in code; the overall
  allowance lives in the ledger total.
- **What it leaves for the computer.** A PDF source is released with the message
  “PDFs are prepared on the owner's computer” and a field (`needs_computer`) the
  cloud worker skips; `process-queue` on the computer picks it up as today. So is a
  source too long for the function's disk, or that has run out of time four times.
  Pages that need a
  live browser still stop for manual review.
- **Network guard.** Unchanged. Outside a VPC, Lambda has no home network to
  protect, but loopback (where Lambda's own runtime interface listens) and
  link-local addresses must stay refused.

### Stage 3: PDFs in the cloud

Planned (owner's choice, 2026-12-08), after stage 2. Docling with CPU-only torch
and its models comes to roughly 1–2 GB, beyond a zip package's 250 MB limit, so it
needs a Lambda container image (up to 10 GB) and an ECR repository and image
build, all outside every role's current scope. The first step is measuring
Docling's time and memory on the 25-page corpus PDF on a Linux CPU. If it fits in
15 minutes and 10 GB of memory, PDFs run in a container image of the same worker;
if not, Fargate is next, with more infrastructure again. Where the image is built
(the owner's computer, which would need Docker, or a build service in AWS) is
settled with the measurement, consistent with deployment staying on the computer.

## The AI step: GPT-6 Luna through Amazon Bedrock

The step itself does not change. It writes each queued source's narration policy:
which sections to announce and skip, and a spoken reading for every LaTeX
expression. The prompt, the answer's JSON schema, and the validation in
[policy_writer.py](../src/dense_reader/policy_writer.py) stay as they are, and the
readings stay labelled as AI-generated. The model still sees only the document's
title, its headings with the opening words under each, and its LaTeX expressions.
The model call changes: `write_policy` already accepts the function that asks the
model (`ask`), so a Bedrock implementation replaces the one that runs the `claude`
command. The model ID and the provider's name are settings. The adapter passes
both to `write_policy`, so the policy's description and `reading_author` name the
model that wrote it, for example “OpenAI on Amazon Bedrock
(us.openai.gpt-6-luna)”, rather than Claude.

What Bedrock's model card for GPT-6 Luna says, as of 2026-12-08:

- **Model and Region.** Called through the US cross-Region inference profile
  `us.openai.gpt-6-luna` on the `bedrock-runtime` endpoint; the base model ID
  cannot be called in-Region there. `us-west-2` can use the US profile, which
  may serve a request from `us-east-1`, `us-east-2`, or `us-west-2`.
- **API.** `bedrock-runtime` offers Converse, InvokeModel, and OpenAI-compatible
  Chat Completions and Responses. The card's examples use the OpenAI SDK with a
  long-term Bedrock API key. The proposal uses Converse through boto3 instead,
  which signs requests with the worker's IAM role, so no key is stored.
- **Structured output.** Supported without streaming: in Converse,
  `outputConfig.textFormat` set to `json_schema` with strict mode. The schema
  must be an object with every field required and `additionalProperties` false,
  which the existing schemas already are. The adapter treats a refusal or an
  incomplete answer as a failed request, as it treats an unstructured answer now.
- **Reasoning effort.** `none` through `max`; the default is `medium`, which is the
  level wanted, so the adapter leaves it unset. Converse has an
  `outputConfig.effort` field, but no AWS page says OpenAI's models accept it
  (checked 2026-12-28).
- **Permissions.** `bedrock:InvokeModel` on the inference profile and on the
  account's default Bedrock project, as the card lists them, and on the model itself
  in the three Regions, only through that profile, as Bedrock's guide to cross-Region
  inference describes. The model is an AWS Marketplace product sold by OpenAI. The
  account's [first call](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html)
  accepts OpenAI's licence and starts the subscription, which needs Marketplace
  permissions that only an administrator has. No project role gets them.
- **Price.** USD 0.11 per million input tokens and USD 0.55 per million output
  tokens on the US profile, for requests up to 272,000 input tokens. A policy
  request is small; even 20,000 input and 10,000 output tokens, reasoning
  included, cost under one cent.

What AWS says about request content (read 2026-12-28):

- Bedrock
  [does not share it with model providers](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html),
  OpenAI included, and [does not use it](https://aws.amazon.com/bedrock/faqs/) to
  improve the base models.
- AWS keeps a request and its answer for up to 30 days if an
  [automated abuse check](https://docs.aws.amazon.com/bedrock/latest/userguide/abuse-detection.html)
  flags it. Turning that off
  ([zero data retention](https://docs.aws.amazon.com/bedrock/latest/userguide/openai-zdr.html))
  requires a paid AWS support plan.
- [OpenAI's licence](https://aws.amazon.com/legal/bedrock/third-party-models/) for its
  models on Bedrock makes the account holder responsible for having the right to
  send the text, and for what other users of the application do with the model.

Invited readers are told before their sources are sent to it; see “Privacy and
visibility”.

## Permissions

An administrator creates these in a CloudShell session, as with the existing
roles; the application stack still contains no IAM resources.
[create_aws_builder_roles.py](../tools/create_aws_builder_roles.py) has them all
since 2026-12-28, and an administrator applied them that day.

- **New `DenseReaderQueueWorkerRole`,** trusted by Lambda:
  - DynamoDB `Query`, `GetItem`, and `PutItem` on the state table, only for the
    `QUEUE` partition (`dynamodb:LeadingKeys`);
  - S3 reads and writes on the content bucket's bundle, catalog, and `work/`
    prefixes, matching what publication uses today;
  - `polly:DescribeVoices` and `polly:SynthesizeSpeech` in `us-west-2`, because
    `synthesize_polly_document` checks voice availability before requesting audio;
  - `bedrock:InvokeModel` on the GPT-6 Luna US inference profile and the other
    resources the model card lists;
  - log writes to its own log group.

  No IAM, CloudFormation, deletion, or other buckets.
- **Deployment role:** may pass the worker role to Lambda only, and manages the
  second function and its schedule by exact name.
- **Builder role:** gains the same Bedrock grant (stage 1), and may list and read
  `work/` and the worker's logs, so a failed source can be diagnosed or continued on
  the computer. Otherwise unchanged; the worker's package goes under
  `releases/`, like the API's. Until now, model invocation was outside every
  role's scope ([aws-builder-role.md](aws-builder-role.md)); that document
  changes to match.

Budget alerts should include Bedrock. IAM still cannot cap spending in dollars;
the ledger, the per-document caps, and reserved concurrency of one bound it, as
the ledger and caps do now.

## Privacy and visibility

The decision “Cloud processing is permitted but must be visible” covers this
change, and it lists provider retention and privacy among the criteria for
choosing a provider. Invited readers were told their documents go to AWS, Polly,
and Claude. With this change, part of each document (its title, headings, the
opening words under each heading, and its LaTeX expressions) goes to OpenAI's
GPT-6 Luna through AWS instead of to Claude. The owner tells invited readers
before their sources are processed this way; “The AI step” says what AWS shares and
keeps. Captures and working files are
private reader data: they stay in the private content bucket (never the site
bucket) and expire under the lifecycle rule. The worker's logs keep to item IDs
and short messages, with the same short retention as the API's logs.

## Cost

| Item | Estimate |
| --- | --- |
| Worker runs | About USD 0.01 per source (a few minutes at a few GB). The five-minute schedule adds about 8,600 short runs a month, under USD 0.50 at list price even at a second and 3 GB each, and likely within Lambda's free monthly allowance. |
| AI step (GPT-6 Luna) | Under one cent per document at the model card's prices; recorded in the ledger and counted against the allowance |
| Working files | A few MB per published source; up to a few hundred MB, for 180 days, for one that failed part way; cents a month |
| Polly | Unchanged and still capped by the ledger |
| Stage 3, if built | About USD 0.10–0.20 a month to store a 1–2 GB image, plus longer runs |

All of this is well within the USD 50/month planning target.

## What still needs the computer

After stage 2: deploying (by decision), PDF sources (until stage 3), pages that
need a live browser, hand-prepared documents, the research tools, adding a reader
(CloudShell, then the settings file and a deploy), and exporting notes.
Unattended deployment from GitHub is a separate decision; the 2026-12-07 entry
sets its conditions.

## Alternatives considered

- **Starting the worker from a table stream.** Starts within seconds of a
  source being queued, but needs the table's stream turned on, an event-source
  mapping, and stream permissions. Every change to the table would pass through
  the stream and stay there for 24 hours, including readers' reading positions
  and the worker's own progress and ledger writes, and a schedule would still be
  needed to retry runs that stopped.
- **Starting the worker from the API.** The API would start the worker when a
  source is queued, approved, or retried: a few lines of code and permission for
  the API's role to start it. It still needs the schedule to retry runs that
  stopped, so it is an addition for later if the five-minute wait proves
  annoying, not a replacement.
- **A Windows scheduled task on the computer.** Runs the queue without anyone
  typing the command and needs no new infrastructure, but only while the computer
  is on. It is already listed as a later step needing the owner's agreement, and
  could serve as a stopgap while stages 1 and 2 are built.
- **GitHub Actions as the worker.** Free for a public repository, with a browser
  and room for Docling, but a public repository's workflow logs are public, so
  queued links and errors about readers' documents would be exposed. It would
  also need AWS to trust workflow runs.
- **Fargate.** No 15-minute limit, but it needs networking, an image registry,
  and more roles, and the measured times do not need it for HTML sources.
- **A small always-on server.** Moves the dependency to another machine to
  maintain, at a monthly cost.
- **A stored API key for the AI step** (the 2026-11-17 alternative assumed one).
  The model card's own examples use a long-term Bedrock API key, and OpenAI's own
  API would need an OpenAI key and account. Converse with the worker's IAM role
  needs neither.

## Implementation order and acceptance

1. Ledger in the state table. Tests: concurrent charges cannot pass the
   allowance; importing the file reproduces its total; a retried request is not
   counted twice. (Built 2026-12-08, and the file's 977 entries, USD 1.947632,
   imported into the live table the same day with a USD 10 allowance.)
2. Owner approval in the reader. Tests: only the owner approves another reader's
   source, and invited readers still see only their own items. (Built
   2026-12-08, deployed 2026-12-28.)
3. Bedrock adapter for GPT-6 Luna, used by `process-queue` on the computer. (Built
   2026-12-28; the trial passed that day, see “The trial” below.)
   Tests: the existing policy validation tests, provider attribution naming
   OpenAI through Amazon Bedrock, plus a refusal and an incomplete answer treated
   as failures. Then one paid trial on an already-published
   source, checked against its saved policy, before the `claude` command path is
   removed.
4. Worker package. Test: it builds and imports without Docling, Playwright,
   RapidOCR, or the SAPI adapter installed. (Built 2026-12-28. An x86 build also ran
   under Ubuntu with only the package's own libraries: re-extracting both HTML
   captures gave the same text as on Windows.)
5. Deploy stage 2. Acceptance, with the computer off: a web page and an arXiv
   HTML paper queued from the phone are published; the ledger total matches the
   Polly requests; a queued PDF waits for the computer with a clear message; and
   a forced failure leaves its working files under `work/`. Confirm the worker
   role permits voice discovery, measure peak `/tmp` use against 4,096 MiB,
   check that a pass in a warm function finds no earlier run's files in `/tmp`,
   check that two sources queued together are both processed in one pass, and
   verify that a superseded claim cannot publish.
6. Stage 3. First measure Docling on the 25-page corpus PDF on a Linux CPU, then
   build the container image or Fargate task the measurement calls for.
   Acceptance, with the computer off: a queued arXiv PDF and a PDF link are
   published, within the same spending checks as HTML sources.

### The trial

On 2026-12-28 `dense-reader try-policy` had GPT-6 Luna write the policy of the queued
arXiv paper, which has 67 expressions and a policy Claude wrote. Each request cost
USD 0.002, and the first took 23 seconds.

- **Readings:** all 67, with none refused. They differ from Claude's mainly in saying
  “r sub task” where Claude said “r task”, which is what the instructions ask for.
- **Skips, first request:** the same three ranges as Claude's, plus one covering C.2
  and C.3 of an appendix. C.2 is nearly all transcript tables, but C.3 has a few
  paragraphs of explanation. The request had described C.3 only by the table it opens
  with. Luna also wrote “47 entries” (correct) instead of the `{entries}` placeholder.
- **Change:** the request now says how many of a section's paragraphs are tables and
  quotes its first text outside a table. The instructions say to judge each section by
  itself, to name only the part skipped, and to write the placeholder. They apply to
  Claude too.
- **Skips, second request:** the reference list and the two prompt sections only, so
  it now narrates more than Claude's policy did (the sample strategies in Appendix E).

This is one paper and two answers. A long paper with several requests, and a page
without expressions, have not been tried.

## Turning it on

In this order; each step leaves the computer working as it does today.

1. **Administrator, in CloudShell:** apply the new role script, as in
   [aws-builder-setup.md](aws-builder-setup.md) (“Role updates”); done 2026-12-28. Then
   check the account's Lambda limit (1,000 on 2026-12-28):

   ```bash
   aws lambda get-account-settings --region us-west-2 --query AccountLimit
   ```

   The worker reserves one concurrent run and AWS keeps at least 10 unreserved, so
   `ConcurrentExecutions` must be 11 or more. Some newer accounts start at 10; if so,
   request a higher quota before step 4, or the deployment fails and rolls back.
2. **Owner, in the same CloudShell** (done 2026-12-28): read
   [OpenAI's licence for Bedrock](https://aws.amazon.com/legal/bedrock/third-party-models/)
   and what “The AI step” says about request content. Making the model's first call
   accepts the licence for the account; this one costs well under a cent:

   ```bash
   aws bedrock-runtime converse --region us-west-2 --model-id us.openai.gpt-6-luna --messages '[{"role":"user","content":[{"text":"Reply with the word ready."}]}]' --inference-config maxTokens=500
   ```

   It is outside the spend ledger, which records only the application's requests. AWS
   may take up to 15 minutes to finish the subscription.
3. **Agent** (done 2026-12-28; see “The trial”): one paid trial, about two cents at
   most, on a source that already has a policy. It compares the two and changes
   nothing published.

   ```powershell
   uv run dense-reader try-policy --run-dir 'runs\queue\<item id>' --execute
   ```

4. **Owner** (done 2026-12-28): set `"CloudWorker": "owner"` in
   `.aws/dense-reader-hosting.json`, then run `hosting-deploy` and `publish-site`. This also makes stage 1's step 2 live.
5. Run the acceptance checks for stage 2 above, with the computer off. (Seen so far, on
   2026-12-28: the first scheduled run started in 0.9 seconds, found the queue empty in
   0.2 seconds, and used 88 MB of memory. No source has been through it yet.)
6. **Owner:** tell invited readers about the change
   ([invite-a-reader.md](invite-a-reader.md)), then set `CloudWorker` to `"all"` and
   deploy again.

To stop the worker, set `CloudWorker` to `"paused"` and deploy.

## Choices

Settled by the owner on 2026-12-08:

- GPT-6 Luna through Amazon Bedrock writes the narration policy.
- The queue worker moves into AWS, starting with stages 1 and 2.
- Requests may be served in `us-east-1` and `us-east-2` as well as `us-west-2`.
- The AI step's cost goes into the spend ledger and counts against the allowance.
- Stage 3 is planned, starting with the Docling measurement.
- Working files are kept for 180 days to start.
- A five-minute schedule starts the cloud worker; starting it from the API may
  be added later.
