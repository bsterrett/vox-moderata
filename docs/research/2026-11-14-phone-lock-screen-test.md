# Phone lock-screen test (Phase 0) — protocol, 2026-11-14

## Purpose

Find out whether Chrome on the owner's Pixel can deliver sentence-by-sentence
listening with the phone locked, before any hosting work. The decision log entry
“Test lock-screen listening on the phone before hosting” records why. No AWS
service is used and nothing is spent.

The results choose:

- audio format A (one file per sentence) or B (one track per section);
- the table gap length (2, 6, or 10 seconds);
- whether the provisional control mapping holds on the lock screen.

They also give early evidence on whether the web player is enough or native
Android is needed.

## What was built

- **Document:** Lean4, re-fetched on 2026-11-14. It has 170 narration units in 9
  sections, about 20 minutes of free Zira audio, and one table announcement. 73
  units are under 5 seconds long; Chrome is reported to skip its media
  notification for media that short, which is the main risk for format A.
- **Format A:** the existing sentence files. A table gap plays a silent file of
  the chosen length.
- **Format B:** ten section tracks (`audio/sections/`). Sentences are separated by
  half a second of silence, and the table announcement is followed by the chosen
  gap, baked into its own variant of that track. The player turns the playhead
  position into sentence boundaries. In stop-after-sentence mode it pauses inside
  the silence; a local check measured stops 65–195 ms after speech ended.
- **Lock screen:**
  - play/pause, previous, and next follow the provisional control mapping;
  - the track title is the current sentence;
  - the subtitle shows the position, mode, and format, for example
    “132 / 170 · Continuous · B”;
  - when a screenshot or table is active, it is the artwork.
- **Screen:** a large one-tap mode switch, audio-format and table-gap choices, and
  the active passage scrolled into view on unlock. Neither mode is the default;
  the player opens in the last mode used.

## Setup

1. On the computer, from the project folder, start the server (see the
   README for the environment variables):

   ```powershell
   uv run dense-reader serve --run-dir 'runs\critical-look-at-lean4'
   ```

   It prints one or more `http://…:8765/player.html` addresses, the likely home
   network address (usually `192.168.…`) first; another may belong to a virtual
   adapter such as WSL's. The first time, Windows asks whether Python may accept
   network connections. Allow it for **private networks only**. The server
   refuses requests from outside the home network, shows no folder listings, and
   stops with Ctrl+C.
2. On the Pixel, connected to the same router's Wi-Fi (the computer may be on a
   cable), open that address in Chrome. Tap Play once; Chrome needs one tap
   before it will play sound. If the page does not load and a VPN is connected on
   the computer, allow local-network access in the VPN app or disconnect it for
   the test.
3. If no lock-screen controls appear at all in either format, the plain-HTTP
   address may be the cause. In Chrome on the phone, open
   `chrome://flags/#unsafely-treat-insecure-origin-as-secure`, add the
   `http://192.168.…:8765` address, enable the flag, and relaunch Chrome.

## Checklist

Do each check with the screen locked unless it says otherwise. Format B is the
main candidate, so test it first; repeat the checks marked A/B with format A.

| # | Check | B | A |
| --- | --- | --- | --- |
| 1 | Lock-screen controls appear after starting playback and are still there 1 minute later. | | |
| 2 | Continuous mode, 20 sentences in a row: any stalls? Count noticeable gaps and clipped words. | | |
| 3 | Stop-after-sentence mode: lock-screen Play moves on after the phone sat stopped for 10 seconds, 2 minutes, 10 minutes, and 30 minutes. Note when the controls disappear, if they do. | | |
| 4 | Previous once restarts the sentence; twice quickly goes back one sentence. Next moves on. | | — |
| 5 | Continuous mode through the table (unit 132, section “Using Lean4 safely”): which gap length is right? Pausing during the gap stops there, and Play then moves on. | | — |
| 6 | Unlock during or after the table: the table and the active passage are on screen. | | — |
| 7 | Optional: headset play/pause works; the table image shows as lock-screen artwork. | | |

For check 3, stop-after-sentence mode in format A leaves the audio “ended” after
each sentence, while format B leaves it paused partway through a track. If
Chrome drops the controls only in A, that difference is the likely reason.

## Results

Not run. On 2026-11-15 the Pixel could not load the page from the computer.

- The computer's wired connection uses the Windows *Public* network type, which
  blocks incoming connections without a matching firewall rule.
- The rule Windows created when access was allowed names Python's real folder
  (`cpython-3.12.13-…`), but `uv` starts Python through a folder link
  (`cpython-3.12-…`), so the rule never matched. Starting the server through the
  real folder did not help either; the remaining cause, probably the router or
  the phone's network, was not investigated.

The owner chose not to spend more time on a local test, since the spike is meant
to run over the internet. The checklist above moves to the first hosted version.
The player, both audio formats, and the section tracks carry over unchanged;
`serve` remains useful for checks on the computer itself.
