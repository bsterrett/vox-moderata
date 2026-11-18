# Phone lock-screen test — protocol, 2026-11-14 (hosted from 2026-11-15)

## Purpose

Find out whether Chrome on the owner's Pixel can deliver sentence-by-sentence
listening with the phone locked. The decision log entries “Test lock-screen
listening on the phone before hosting” and “Start the hosted version with the
phone test” record why.

The results choose:

- audio format A (one file per sentence) or B (one track per section);
- the table pause length (a continuous setting since 2026-11-17, at first 2, 6, or
  10 seconds);
- whether the provisional control mapping, including the two-press section
  skip, holds on the lock screen.

They also give early evidence on whether the web player is enough or native
Android is needed.

## What is being tested

- **Where:** the private hosted reader. Its address is in the ignored
  `.aws/dense-reader-hosting.json` (`DistributionDomainName`). Sign-in uses the
  owner login created by the foundation setup; Cognito emailed a temporary
  password, which is replaced at the first sign-in. The reader stays signed in
  for 90 days.
- **Document:** the Hidden Messages paper (“Preventing Language Models From
  Hiding Their Reasoning”, arXiv HTML), prepared for listening and voiced in Polly
  Neural Joanna:
  - 266 narrated units in 38 sections, about 40 minutes; 75 units are under
    5 seconds long, the length Chrome reportedly skips for its media
    notification, which is the main risk for format A;
  - the reference list and appendices D–H are each announced once and skipped,
    and stay readable on screen;
  - two tables are announced and followed by the table gap: unit 153 (section
    5.1) and unit 250 (Appendix C);
  - LaTeX is read through AI-written readings, labelled on screen.
- **Format A:** one file per sentence. A table gap plays a silent file of the
  chosen length. (Since 2026-11-17 every pause plays a silent file, slowed or cut
  short to the chosen length.)
- **Format B:** one track per section with half a second of silence between
  sentences; the table gap is baked into its own variant of the affected track.
  (Since 2026-11-17 the player uses the 10-second variant and slows or cuts short
  the silence to the reader's pause settings.)
  The player turns the playhead position into sentence boundaries. In
  stop-after-sentence mode it pauses inside the silence; a local check measured
  stops 65–195 ms after speech ended.
- **Media:** the player downloads the current and next files into memory from
  short-lived links, so a link expiring while the phone is locked cannot stall
  playback. If audio still fails to load, it fetches fresh links and reloads the
  sentence.
- **Lock screen:**
  - play/pause, previous, and next follow the provisional control mapping;
  - Previous in the first three seconds of a sentence goes back to the
    preceding one (added after the first listen);
  - two Next presses within two seconds skip to the next section;
  - the track title is the current sentence;
  - the subtitle shows the position, mode, and format, for example
    “153 / 266 · Continuous · B”;
  - when a figure or table is active, it is the artwork.
- **Screen:** a large one-tap mode switch, audio-format and table-gap choices
  (since 2026-11-17 a timing panel with speed and pause sliders), and
  the active passage scrolled into view on unlock. The player opens in the last
  mode used; on first use it starts in stop-after-each-sentence mode.

## Checklist

Do each check with the screen locked unless it says otherwise. Format B is the
main candidate, so test it first; repeat the checks marked A/B with format A.

| # | Check | B | A |
| --- | --- | --- | --- |
| 1 | Lock-screen controls appear after starting playback and are still there 1 minute later. | | |
| 2 | Continuous mode, 20 sentences in a row: any stalls? Count noticeable gaps and clipped words. | | |
| 3 | Stop-after-sentence mode: lock-screen Play moves on after the phone sat stopped for 10 seconds, 2 minutes, 10 minutes, and 30 minutes. Note when the controls disappear, if they do. | | |
| 4 | Previous once restarts the sentence; twice quickly goes back one sentence. Next moves on; twice quickly skips to the next section. | | — |
| 5 | Continuous mode through the table at unit 153 (section 5.1): what pause after tables feels right? Pausing during the gap stops there, and Play then moves on. | | — |
| 6 | Unlock during or after the table: the table and the active passage are on screen. | | — |
| 7 | Optional: headset play/pause works; a figure shows as lock-screen artwork. | | |
| 8 | Unlocked: ✎ Note adds a note to the current sentence, and a long press on another sentence opens the editor for that one. Dictate one note with the keyboard microphone. Reload: the notes are still there. | | — |
| 9 | Stop on the phone, open the reader on the desktop: it starts at the phone's sentence. Move on a few sentences there, then return to the phone: it offers “Go there” or “Stay here”. | | — |
| 10 | Locked, continuous mode: with the pause between sentences at 2 s and then at 0 s, pauses sound right, the next sentence never starts slowed, and the lock-screen controls stay. At 0.75× and 1.75×, any warble or clipped consonants? | | |

For check 3, stop-after-sentence mode in format A leaves the audio “ended” after
each sentence, while format B leaves it paused partway through a track. If
Chrome drops the controls only in A, that difference is the likely reason.

## Deployment checks (2026-11-15)

From outside AWS, before the owner's first sign-in:

- the site loads over HTTPS with security headers, and plain HTTP redirects;
- the site and content buckets refuse direct reads and listing, including the
  catalog, bundle manifest, and player data;
- the API answers 401 without a token or with an invalid one, and allows
  cross-origin calls only from the reader's own address;
- a signed content link works and allows the reader's address;
- the sign-in page answers for the reader's client, and the live page offers
  sign-in with no script or security-policy errors.

Not yet verified: the API with a real owner token, and anything on the phone.

After notes and resume were deployed (same day, after the owner reran the
foundation script): the API allows `PUT`, `POST`, `PATCH`, and `DELETE` only from
the reader's address; all eight routes answer 401 without a token or with a
forged one; the live page carries the Note button, the resume banner, and a
security policy that allows the API; and the builder's export read the new,
empty table. Not yet verified: saving a note or a position with the owner's
sign-in.

## Earlier local attempt

On 2026-11-15 the Pixel could not load the Lean4 test player from the owner's
computer over home Wi-Fi:

- The computer's wired connection uses the Windows *Public* network type, which
  blocks incoming connections without a matching firewall rule.
- The rule Windows created when access was allowed names Python's real folder
  (`cpython-3.12.13-…`), but `uv` starts Python through a folder link
  (`cpython-3.12-…`), so the rule never matched. Starting the server through the
  real folder did not help either; the remaining cause, probably the router or
  the phone's network, was not investigated.

The owner chose not to spend more time on a local test, since the spike is meant
to run over the internet. `serve` remains useful for checks on the computer.

## Results

### First listen, 2026-11-15

The owner listened on the Pixel, exploring features rather than following the
checklist, and reported that the test went very well. Feedback:

- **Notes:** the owner wants to leave a note on a specific sentence, sometimes as
  feedback on this app and sometimes as research notes on the document. Done:
  one notes feature with each note marked Research or Feedback, opened with a
  Note button or a long press, stored with the reading position in DynamoDB
  (decision “Keep reading position and notes in DynamoDB”); checks 8 and 9.
- **Replay:** the on-screen replay control should be bigger. Done: it is now a
  labelled button the size of Play.
- **Previous:** pressing Previous just after a new sentence began restarted the
  new sentence, when the owner wanted the one that had just ended. Done: Previous
  in a sentence's first three seconds now goes back (decision 2026-11-15; the
  window is provisional).
- **AI readings:** the note under a sentence read “AI-generated reading: Q · A”
  while the sentence showed `\(Q\)` and `\(A\)`. Done: notation is shown without
  LaTeX delimiters, and the note lists only readings that differ from the
  notation, each beside its expression.

A separate review of the hosted player found, and this round fixed: audio
recovery no longer starts playback the reader had paused; after a failed
recovery, Play retries, and an error that persists stops after one automatic
retry; full-size figures open inside the page from the already-loaded image, so
no signed link can expire; and the docs now agree on what is deployed.

The owner listened to format B. Not yet tried: long stops with the screen
locked (check 3) and the table gap (check 5), which the first listen did not
reach.

### Further phone listening, 2026-11-16

More listening on the phone went well, and the larger Replay button is right.
Switching between the phone and the computer (check 9) is not yet tried. The
owner asked for continuous speed and pause controls, built on 2026-11-17 (check
10), and for a queue of new sources to process.
