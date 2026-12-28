# First hosted version design

Prepare documents and audio on the owner's computer, publish them to a private
library, and listen from the same HTTPS address on Android and desktop. Include
private sign-in and cross-device resume. Local agents must be able to provision
and change this project's hosting infrastructure as well as publish code and
documents. These scope choices were confirmed on 2026-11-14.

The owner adopted the AWS components below provisionally on 2026-11-15 and
authorized their deployment and a USD 5 Polly allowance (decision log: “Start
the hosted version with the phone test”), since raised to USD 10. USD 50/month
remains an initial planning and alert target; cost varies with usage.

Status (2026-11-15): the reader is deployed and the Hidden Messages paper is
published; the owner's first phone listen went well. Notes and cross-device
resume are deployed, in a DynamoDB table named `dense-reader-dev-state` (decision
“Keep reading position and notes in DynamoDB”). Since 2026-11-17 the reader has
a library page and a processing queue (see “Processing queue” below). Since
2026-11-18 it also serves readers the owner invites (see “Invited readers”
below). The first milestone deviates from this design in three recorded ways: it
reuses the spike player's plain JavaScript with a hand-written PKCE sign-in
instead of TypeScript and a maintained OpenID Connect client; it keeps the
refresh token in browser storage; and the administrator created the resources
with AWS-generated IDs in a separate foundation stack.

## The first reading loop

1. On the computer, run capture, extraction, OCR, segmentation, narration
   preparation, and bounded Polly synthesis using the existing adapters.
2. Validate a hosted bundle containing the structured document, prepared
   narration, audio, figures, source anchors, and warnings. Publish it privately.
3. On the phone or computer, open the web app, sign in, choose a document, and
   start listening. The local computer can be switched off after publication.
4. Switch between continuous playback and stopping after each sentence. Pause,
   replay, previous, next, and resume use the existing semantic control mapping.
5. Inspect the active passage, figures, tables, equations, and quiet references
   without losing position. Resume from a saved position on the other device.

No phone URL import, cloud extraction, cloud speech generation, new-user sign-up,
sharing, notes, offline downloads, custom domain, or native app is required in
this version. (Notes arrived on 2026-11-15, and links queued from the phone on
2026-11-17, processed on the owner's computer.) Labelled AI narration aids remain permitted product work, but the
first hosting role does not need an LLM provider grant.

## Recommended architecture

Use AWS `us-west-2` for regional services, an AWS-provided CloudFront HTTPS
hostname, and small replaceable adapters. Retain the existing Python pipeline
locally. Build the browser player with TypeScript, ordinary HTML audio, and
Media Session integration; no UI framework is necessary for this first pass.
Use a small Python Lambda for the private API and CloudFormation for reproducible
infrastructure. (These choices were recorded as provisionally accepted on
2026-11-15.)

| Component | Proposed service | Responsibility |
| --- | --- | --- |
| Web delivery | CloudFront and private S3 site bucket | Public application code over HTTPS |
| Sign-in | Cognito user pool and hosted sign-in | The owner and invited readers; self-registration disabled |
| Private library | Separate private S3 content bucket | Published document bundles and library catalog |
| Application API | API Gateway HTTP API and one Python Lambda | Authorized library/manifest reads, media URLs, and progress |
| Reading position | One DynamoDB on-demand table | Revision-aware progress and notes for each reader |
| Deployment artifacts | Separate private S3 deployment bucket | Versioned code packages and infrastructure templates |
| Diagnostics | CloudWatch logs and alarms | Redacted errors, short retention, API health |

```mermaid
flowchart TD
    Local[Local pipeline and agents] -->|Publish validated bundles| Content[Private S3 library]
    Reader[Android or desktop browser] --> Site[CloudFront: application code]
    Reader --> Login[Cognito: owner sign-in]
    Reader --> API[HTTP API and Python Lambda]
    API --> Content
    API --> Position[DynamoDB: reading position]
    API --> URLs[Authorized expiring media URLs]
    URLs --> Reader
```

There is no ECR, container build, cloud parser, or always-on server. (A queue of
sources, stored in the state table and processed on the owner's computer, was
added on 2026-11-17.) The
current Windows-specific browser capture and SAPI fallback can remain local.
Only Polly-generated or other explicitly supported portable audio is published;
the hosted application does not depend on Windows voices.

## Processing queue

Added on 2026-11-17 (decision “Queue sources from the reader and process them on
the owner's computer”).

- **Reader:** the library page lists published documents and the queue, and takes
  a link (arXiv, a web page, or a PDF). A bare address reopens the document last
  opened by the signed-in reader on that device, or the only document; otherwise it shows the library.
  The Library button returns there.
- **API:** `GET` and `POST /queue`, and `PATCH` (approve or retry) and `DELETE
  /queue/{itemId}`. Items live in the state table under `pk = "QUEUE"`, `sk =
  "ITEM#<id>"`. Only http and https addresses without credentials are accepted,
  and a link already waiting is not added twice.
- **Worker:** `dense-reader process-queue` on the owner's computer claims the
  oldest waiting item with a conditional write (a claim older than two hours can
  be taken over). Each claim has a unique token; progress writes require it, so
  a superseded run cannot continue after a failed write. Progress writes also
  renew the two-hour stale-claim clock. The worker then captures, has Claude
  write the narration policy, prepares narration, checks the Polly estimate
  against the per-document cap and allowance, synthesizes, builds section tracks,
  and publishes. Working files stay in `runs/queue/<item id>/`. A cloud worker that
  does the same for web pages is built but not deployed; see
  [queue-without-the-computer.md](queue-without-the-computer.md).
- **Permissions:** the builder role may put items only in the `QUEUE` partition;
  the runtime role already reads and writes the table.

## Invited readers

Added on 2026-11-18 (decision “Let invited readers use the hosted reader,
starting with one friend”). [invite-a-reader.md](invite-a-reader.md) gives the
administrator steps.

- **Who gets in:** the API accepts the owner (`OWNER_SUB`) and the invited
  readers' Cognito user IDs (`READER_SUBS`, from `Readers` in the ignored
  `.aws/dense-reader-hosting.json`, which maps each ID to a short label such as
  `R1`). Anyone else who signs in is told the account has no access.
- **Libraries:** a reader may open a document if one of their own queue items
  was published as it. The owner may also open documents published by hand. The
  catalog records the source URL and the originating queue item for new publications.
  For older entries, the bundle manifest supplies the source URL.
- **Reading state:** positions and notes are kept under `pk =
  "USER#<sub>#DOC#<id>"`. The browser also scopes its cached position and last
  document to the signed-in reader.
- **Queue:** items record `submitted_by`; older items without it are the owner's.
  Each reader lists, retries, and removes only their own. Only the owner
  approves, either in the reader, which also lists other readers' sources while
  they wait for approval, or with `process-queue --approve <item id>`. A source whose arXiv paper (any version) or address
  matches a published document is shared at once, by the API or the worker,
  without being prepared again; the item records `reused_from`.
- **Limits for invited readers:** at most three sources waiting, USD 2 per
  document, and USD 5 in total, counted from the estimates of their published
  sources. Adds and retries compete for the same waiting slots. Speech already
  requested for a queue item counts when a later attempt publishes it. Above
  either spending limit, a source waits for the owner. The owner's limits and the
  overall Polly allowance (USD 10) are unchanged by this.
- **Public addresses only:** the API refuses numeric and local-network
  addresses. The worker fetches inside `network_guard.public_only()`: each
  download and each redirect step must resolve only to public addresses, and
  each connection uses one of those verified addresses. HTTPS verifies the
  original hostname. Downloads stop at 100 MB. A queued page that needs a live
  browser stops with a message asking the owner to review it manually.
- **Exports:** `export-notes` exports feedback from every reader, labelled, and
  research notes only from the owner unless `--reader` names someone.

## Private access

CloudFront origin access control lets CloudFront retrieve the site assets without
making the S3 bucket public. It does not authenticate readers. Only public
application code goes in that bucket; document text, figures, audio, and reading
history never do. See [AWS origin access control documentation](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html).

Use Cognito authorization code with PKCE and a browser client without a client
secret. Register exact callback/logout URLs and validate OAuth state with a
maintained OIDC client. Keep the access token in memory and the refresh token in
browser storage, protected by a strict content security policy, so the reader
stays signed in for 90 days (decision 2026-11-15; the first milestone uses a
small hand-written PKCE flow). API Gateway validates issuer, audience, expiry,
and an access-token scope. API code additionally checks the immutable Cognito
`sub` against the configured owner and invited readers, not just membership in
the pool. Disable public sign-up; the owner account is established during setup,
and invited readers' accounts by the administrator.

Sources: [Cognito PKCE](https://docs.aws.amazon.com/cognito/latest/developerguide/token-endpoint.html)
and [API Gateway JWT authorization](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-jwt-authorizer.html).

The browser receives no AWS credentials. After checking ownership, the API returns
expiring S3 GET URLs for known objects in the selected published bundle. These
URLs are bearer capabilities: keep them out of logs, referrers, and position
records. Restrict CORS to the app origin, allow needed media range requests,
and refresh URLs before expiry. Test this while the phone is locked, including
long sessions. CORS is not authorization. Use `no-store` for private API responses
and do not add private service-worker caching in this release. See
[S3 presigned URLs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html).

## Hosted bundles and publishing

Introduce a versioned hosted-bundle wrapper around the existing disposable spike
format. It contains a stable document identifier, source-version hash, narration
revision, explicit source anchors, a manifest of allowed objects, content hashes,
and relative paths. This does not adopt the spike schema as the canonical
long-term document model.

Connect narration preparation to full documents before publishing acceptance
content: quiet references and table announcements currently work only in the
sample workflow. Preserve exact source text, transformations, OCR provenance,
figures, links, and warnings. Keep the current table-pause behavior provisional
until real-phone testing resolves it.

Upload only files listed in a validated bundle manifest. Never recursively upload
the repository or an entire `runs/` directory. Reject absolute paths, traversal,
symlink escapes, unlisted files, embedded credentials, and active imported HTML
or SVG. Render escaped structured source text and safe figure formats. Any
retained raw capture is private diagnostic data, never executable app content.

Write an immutable bundle under `documents/<document-id>/<version>/`, verify all
objects, then update `library/catalog.json` last using an S3 conditional write.
An interrupted upload must not expose a partial document. The API resolves
documents and asset paths through that catalog and manifest rather than signing
arbitrary client-supplied bucket keys. Publishing the same content reuses it;
the previous bundle remains available for rollback and position mapping.

Retain encryption, public-access blocking, and HTTPS-only access on every bucket.
Use service-managed encryption initially. Define a short recovery period for
object versions and database backups, and make delayed erasure clear. A local
unpublish command removes the catalog entry before cleaning up document versions;
never delete the entire content bucket as a routine release operation.

## Reading position and phone behavior

Save the document/source version, block locator, source-span anchor, narration
revision, progression mode, playback state, and progress revision. Sequential
spike unit numbers alone are insufficient. Save locally immediately and synchronize
at sentence boundaries or pause, rather than every audio time event.

Use optimistic concurrency: each server write identifies the revision it replaces.
On a stale write, let the reader choose local versus newer server position. Do
not automatically choose the furthest sentence, because replay is intentional.
When a new bundle changes segmentation, map an exact source anchor or ask for a
restart point; never silently jump to an unrelated unit.

Test sentence transitions while locked, headset play after stop-after-sentence,
previous/next, calls, screen sleep, app termination, expired media URLs, and
cross-device conflicts on the owner's Android phone. Desktop browser automation
cannot prove those behaviors. If per-sentence clip transitions fail in the
background, test a bundled audio track with semantic timing while preserving the
same controls before adding more infrastructure or considering native Android.

## Cost model and limits

Use USD 50/month as an initial planning and alert target, rather than a claim
that elastic usage produces a fixed bill. Keep a small number of bundle/code
versions and short redacted-log retention. This architecture avoids baseline
charges for always-on compute, load balancers, and NAT gateways, but storage,
delivery, requests, authentication, and diagnostics still need an estimate based
on actual use. The amount of newly synthesized narration is likely the main
variable for this workload of the owner and a few invited readers; that is a planning expectation, not a
measured hosting bill. Track new speech characters, retained GB-months, delivered
GB, and request counts separately. Replaying cached audio adds delivery/request
usage, not another synthesis charge. Retention creates an accumulating storage
cost even during a month with little listening.

Polly Neural currently costs USD 16 per million characters. A separate Speech
Marks pass costs another USD 16 per million characters. The current corpus
projects roughly USD 0.97–2.08 per full document for audio alone, before narration
preparation changes the text. Cache reuse avoids synthesis charges on replay.
Sources: [Polly pricing](https://aws.amazon.com/polly/pricing/) and
[local corpus projections](research/2026-11-13-spike-results.md#whole-document-polly-projection).

Keep Speech Marks off initially; sentence highlighting does not need word timing.
Local synthesis must estimate the worst case and require an explicit execution
flag and cost allowance. A proposed USD 3 per-document ceiling would cover the
current examples, but is not yet an authorized allowance. IAM cannot restrict
Polly by dollar cost. Budget alerts are useful but delayed and do not establish
a hard account spending ceiling; see [AWS Budgets limitations](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html).

## Implementation order and acceptance

1. Done: the [IAM-only role setup](aws-builder-setup.md), the recorded
   technical choices and allowances, and the
   [foundation setup](aws-foundation-setup.md) that bound the generated IDs.
2. Done: a private player, published with the Hidden Messages paper rather than
   a synthetic bundle, and a first phone listen.
3. Partly done: full-document narration preparation runs for the paper; the rest
   of the acceptance corpus is not published.
4. Add the library and revision-aware progress synchronization. Verify signed-out
   requests fail for documents, manifests, figures, audio, and progress.
5. Exercise interrupted publication, expired URLs, resegmentation, conflicting
   device saves, unpublishing, and release rollback. Preserve structure and
   playback/navigation tests before adding input formats.

Alternatives considered: phone URL import with cloud extraction/speech workers
(deferred by the owner); device-local progress (owner selected synchronization);
an always-on VM (unnecessary for a published library); a public static player
(incompatible with private documents and history).
