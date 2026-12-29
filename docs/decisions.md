# Decision log

Record durable product and technical decisions here. Each entry should include
the date, decision, reasons, alternatives considered (write “none seriously
considered” when that is true), and consequences. When a later decision replaces
or narrows an entry, say so in the older entry and name the newer one.

## Established

### 2026-10-08 — Mobile-first, Android-primary product

The primary experience is for the user's Android phone, with computer access as
a possible companion experience. This establishes a product priority, not a
framework choice. The phone remains the primary usage context, but the
Android-primary deployment implication is superseded by the hosted-web decision
below.

### 2026-10-08 — Comprehension is the optimization target

The product will favor reader-controlled pacing, semantic navigation, and source
context over seamless, uninterrupted audio playback.

### 2026-11-13 — Start with a local pipeline before user-facing deployment

The first technical target is a local, inspectable pipeline that turns public
webpages and PDF papers into structured narration units and playable audio
artifacts. A lightweight local structure-aware player follows so extraction and
narration behavior can be evaluated before committing to a deployment stack.

This sequence tests the highest-risk content problems before adding mobile
lifecycle and media-control complexity. It does not determine the implementation
language or framework. The initial artifacts should remain usable with ordinary
local audio software and easy for a human to inspect.

### 2026-11-13 — Public webpages and PDF papers are the initial inputs

Public long-form webpages, digitally generated PDF papers, and arXiv URLs are in
scope. Authenticated publisher pages, scanned PDFs, local-file sharing, and other
media may be added later but are not initial acceptance requirements.

When an arXiv abstract URL offers HTML, PDF, and source representations, the
pipeline may choose the best structured representation internally, but it must
preserve the requested source and report which representation it used. PDF
extraction must still be tested rather than hidden by HTML availability.

### 2026-11-13 — Provide two switchable sentence progression modes

The reader must be able to switch within a document between continuous playback
and stopping after each sentence. Stop-after-sentence is the provisional default
for the structure-aware player because comprehension, not passive completion, is
the product's distinguishing goal. The local pipeline should retain individual
sentence audio units so both modes remain possible.

(Superseded in part by “Give the two progression modes equal standing” below:
there is no default mode.)

### 2026-11-13 — Use a provisional semantic control mapping

For the player and any browser or operating-system media controls:

- Play/pause starts or stops narration; at a stopped sentence boundary, play
  advances into the next sentence.
- Next advances to the next sentence.
- Previous restarts the current sentence. A second previous action within two
  seconds moves to the preceding sentence.
- A visible replay control restarts the current sentence directly.
- Volume buttons continue to control volume and are not repurposed.

(Amended by “Skip a section with two quick Next presses” and “Previous early in
a sentence returns to the one that ended” below.)

This is deliberately temporary and should be tuned through use rather than
treated as settled interaction design.

### 2026-11-13 — Cloud processing is permitted but must be visible

Document content and generated speech may be sent to cloud services. Provider
retention, privacy, offline behavior, cost, latency, and ownership or reuse of
generated audio remain selection criteria. The product should identify which
stages use external services and avoid unnecessary retransmission or regeneration.

### 2026-11-13 — Use explicit source transitions for image-derived text

Meaningful text in screenshots belongs in the narration plan, but it must retain
an image-derived source marker. The initial behavior is to announce a transition
such as “The article now shows a screenshot. It reads…” before OCR-derived text
and a corresponding return to the article body afterward. Later testing may
shorten or omit a cue when the surrounding sentence clearly introduces the image
as a quotation, but the source boundary must remain represented in the data.

### 2026-11-13 — Defer annotation and comprehension features

Notes, highlights, bookmarks, questions, and comprehension checks are outside the
first implementation. They remain a documented follow-up area rather than being
rejected from the product. (Narrowed by “Keep reading position and notes in
DynamoDB”: notes on sentences are now built.)

### 2026-11-13 — Use a provisional free/local extraction spike

For the research spike only, use Python 3.12 managed by `uv`, Trafilatura for
webpage extraction, Docling for the first PDF pass, RapidOCR with ONNX Runtime for
the first screenshot OCR pass, and pySBD for sentence-boundary experiments. Use
the installed Windows SAPI voice to validate sentence-level audio artifacts before
testing a paid cloud voice. PaddleOCR remains an OCR comparator rather than an
installed dependency; RapidOCR was sufficient to test source ordering and the
four clean acceptance screenshots with a smaller local setup.

These choices authorize an experiment, not the production architecture. Each
stage must remain behind a small adapter, generated corpus data must stay outside
version control, and adoption decisions will be recorded separately after the
acceptance corpus has been inspected. Mozilla Readability, GROBID, and a second
OCR engine remain comparison candidates rather than initial dependencies.

Alternatives considered: Mozilla Readability, GROBID, PaddleOCR, Google Cloud
Vision, and spaCy, compared in
[`research/2026-11-13-pipeline-options.md`](research/2026-11-13-pipeline-options.md).

### 2026-11-13 — Use a disposable spike document format

The experiment may serialize ordered blocks and narration units as JSON so its
outputs can be inspected and tested. This format is explicitly non-canonical: it
must include a schema label containing the word `spike`, preserve source-kind and
locator information, and may be replaced without a migration commitment after
the experiment.

### 2026-11-13 — Separate exact source spans from spoken transformations

Every narration unit in the spike retains its exact source substring and
character start/end offsets within the containing block. `spoken_text` may differ
for an explicit listening policy—currently raw URLs and footnote-navigation
backlinks are replaced or omitted—but each transformation must add a warning and
the original must remain inspectable.

This prevents sentence cleanup, OCR handling, or speech preparation from silently
becoming a source-text rewrite. The exact field names remain part of the
disposable spike format rather than a canonical model decision.

### 2026-11-13 — Authorize a bounded paid speech comparison

The user authorized up to USD 1.00 for the current listening experiment. (Raised to USD 5 for the hosted first pass by “Start the hosted version
with the phone test” below.) The
prepared 20-unit sample may be sent to cloud speech services, initially Amazon
Polly Neural `Joanna` with Speech Marks and optionally Google Chirp 3 HD
`Aoede`. This authorizes a bounded experiment, not adoption of either vendor.

Every adapter must calculate a worst-case list-price estimate before making a
request, refuse work above the supplied cap, record actual requested characters,
and cache results by provider, engine, voice, settings, and spoken input. Provider
credentials stay outside the repository.

The initial Joanna experiment completed for an estimated USD 0.078464 using a
dedicated least-privilege role. This is evidence for the pending listening
evaluation and does not select AWS or Joanna for the product.

### 2026-11-13 — Deploy a hosted mobile web experience before native Android

The first user-facing deployment target is an HTTPS web application that works
on the user's Android phone and computer. The local browser spike was more useful
than expected, and a shared web application provides the shortest path to testing
the reading experience on the real phone while retaining desktop access.

Native Android is no longer the next planned target. It becomes a fallback if
device testing shows that browser constraints materially damage background
playback, screen-sleep recovery, media-session controls, offline use, document
import, performance, or another core behavior. Before choosing a web framework or
AWS hosting architecture, the next deployed spike should test these constraints
directly and keep infrastructure replaceable.

Alternatives considered: a native Android app first, as the 2026-10-08
Android-primary entry had implied.

Persisted reading position across phone and computer is a desired capability of
the hosted experience. This establishes the product behavior, not an identity,
database, synchronization, or conflict-resolution design.

Narrowed by the 2026-11-14 first-hosted-slice decision below: that release uses
locally prepared documents and includes private sign-in and cross-device resume.
The implementation mechanisms still require a technical adoption decision.

### 2026-11-14 — Prioritize Polly Joanna for prototype speech and retain Zira locally

Amazon Polly Neural Joanna was preferred over Microsoft Zira in all 14 reviewed
samples. The repeated reasons were clearer perceived audio and more natural
inflection, although Zira occasionally conveyed clause or quotation cadence more
effectively. Joanna is therefore the lead voice for prototype listening work.

Zira remains useful as a free Windows development fallback for pipeline and
control testing. It is not assumed to be available to a hosted mobile web
deployment. This decision prioritizes prototype effort; it does not adopt AWS or
Joanna as the production provider, and paid synthesis remains budget-capped and
cached.

Alternatives considered: Microsoft Zira as the only voice; Google Chirp 3 HD
`Aoede`, authorized but deferred until a second paid engine looks necessary; Azure
Speech, researched but not tested.

### 2026-11-14 — Prepare narration independently from speech providers

Narration preparation is separated into three replaceable layers: deterministic
structure and normalization, reader-selectable narration policy, and provider-
specific rendering. Exact source text and provenance remain unchanged. Each
spoken replacement or omission records its source span, rule, reason, and
generated status; semantic annotations such as quotation and citation boundaries
remain available even when the plain spoken text is unchanged.

Initial deterministic work may repair only evidence-backed cases, such as a
confirmed multiplier range or a numeric marker whose source link proves it is a
footnote. Ambiguous notation remains unchanged and visible. OCR layout must use
preserved line geometry rather than flattening all detected lines before sentence
segmentation. Dense tables may be routed to inspection without attempting an
unapproved generated summary. (Narrowed by “Allow labelled AI-generated narration
aids” below: a labelled description may now accompany the announcement.)

Quiet citation/footnote handling is selected below. The semantic-quotation
setting remains provisional because no audible quotation style has been chosen.
Stable resume identity must eventually survive resegmentation; sequential spike
unit numbers are not accepted as the final cross-device position key.

### 2026-11-14 — Keep references quiet and use an interruptible table pause

Bibliographic citations and footnotes should normally stay silent while remaining
available on demand from the visibly anchored source. Confirmed note markers are
removed from prepared speech, footnote bodies are excluded from the linear
narration sequence, and the player exposes their exact text as expandable
reference material. Substantive attribution in prose and figure or section
references are separate cases and are not silently removed by this rule.

Dense tables should receive a short announcement, followed by a provisional
two-second pause in continuous mode, and then playback should continue. During
the pause, the ordinary play/pause control cancels automatic continuation so the
reader can inspect the visible table. The duration is intentionally tunable and
does not belong to a speech provider. (The eyes-free decision below makes two
seconds likely too short. The owner has since chosen to continue after a pause
rather than wait for Play; the lock-screen test below makes the length a 2, 6, or
10 second setting played as real silence, and “Make speed and pauses continuous
settings” makes it a continuous setting.)

Alternatives considered: reading citations inline, announcing them briefly
(“citation available”), and reading footnotes at the end of the containing
sentence with a short cue; see
[`research/2026-11-14-narration-preparation.md`](research/2026-11-14-narration-preparation.md).

### 2026-11-14 — Build for one English-speaking reader, eyes-free first

The only audience is the project owner. The app may be shared later if it
reaches a level of polish the owner is happy with, but no work is done for other
users until then. English is the only supported language for the foreseeable
future. Listening is primarily eyes-free, with the phone locked or in a pocket;
the screen is for optional inspection.

Reasons: the owner is the only reader the project has to serve, and designing
for others now would add account, cost, and copyright work without evidence that
it is needed.

Alternatives considered: building for a general audience from the start
(deferred until the app is worth sharing); eyes-on, read-along listening as the
primary mode (kept as a secondary mode).

Consequences: identity and synchronization only need to serve one person's
devices, and multi-user accounts, billing, onboarding, and redistribution are out
of scope. English-only components are acceptable. Inspection content must not be
a dead end when the phone is pocketed: an announcement has to leave time to take
the phone out and look. The north star, unmeasured for now, is that listening to
a document yields as much useful understanding as reading it.

(Narrowed on 2026-11-18 by “Let invited readers use the hosted reader, starting
with one friend”: the owner may invite readers, each with their own library,
notes, and spending limits. Self-registration, billing, and sharing remain out of
scope.)

### 2026-11-14 — Allow labelled AI-generated narration aids

AI systems, including large language models, may help prepare narration: for
example, describing what a table contains when announcing it, rendering notation
or markup in speakable form, or deciding whether markup should be narrated at
all. Their output must be labelled as generated, traceable to the source it
describes, and offered alongside the original. It never replaces source text or
stands in for the reader's own inspection of a table or figure. This work belongs
to the narration-policy layer of narration preparation.

Reasons: literal speech of tables, notation, and markup is often awkward or
misleading, and a short interpretation can help the reader decide whether to
look. The earlier product-brief wording, “should not be silently rewritten by an
AI system”, was ambiguous; the operative word is “silently”.

Alternatives considered: rule-based preparation only, which leaves tables as bare
announcements; replacing difficult content with generated summaries, rejected
because a summary would substitute for the reader's own understanding.

Consequences: generated aids need a generated source kind or annotation, a cache
identity that includes the model and prompt, and the same visible review as other
transformations. The model, when it runs, and how its output is reviewed remain
open.

### 2026-11-14 — Host locally prepared documents with private cross-device resume

The owner selected a first internet-accessible version that plays documents
prepared on the local computer, with private sign-in and synchronized position
between phone and computer. Local agents must also be able to provision and
change this project's hosting infrastructure, rather than being limited to
publishing code onto administrator-managed infrastructure.

Reasons: this tests the actual phone reading experience while retaining the
existing local preparation pipeline. It removes cloud ingestion and worker
infrastructure from the first hosted slice without postponing private access or
resume between devices.

Alternatives considered: phone URL import with cloud processing; private sign-in
with device-local position; an agent role limited to code deployment.

Consequences: the previous product-brief sequence deferring authentication,
private storage, and synchronization is replaced for this slice. A separate
`DenseReaderBuilderRole` is the proposed AWS role name; the existing Polly test
role remains unchanged. The [hosted design](first-hosted-version.md) and
[permission specification](aws-builder-role.md) propose the technical details.
The owner selected USD 50/month as an initial planning and alert target and
expects usage-dependent costs, not a fixed bill. Technical adoption, final
policies, and execution allowances remain to be recorded. No new role, hosting,
or paid synthesis was created by the design pass.

The subsequent roles-only setup decision below narrows the administrator handoff:
initial role creation must not provision hosting resources. (Narrowed on
2026-11-17: the reader can queue links, which the owner's computer processes; see
“Queue sources from the reader and process them on the owner's computer”.)

### 2026-11-14 — Create IAM roles without provisioning hosting resources

The owner requested creation of the builder role, confirmed an administrator
CloudShell session is available, and then explicitly limited setup to roles only.
The briefly approved empty-foundation scope was withdrawn before its command
was run. The executable handoff therefore creates three IAM roles with inline
permissions and one additive AssumeRole grant on the existing source user.
It creates no CloudFormation stack or hosting resources.

Reasons: access setup should be independently reviewable and should not begin
hosting provision. Initial policies can safely target explicit bucket, function,
table, and application-stack names. CloudFront, HTTP API, and Cognito IDs are
generated, so their permissions are omitted until actual IDs are supplied through
a reviewed administrator policy update. The result is staged access, not complete
unattended deployment authority for every planned service on day one.

Alternatives considered: creating an empty private foundation to obtain all IDs
immediately (withdrawn by the owner); account-wide service creation/tagging grants
(not selected). The [setup guide](aws-builder-setup.md) and
[IAM-only script](../tools/create_aws_builder_roles.py) implement this scope.

Consequences: no hosting or speech spending is triggered by role setup. The
administrator run and local verification were subsequently completed as recorded
below. The existing Polly role and its permissions are preserved.

### 2026-11-14 — Activate and verify local builder access

Use the `dense-reader-builder` AWS profile for local agent work requiring the
new builder permissions. The owner completed the IAM-only setup in CloudShell:
all three roles were configured, IAM Access Analyzer reported no findings, and
all 25 identity-policy simulations passed. The profile was appended to the ignored
project AWS configuration without changing the existing Polly profile or storing
temporary credentials.

Local checks independently verified direct and profile-based assumption,
Polly voice lookup in `us-west-2`, and CloudFormation template validation. IAM
role listing, CloudFront distribution listing, Polly lookup in `us-east-1`, and
direct assumption of the deployment role were denied as expected.

Reasons: agents need a usable local profile and evidence that the intended access
and sampled restrictions work. Alternatives: none seriously considered; this is
verification of the approved roles-only setup.

Consequences: role setup is complete. No hosting or speech was created. Full
deployment validation and grants for services with generated resource IDs remain
deferred until hosting is deliberately provisioned.

### 2026-11-14 — Give the two progression modes equal standing

Continuous playback and stopping after each sentence are equal modes with no
default. The player remembers the last mode used for each document and offers a
large one-tap switch. On first use, before any mode has been chosen, it starts in
stop-after-each-sentence mode. This supersedes the provisional
stop-after-sentence default in “Provide two switchable sentence progression
modes”.

Reasons: the owner expects to switch between the modes while listening to most
documents and doubts any document will be heard entirely one sentence at a time.

Alternatives considered: keeping stop-after-sentence as the default; making
continuous the default.

Consequences: websites cannot add custom buttons to the Android lock screen, so
switching modes requires the screen. The standard lock-screen controls follow the
provisional control mapping in either mode.

### 2026-11-14 — Test lock-screen listening on the phone before hosting

Before any hosting work, run a phone test (Phase 0) with no AWS use and no
spending. Lean4 is re-fetched, re-segmented, and voiced with the free Zira voice.
The existing local player gains Media Session lock-screen controls (play/pause,
previous, next, and the current sentence as the track title) using the
provisional control mapping unchanged, and is served from the owner's computer
over home Wi-Fi. Two audio formats are compared:

- A: one file per sentence, as before;
- B: one track per section, with at least half a second of silence between
  sentences so stopping after a sentence lands in silence.

In continuous mode, a table announcement is followed by real silence of 2, 6, or
10 seconds, chosen in the player, and playback then continues; pausing during the
silence stops there. This replaces the earlier two-second timer, which a locked
phone may delay. (Since 2026-11-17 the length is a continuous setting; see “Make
speed and pauses continuous settings”.)

Reasons: whether Chrome on the owner's Pixel keeps lock-screen controls through
short clips and long sentence-mode stops is the riskiest open question, and it
needs none of the hosted pieces. Chrome is reported to skip its media
notification for very short media, and many sentences are only a few seconds
long.

Alternatives considered: building the private hosted version first and testing
the phone at the end (the first version of the spike plan); native Android first.

Consequences: the results choose the audio format, the table gap length, and
whether the control mapping holds, and they give early evidence on web versus
native. Hosting work waits for them. No Polly spending is involved.

Update 2026-11-15: the phone could not reach the computer over the home network,
and the owner chose not to debug a local setup. The lock-screen checks move to
the first hosted version; see the
[test protocol](research/2026-11-14-phone-lock-screen-test.md#results).

### 2026-11-14 — Record listening-policy answers that are not yet built

The owner answered several policy questions ahead of the work that needs them:

- A paper's reference list, author block, or appendix transcript gets one short
  announcement, such as “References, 88 entries, skipped”. Appendices are
  announced and can be skipped.
- Generated material, such as an AI reading of an equation, is marked on screen
  only. There is no audio indicator for now; an unobtrusive tone might be tried
  later.
- Adding documents from the phone and offline downloads are wanted eventually but
  are not part of the next spikes.

Reasons: recording the answers now keeps later work from re-asking them.
Alternatives: none seriously considered. Consequences: none of this is
implemented yet.

### 2026-11-15 — Start the hosted version with the phone test

The owner approved Phase 1 after the local phone test could not reach the
computer. Its first milestone is the lock-screen checklist on a private hosted
player; the library and cross-device resume follow. The hosted design is
adopted provisionally for this work:

- CloudFront and a private S3 site bucket for the public application code;
- a Cognito user pool with one owner account and no self-registration;
- an HTTP API with one Python Lambda that checks the owner and returns
  short-lived S3 links to a published bundle in a private content bucket;
- a DynamoDB progress table when resume is added.

(Since 2026-11-18 the pool also holds logins for readers the owner invites, and
the API accepts them too; see “Let invited readers use the hosted reader,
starting with one friend”.)

The roles cannot create a CloudFront distribution or origin access control, an
HTTP API, or a Cognito user pool. The owner therefore deploys a small
administrator-owned foundation stack with those three resources once in
CloudShell, creates the owner login there (Cognito emails a temporary password),
creates USD 10 and USD 50 monthly budget alerts, and rebinds the role policies to
the new IDs with the existing role script. Every other resource belongs to the
`dense-reader-dev` stack that the builder changes through the deployment role.
This reverses the withdrawn “empty foundation” scope with the owner's approval.

Also decided for this milestone:

- **Speech allowance:** up to USD 5 of Polly for the first pass, replacing the
  USD 1 allowance; the owner will add more on request. Synthesis keeps a running
  spend ledger and refuses work beyond the allowance.
- **Document and voice:** the Hidden Messages paper (“Preventing Language Models
  From Hiding Their Reasoning”, arXiv HTML version) in Polly Neural Joanna,
  replacing Lean4 in Zira.
- **Staying signed in:** the refresh token is kept in browser storage, protected
  by a strict content security policy, and lasts 90 days; the access token stays
  in memory. This replaces the hosted design's sign-in-again-after-restart
  behavior, because signing in again breaks eyes-free use.
- **Media:** the player downloads each section track or sentence file into memory
  from a short-lived link, so a link expiring while the phone is locked cannot
  stall playback. CloudFront signed cookies are not used; the roles have no
  secret storage for their key.
- **Player code:** the first milestone reuses the spike player's plain
  JavaScript, with a small hand-written authorization-code-with-PKCE sign-in.
  TypeScript and a maintained OpenID Connect client remain the intended
  direction when the player is rebuilt.

Reasons: the lock-screen question is still the main risk, and the owner wants it
answered over the internet rather than through a local network setup.

Alternatives considered: debugging the local Wi-Fi test (declined by the owner);
building the library and resume before the phone test; CloudFront signed cookies
for media.

Consequences: the owner's CloudShell session is needed once before the API and
sign-in can be deployed. Budget alerts are delayed notifications, not a spending
cap.

Update 2026-11-15: deployed and published. The first deployment needed one role
correction, recorded under “Role updates” in [aws-builder-setup.md](aws-builder-setup.md).
The owner's first listen on the Pixel went well.

### 2026-11-15 — Prepare the Hidden Messages paper for listening

The paper is narrated with these document-level rules, held in a reviewed policy
file rather than in code:

- The author block, the reference list, and appendices that are prompt text or
  example transcripts (D–H) each get one short announcement, such as
  “References, 88 entries, skipped”, and are not narrated.
- Prose appendices (A, B, C, I, J) are announced and narrated.
- Each LaTeX expression in narrated text gets a spoken reading written by the AI
  agent preparing the document (Claude, in the working session). The reading is
  marked as AI-generated on screen, the original expression stays visible, and
  the readings are reviewed in the policy file.

Reasons: these follow the owner's answers on reference lists, appendices, and
labelled AI aids; reading LaTeX literally is unintelligible.

Alternatives considered: announcing “equation shown on screen” instead of a
reading; reading LaTeX literally; ending narration before the appendices.

Consequences: this settles who writes narration aids for this spike only; how
aids are produced in general remains open.

### 2026-11-15 — Skip a section with two quick Next presses

A second Next within two seconds of the first jumps to the start of the next
section. This amends the provisional control mapping so a long appendix can be
skipped from the lock screen.

Reasons: with the phone locked, Next moves one sentence at a time, and some
appendices run 30–60 sentences.

Alternatives considered: an on-screen skip button only; ending narration before
the appendices.

Consequences: two quick presses can no longer skip exactly two sentences. The
behavior mirrors Previous and is to be tuned through use.

### 2026-11-15 — Previous early in a sentence returns to the one that ended

Previous within the first three seconds of a sentence goes to the preceding
sentence instead of restarting the one that has just begun. Later in a sentence,
or after a stop at a sentence boundary, Previous still restarts the current
sentence, and a second press within two seconds still goes back one more. The
three-second window is provisional. This amends the provisional control mapping.

Reasons: in the first hosted listen, the owner often pressed Previous to hear the
sentence that had just ended, but the next sentence had already begun, so
Previous restarted the new sentence instead, sometimes several times.

Alternatives considered: keeping the literal restart behavior, which is the
standard media-player convention.

Consequences: restarting a sentence during its first three seconds needs the
on-screen Replay button, which was made larger at the same time.

### 2026-11-15 — Keep reading position and notes in DynamoDB

After the first hosted listen, the owner asked to leave notes on sentences and
chose:

- **One notes feature.** Each note is marked *Research* (about the document) or
  *Feedback* (about this app), written in the same way and exported separately.
- **A Note button** for the current sentence, plus a long press on a sentence on a
  touchscreen as a shortcut. The phone keyboard's microphone handles dictation.
  No separate “mark now, write later” action.
- **Storage in AWS.** Notes and the reading position share one on-demand DynamoDB
  table, `dense-reader-dev-state` (renamed from the planned
  `dense-reader-dev-progress`). Each note is anchored to the document version,
  the narration unit, and the exact sentence text, so it can be found again after
  re-segmentation.
- **Position sync.** The player saves its position at sentence changes and
  pauses. Each save names the revision it replaces; when another device has saved
  since, the reader is offered that position (“Go there” or “Stay here”) rather
  than having either overwritten or chosen automatically. A browser with no saved
  position starts where the other device left off.
- **Export.** `export-notes` writes notes as Markdown, by default feedback notes,
  into the ignored `runs/notes/`, for agents to act on.

Reasons: DynamoDB stores small per-document records for cents a month, supports
the conditional writes that cross-device saves need, and needs no servers or
private networking. The hosted design had already planned it for resume.

Alternatives considered: RDS (an always-on database with a monthly minimum of
roughly USD 12–15 and private networking for Lambda, or a paused serverless
version that takes seconds to wake); S3 objects (clumsy for small edits and
conflicting saves); two separate note features; a quick mark to annotate later.

Consequences: the API role gains Query and DeleteItem on the table, the builder
gains read-only access for export, and the foundation API accepts `POST`,
`PATCH`, and `DELETE` from the reader. These are applied by rerunning the
foundation script. Notes are private reading state, like the position.

(Since 2026-11-18 positions and notes are kept per reader, under
`USER#<sub>#DOC#<id>`, and exported feedback says which reader wrote it; see “Let
invited readers use the hosted reader, starting with one friend”.)

### 2026-11-17 — Make speed and pauses continuous settings

The owner asked for fine-grained control of timing, finding dropdowns too coarse.
The player's settings row becomes a collapsible timing panel with three sliders,
each with − and + buttons for single steps:

- **Speed:** 0.5× to 2.5× in steps of 0.05, applied while dragging. Chrome changes
  speed by time-stretching with the pitch preserved (WSOLA, an overlap-and-add
  method) rather than by resampling, so no aliasing is introduced; very slow or
  fast speech can warble slightly. The 2026-12-04 decision centers 1× on this slider.
- **Pause between sentences:** 0 to 3 seconds in steps of 0.05, default 0.5 (the
  silence format B already had). Polly leaves about 0.1 seconds of silence at each
  end of a clip, so the gap between words is the setting plus about 0.2 seconds.
- **Pause after tables:** 0 to 30 seconds in steps of 0.5, default 6, replacing
  the 2, 6, or 10 second choice.

Pauses are measured in real seconds, so changing the speed does not change them.
The settings belong to the device, not to a document, and are not synchronized.

Pauses stay real silence in the audio. The player plays a pause's silence more
slowly (down to 1/16 speed) to lengthen it, or skips the rest to shorten it,
re-measuring elapsed time as it goes, and plays the last moment at speech speed so
the next sentence never starts slowed. The audio element keeps playing throughout,
which is what kept the lock-screen controls in the first listen. Format B uses the
track variant with the longest baked table gap (10 seconds); format A now plays a
silent file after every sentence, so both formats pause alike, at the cost of one
more file switch per sentence in format A.

Reasons: the owner's request; and silence that is already in the audio needs no
regenerated audio, no extra downloads, and no timer that a locked phone may delay.

Alternatives considered: dropdowns with more steps; synthesizing speech at other
rates with Polly (paid, and not continuous); waiting on a timer with the audio
paused (unreliable when locked, and it shows Play on the lock screen); rebuilding
tracks with longer baked silence (larger downloads); scheduling audio with the Web
Audio API (no lock-screen controls).

Consequences: no audio is regenerated or republished. The 2- and 6-second track
variants are no longer played. Whether stretched silence behaves on the locked
phone is untested and is added to the phone test.

### 2026-11-17 — Queue sources from the reader and process them on the owner's computer

The owner asked to queue new sources for processing and chose:

- **Processing on the owner's computer.** The reader's library page takes a link
  and stores it in a queue in AWS. `dense-reader process-queue`, run on the
  computer, takes the oldest waiting source, prepares and voices it, and publishes
  it. Nothing runs while the computer is off.
- **Sources:** arXiv links (the HTML version when arXiv has one, else the PDF),
  other web pages, and PDF links. PDF uploads from the phone are not included.
- **Spending:** automatic under a cap. A source whose Polly estimate is above the
  per-document cap (USD 2 by default) waits for the owner's approval in the
  reader; approval raises the cap to that estimate. Every run stays within the
  owner's Polly allowance in the spend ledger (USD 5 so far); a source that would
  pass it fails with a message until the allowance is raised.
- **No review step:** a processed document appears in the library at once.
  Skipped sections and AI-written readings are labelled as before, and Feedback
  notes report problems.
- **Narration policy by Claude.** The policy that was written in a working
  session for the Hidden Messages paper (sections to skip, readings for LaTeX) is
  now written for each queued source by Claude Sonnet, through the Claude Code
  command line with no tools and a fixed answer schema. It sees only the
  document's headings and expressions. Readings containing LaTeX and skips naming
  unknown headings are discarded; missing readings are requested once more.
  Policies are saved with the run but not reviewed by a person.

Queue items live in the reading-state table under the partition `QUEUE`. The
reader can add, list, remove, approve, and retry them through four new API
routes. Each source moves through *queued*, *processing*, and then *published*,
*failed*, or *needs approval*; the computer records each step's progress, so the
reader shows it.

Reasons: the owner's answers; and the computer already has the capture tools
(including a browser and PDF conversion), the Polly spend ledger, and the
publishing role, so no cloud workers, containers, or stored API keys are needed.
A trial on the Hidden Messages source took 10 seconds and reported USD 0.05 of
Claude use. Claude wrote all 33 readings and skipped the same material as the
reviewed policy, grouping appendices D–G under one announcement.

Alternatives considered: processing fully in AWS (needs a Claude API key in AWS,
a worker able to run a browser and PDF conversion, and more roles); asking before
every document; holding documents for review; PDF uploads.

Consequences: the builder role gains `PutItem` on the state table, limited to the
`QUEUE` partition, applied by rerunning the foundation script; the foundation's
cross-origin settings already allow the methods. Running the queue automatically
(for example, as a Windows scheduled task) is a later step that needs the owner's
agreement; until then the owner or an agent runs the command. Claude's reported
cost depends on the owner's Claude plan. This narrows “Host locally prepared
documents with private cross-device resume”, which deferred import from the
phone.

(Narrowed on 2026-11-18 by “Let invited readers use the hosted reader, starting
with one friend”: each reader sees only their own queue, invited readers have
their own limits, only the owner approves, a source another reader already has
is shared instead of prepared again, and the overall Polly allowance is USD 10.)

(Narrowed on 2026-12-08 by “Move the processing queue into AWS, with GPT-6 Luna
writing narration policies”: processing moves into AWS in stages, and OpenAI's
GPT-6 Luna through Amazon Bedrock replaces Claude Sonnet for the narration
policy.)

Update 2026-11-18: the first source queued from the phone, arXiv 2410.03768
(“Hidden in Plain Text”), was captured from arXiv's HTML version and published as
`arxiv-2410-03768`: 548 of 690 units narrated, about 56 minutes, USD 0.91 of
Polly. Claude's policy (reported USD 0.07) read all 67 expressions and skipped the
references, the prompt appendices B.3–B.4, and the transcript appendix E. Only one
of about fifteen figures reached the page: the paper embeds most figures as SVG
`<object>` elements, which extraction did not handle. Fixed the same day: such
objects are rewritten as images before extraction (carrying a marker past
trafilatura's raster-only image check), SVG files are copied only when they hold
no scripts or event handlers, and bundles serve them as `image/svg+xml`, shown
only in `<img>` elements. The paper was re-extracted from its saved capture and
republished with all 20 figures; its 548 sentences were unchanged, so no speech
was regenerated.

Update 2026-12-08: each queue claim now carries a unique token, and progress
writes renew the two-hour stale-claim clock and require that token. A superseded
worker cannot save results after takeover. An external request already in flight
may still finish; the cloud-worker proposal lists what this leaves open when a
cloud worker runs alongside the computer.

### 2026-11-18 — Keep LaTeX conversion leftovers on screen but unread

The first queued paper began by reading “listing[Listing][List of Listings]”
aloud: arXiv's LaTeX-to-HTML converter could not run `\DeclareCaptionType`, marked
the command as an error, and left its arguments as a paragraph. The owner asked for
such leftovers to be filtered out of narration.

Narration preparation now treats a paragraph, heading, or list item that is only
an optional bare word followed by bracketed groups (at most 200 characters) as a
conversion leftover. It stays on screen, collapsed as “Conversion leftover, not
read”, and is not narrated; the preparation report counts them.

Reasons: the text is a converter artifact, not content, but the source-fidelity
principle asks that omitted material stay visible rather than be dropped.

Alternatives considered: removing the converter's error elements and their
arguments during extraction (silent, and the arguments are not marked in the
page); leaving them to each document's policy (Claude never sees paragraph text).

Consequences: a paragraph that is genuinely only such a token, like “[1]”, is
also left unread; it remains visible. Inline leftovers inside a sentence are not
handled; none have been seen yet.

### 2026-11-18 — Let invited readers use the hosted reader, starting with one friend

A friend of the owner, called R1 in exported notes, offered to try the reader and
give feedback. The hosted reader therefore serves the owner plus readers the owner
invites. No reading feature changes. The owner chose:

- **Invitation only.** The owner adds each reader in an administrator session;
  there is still no self-registration. The API accepts the owner and a configured
  list of reader accounts, and refuses everyone else.
- **Separate libraries.** Each reader sees the documents they queued. The owner
  also sees documents published without the queue. Positions and notes belong to
  the reader who made them. Libraries are separate to keep each one uncluttered,
  not to keep reading lists secret; a way to discover what others are reading may
  come later.
- **One copy of each source.** When a reader queues a source another reader
  already has (the same arXiv paper, in any version, or the same address), it joins
  their library at once, without being prepared or paid for again.
- **Spending.** A reader other than the owner has a USD 2 per-document limit, a
  USD 5 total counted from the estimates of their published sources, and at most
  three sources waiting at once. A source above either limit waits for the owner's
  approval, which only the owner gives, from the computer. The owner's own limits
  are unchanged, and the overall Polly allowance rises from USD 5 to USD 10.
- **Feedback and privacy.** Exported feedback notes say which reader wrote them.
  Another reader's research notes are exported only when that reader is named. The
  owner tells each reader that the owner can see the links they queue and their
  notes, that agents working on the app read feedback notes, and that their
  documents go to AWS, Polly, and Claude.
- **Queued addresses stay public.** The API refuses numeric addresses and
  local-network names. The queue worker refuses to fetch anything on a private,
  loopback, or link-local network, checking every redirect of its own downloads,
  including figures, and stops downloads above 100 MB. The follow-up below
  records the restriction on live browser rendering.

Reasons: someone other than the owner using the reader is the quickest source of
outside feedback. Until now only the owner chose what the computer fetched; a
second reader makes that a boundary, since a page could otherwise make the
computer fetch a home-network address and publish the result.

Alternatives considered: one library both readers see; a list of readers in each
catalog entry (any republish would have dropped it); a per-reader allowance kept
in the Polly spend ledger (its entries do not record readers, and synthesis checks
the whole ledger); running the queue on a schedule now (deferred until a first
source from the friend has been processed by hand).

Consequences: positions and notes move to partitions keyed by reader and
document (`USER#<sub>#DOC#<id>`); an administrator copies the owner's existing
items there once and leaves the originals. Queue items record who submitted them;
older items without that are the owner's. Adding a source already in your own
library now says so instead of preparing it again. The builder and runtime role
policies do not change, but the friend's login needs the administrator's
CloudShell session, as the owner's did. The initial browser and DNS redirect
limitations were addressed in the 2026-11-18 follow-up below. Positions
and notes find their sentence again only by exact text, so republishing a document
another reader is in the middle of can lose their place; avoid it during the
trial. Only the owner's Pixel with Chrome has been tested, and the friend's phone
is not yet known. This narrows “Build for one English-speaking reader, eyes-free
first”.

#### 2026-11-18 follow-up after the two-reader review

Queued downloads connect directly to a verified public address at each hop and
keep the source hostname for HTTPS verification. If static extraction needs a
live browser, the worker stops and asks the owner for manual review. Owner-run
local imports still support browser rendering.

A catalog entry now records its source URL. Existing bundles supply that URL
for older entries, including papers published by hand. New queued publications
also record their originating item. New submissions and retries share one
atomic waiting limit. Polly ledger entries identify the paying queue item, so a
retry can reuse audio and retain the reader's cost. Approvals retain the full
estimate. The browser keeps each reader's position and last document separately.

At migration cutover the deploy command verifies each legacy note and position.
It records a digest of the verified legacy partition in the queue partition,
where the builder already has write access. Later deployments use that receipt
so deleting a migrated note is permanent. The originals remain for rollback.

Deployment on 2026-11-18 passed the migration check and updated the API in
place with one invited account configured. After CloudFront refreshed, all six
site files matched the build from commit `91b815a`. A fresh browser reached
the Cognito sign-in form, and unsigned library and queue requests returned 401.

(Narrowed on 2026-12-08 by “Move the processing queue into AWS, with GPT-6 Luna
writing narration policies”: the owner approves any reader's source in the
reader as well as from the computer, and before an invited reader's sources are
processed with GPT-6 Luna, the owner tells that reader their documents go to
OpenAI's model through AWS instead of to Claude.)

### 2026-12-04 — Center normal speed on the playback slider

The owner usually slows papers down. Give the slower and faster settings equal
space on the track, with 0.5× at the left, 1× in the middle, and 2.5× at the
right. Each half is linear. Dragging, arrow keys, and the − and + buttons select
rates in 0.05× increments. The device stores the selected playback rate.

### 2026-12-07 — Publish the repository and accept outside contributions

The GitHub repository `vox-moderata` becomes public under the MIT license, and
people other than the owner may contribute changes. The product, its audience,
and its non-goals do not change.

- **What is public.** Source code, tests, documentation, this decision log, the
  research notes, and the infrastructure code: stack definitions, IAM policy
  shapes, and the setup and deployment scripts.
- **What stays private.** Credentials, the AWS account ID, resource IDs and stack
  outputs, the live site and sign-in addresses, and anything that identifies a
  reader stay in ignored files on the owner's computer (`.aws/`), as before. Docs
  and tests use placeholder IDs and generic reader labels such as `R1`.
- **Who deploys.** Deployment still runs only from the owner's computer with the
  builder role, so nothing merged reaches AWS until the owner deploys it.
  Contributors other than the owner propose changes as pull requests, which the
  owner reviews and merges.

Reasons: the owner wants the work visible and credited, and an outside
contributor has offered to help. The repository already kept credentials and
deployment settings out of version control, so publishing it exposes nothing
needed to operate or pay for the hosted reader. MIT keeps the copyright notice
with every copy and suits the dependencies, which are all permissively
licensed; under GitHub's terms, contributions are made under the same license.

Alternatives considered: a public application repository with a separate private
infrastructure repository (the infrastructure code holds no secrets and changes
routinely span both, so a split adds coordination without protecting anything);
keeping the repository private and adding collaborators (no public credit);
Apache-2.0 (its patent grant and explicit contribution terms are not needed
here); AGPL-3.0 (it would discourage reuse to prevent closed hosted copies, which
is not a concern).

Consequences: contributors need no AWS access; deployment and paid Polly tests
remain the owner's. Any future automated deployment from GitHub must restrict
the AWS role's trust policy to this repository's `main` branch and must not
expose secrets to workflows run for pull requests from forks. The repository's
privacy rule now covers any detail that identifies a reader, not only email
addresses.

### 2026-12-08 — Move the processing queue into AWS, with GPT-6 Luna writing narration policies

The owner accepted the proposal in
[`queue-without-the-computer.md`](queue-without-the-computer.md) and chose:

- **The queue moves into AWS in stages.** Stage 1 moves the spend ledger into
  the state table, lets the owner approve any reader's source in the reader, and
  switches the narration policy to the new model, while the computer still runs
  the worker. Stage 2 adds a second Lambda function that processes web pages and
  arXiv HTML papers whether or not the computer is on. Stage 3, PDF conversion
  in the cloud, is planned rather than waiting for PDFs to become common; it
  starts by measuring Docling's time and memory on a Linux CPU, which decides
  between a Lambda container image and Fargate. Until a stage is deployed, the
  computer keeps doing that part.
- **GPT-6 Luna through Amazon Bedrock writes narration policies.** OpenAI's
  GPT-6 Luna, called through Bedrock's Converse API with the caller's IAM role,
  replaces Claude Sonnet and the `claude` command; no API key is stored. The
  model sees what Claude saw: the title, the headings with the opening words
  under each, and the LaTeX expressions. Whether a cheaper model is good enough
  is later evaluation work.
- **US cross-Region inference is accepted.** Requests use the US inference
  profile, so a request from `us-west-2` may be served in `us-east-1` or
  `us-east-2`.
- **The AI step's cost is recorded and limited.** Each model request is recorded
  in the spend ledger with its cost and counts against the same allowance and
  per-document limits as speech.
- **A five-minute schedule starts the cloud worker.** Each pass keeps taking
  waiting sources while enough of Lambda's 15 minutes remain, so sources queued
  together do not each wait for the next pass.
- **Working files are kept for 180 days to start.** The cloud worker's captures,
  policies, prepared documents, and audio go under a private `work/` prefix in
  the content bucket and expire after 180 days.

Reasons: the owner wants queued sources prepared while the computer is off, and
the measured HTML runs fit within Lambda's 15 minutes. The narration policy does
not depend on a particular model, and the owner's experience favours GPT-6 Luna
for it. Bedrock keeps the model's cost on the AWS bill and its access in IAM
roles, and at the model card's prices a policy costs under one cent. Planning
stage 3 now removes the last routine reason a queued source waits for the
computer.

Alternatives considered: a Windows scheduled task on the computer, GitHub
Actions (a public repository's workflow logs would expose queued links), Fargate
for every source, an always-on server, and a stored API key, all described in the
proposal; Claude through Bedrock (the owner prefers GPT-6 Luna for this step);
leaving PDFs to the computer until they prove common; and starting the worker at
once, either from a table stream (every change to the table, including reading
positions, would pass through the stream) or from the API when a source is
queued (it needs a schedule as well, to retry runs that stopped). Starting from
the API can still be added later on top of the schedule.

Consequences:

- An administrator, in CloudShell, gives the builder role `bedrock:InvokeModel`
  for the GPT-6 Luna profile and accepts the model's Marketplace terms if Bedrock
  asks. Before stage 2 come the worker role and the deployment role's right to
  pass it and manage the second function and its schedule; before stage 3, an
  image repository and an image build.
- Before an invited reader's sources go to GPT-6 Luna, the owner checks
  Bedrock's terms for whether OpenAI receives or keeps request content, and
  tells that reader.
- The README, the glossary's *Processing queue*, *Queue worker*, and *Document
  policy* entries, and [`aws-builder-role.md`](aws-builder-role.md) change as
  each stage lands, since they describe what runs today.
- This narrows “Queue sources from the reader and process them on the owner's
  computer” (2026-11-17) and “Let invited readers use the hosted reader,
  starting with one friend” (2026-11-18), and settles the Open item on when to
  run the processing queue on a schedule.

Update 2026-12-08: stage 1's first two steps are built. The spend ledger is in
the state table, and the ledger file's 977 entries (USD 1.947632) were imported
with a USD 10 allowance; each request is now charged before it is made instead
of reserving a document's estimate. Owner approval of any reader's source in the
reader takes effect once the API and site are deployed.

Update 2026-12-28: the GPT-6 Luna adapter, the cloud worker and its package, the
stack's worker and schedule, and the role changes are built and tested. The owner
applied the role changes that day; the worker is not deployed. “Turning it on” in the
proposal lists the steps. Claude still writes policies by default until a paid trial
of GPT-6 Luna has been compared with a saved policy. The worker is off unless the
hosting settings turn it on, and starts with the owner's sources only, so an invited
reader's document cannot reach GPT-6 Luna through it before the owner has checked the
terms and told them. The first two PDFs were queued that day, half of all sources so
far, which raises the priority of stage 3. The account's first call to GPT-6 Luna
accepts OpenAI's licence, so the owner makes it, as administrator, before the trial.

Update 2026-12-28, later: the owner accepted the licence and GPT-6 Luna passed its
trial on a published arXiv paper, at USD 0.002 a request (results in the proposal). It
is ready for the cloud worker. `process-queue` on the computer keeps Claude as its
default until invited readers have been told of the change.

Update 2026-12-28, deployed: the owner chose to deploy the worker running, for the
owner's sources only. The API and site were updated with it, so owner approval in the
reader is live. The first scheduled run found an empty queue and finished without
errors; the acceptance checks, with the computer off, are still to do.

## Open

- Product name (the GitHub repository is named `vox-moderata`; whether that is
  the product name is undecided)
- Implementation language and framework for the local pipeline
- Extraction, OCR, and speech providers
- Whether and when Polly Joanna warrants comparison with a second cloud voice
- Exact intermediate document and narration-plan schema
- Whether local files join URL import before the hosted-web milestone
- Timing and discoverability details for the provisional control mapping
- Hosted implementation choices, remaining generated-ID policy bindings, and
  end-to-end deployment validation (initial role policies are installed)
- Per-run deployment/speech allowances and per-document speech ceiling within
  the initial USD 50/month planning target (the queue defaults to USD 2 per
  document within the Polly allowance, 2026-11-17; the allowance is USD 10, and
  invited readers have USD 2 per document and USD 5 in total, since 2026-11-18)
- Storage and synchronization mechanisms, including conflict handling
  (settled provisionally on 2026-11-15; kept per reader since 2026-11-18)
- Whether quotations normally use subtle semantic/prosody cues or explicit
  “quote/end quote” cues
- Detailed narration policies for equations, code, and figure references
- When deferred annotation and comprehension features should be reconsidered
- Whether later cloud audio generation works on whole documents or just ahead of
  the reading position; the first hosted slice uses locally prepared audio
- Eyes-free handling of inspection content: how long the table pause lasts
  (a continuous setting since 2026-11-17, default 6 seconds; the preferred
  length is not yet known) and what the announcement says
- Which AI model produces narration aids, when it runs, and how its output is
  reviewed (settled for the Hidden Messages spike; queued documents use Claude
  Sonnet without review, provisionally, since 2026-11-17, and move to GPT-6 Luna
  through Amazon Bedrock under the 2026-12-08 decision; whether a cheaper model
  is good enough awaits evaluation)
- Whether blocks and prepared narration share one disposition field (see
  [`glossary.md`](glossary.md))
