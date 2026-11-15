from __future__ import annotations

import html
import json
from pathlib import Path

from .models import SpikeDocument


def _json_for_script(value: object) -> str:
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def write_player(document: SpikeDocument, manifest: dict, output_dir: Path) -> None:
    payload = {
        "title": document.title or document.slug,
        "sourceUrl": document.source_url,
        "blocks": [
            {
                "id": block.id,
                "order": block.order,
                "kind": block.kind,
                "text": block.text,
                "source": {
                    "source_kind": block.source.source_kind,
                    "source_url": block.source.source_url,
                    "locator": block.source.locator,
                    "attributes": block.source.attributes,
                },
            }
            for block in document.blocks
        ],
        "units": manifest["units"],
    }
    title = html.escape(document.title or document.slug)
    page = PLAYER_TEMPLATE.replace("__TITLE__", title).replace(
        "__PLAYER_DATA__", _json_for_script(payload)
    )
    (output_dir / "player.html").write_text(page, encoding="utf-8")


PLAYER_TEMPLATE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>__TITLE__ — local reader</title>
<style>
:root { color-scheme: light dark; font-family: system-ui, sans-serif; }
* { box-sizing: border-box; }
body { margin: 0; background: #f1eee8; color: #222; }
main { max-width: 52rem; margin: auto; padding: 1rem 1rem 11rem; }
h1 { font: 700 clamp(1.5rem, 5vw, 2.5rem)/1.12 Georgia, serif; }
.source { color: #4c5e57; }
.passage { font: 1.2rem/1.65 Georgia, serif; padding: .7rem .85rem; border-radius: .65rem; scroll-margin-block: 7rem 13rem; }
.passage.active { background: #fff4bf; box-shadow: inset .25rem 0 #a44b2a; }
.passage.heading { font-weight: 700; font-size: 1.35rem; }
.passage.generated { color: #5e5148; font-style: italic; }
.links { margin: -.25rem .85rem .75rem; color: #4c5e57; font-size: .9rem; }
.links a, .links span { display: inline-block; margin: .3rem .6rem .2rem 0; }
.reference { margin: .6rem .85rem; padding: .6rem; border: 1px solid #aaa; border-radius: .5rem; }
.reference p { margin: .5rem 0 0; font: 1rem/1.45 Georgia, serif; }
.visual { margin: 1rem 0; padding: .75rem; background: #fff; border: 2px solid transparent; border-radius: .7rem; }
.visual.active { position: sticky; top: .35rem; z-index: 2; border-color: #a44b2a; box-shadow: 0 4px 18px #0003; }
.visual img { display: block; max-width: 100%; max-height: 55vh; margin: auto; }
.visual.active img { max-height: 22vh; }
.visual figcaption { margin-top: .5rem; color: #555; font-size: .85rem; }
.dock { position: fixed; inset: auto 0 0; padding: .7rem max(.7rem, env(safe-area-inset-right)) calc(.7rem + env(safe-area-inset-bottom)) max(.7rem, env(safe-area-inset-left)); background: color-mix(in srgb, #202522 94%, transparent); color: white; box-shadow: 0 -4px 24px #0004; }
.status { max-width: 52rem; margin: 0 auto .55rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.controls, .settings { max-width: 52rem; margin: auto; display: flex; align-items: center; justify-content: center; gap: .5rem; }
button, select { min-height: 2.8rem; border: 0; border-radius: 1.4rem; padding: 0 .9rem; font: inherit; }
button { min-width: 3.2rem; font-weight: 700; }
#play { min-width: 6.2rem; background: #f4b942; color: #181818; }
.settings { margin-top: .55rem; font-size: .9rem; }
.settings label { display: flex; gap: .35rem; align-items: center; }
@media (prefers-color-scheme: dark) {
  body { background: #171a18; color: #eee; }
  .passage.active { background: #5b4b16; }
  .visual { background: #252a27; }
  .visual figcaption { color: #bbb; }
}
</style>
</head>
<body>
<main>
  <h1 id="title"></h1>
  <p><a class="source" id="source" target="_blank" rel="noreferrer">Open original source</a></p>
  <section id="passages"></section>
</main>
<div class="dock">
  <div class="status" id="status">Ready</div>
  <div class="controls">
    <button id="previous" aria-label="Previous or restart">⏮</button>
    <button id="replay" aria-label="Replay current sentence">↺</button>
    <button id="play">Play</button>
    <button id="next" aria-label="Next sentence">⏭</button>
  </div>
  <div class="settings">
    <label>Mode <select id="mode"><option value="manual">Stop each sentence</option><option value="continuous">Continuous</option></select></label>
    <label>Speed <select id="speed"><option>.75</option><option>.9</option><option selected>1</option><option>1.1</option><option>1.25</option><option>1.5</option></select>×</label>
  </div>
</div>
<audio id="audio" preload="auto"></audio>
<script id="player-data" type="application/json">__PLAYER_DATA__</script>
<script>
const data = JSON.parse(document.querySelector('#player-data').textContent);
const audio = document.querySelector('#audio');
const passages = document.querySelector('#passages');
const status = document.querySelector('#status');
const play = document.querySelector('#play');
const mode = document.querySelector('#mode');
const speed = document.querySelector('#speed');
let index = 0;
let lastPrevious = 0;
let stoppedAtBoundary = false;
let pendingAdvanceTimer = null;
const storageKey = `dense-reader-spike:${data.sourceUrl}`;
let savedState = {};
try { savedState = JSON.parse(localStorage.getItem(storageKey) || '{}'); } catch (_) {}
if (savedState.mode === 'manual' || savedState.mode === 'continuous') mode.value = savedState.mode;
if ([...speed.options].some((option) => option.value === String(savedState.speed))) {
  speed.value = String(savedState.speed);
}
const blocksById = new Map(data.blocks.map((block) => [block.id, block]));
const unitsByBlock = new Map();
for (const [unitIndex, unit] of data.units.entries()) {
  if (!unitsByBlock.has(unit.block_id)) unitsByBlock.set(unit.block_id, []);
  unitsByBlock.get(unit.block_id).push([unitIndex, unit]);
}
// Links come from untrusted pages; only follow web, mail, and same-scheme relative targets.
const allowedProtocols = new Set(['http:', 'https:', 'mailto:', location.protocol]);
function safeHref(value) {
  try {
    const parsed = new URL(String(value || ''), document.baseURI);
    return allowedProtocols.has(parsed.protocol) ? parsed.href : null;
  } catch (_) { return null; }
}
document.querySelector('#title').textContent = data.title;
const sourceHref = safeHref(data.sourceUrl);
if (sourceHref) document.querySelector('#source').href = sourceHref;
for (const [blockIndex, block] of data.blocks.entries()) {
  const attrs = block.source.attributes || {};
  if (attrs.narration_disposition === 'on_demand') {
    const details = document.createElement('details');
    details.className = 'reference';
    const summary = document.createElement('summary');
    const label = attrs.reference_kind === 'footnote'
      ? `Footnote ${attrs.reference_label || ''}`.trim()
      : 'Reference material';
    summary.textContent = attrs.reference_continuation ? `${label} (continued)` : label;
    const content = document.createElement('p');
    content.textContent = block.text;
    details.append(summary, content);
    passages.append(details);
  }
  const imagePath = attrs.local_image_path || (block.kind === 'image' ? attrs.src : null);
  if (imagePath) {
    const figure = document.createElement('figure');
    figure.className = 'visual';
    figure.dataset.imageBlock = block.id;
    if (!unitsByBlock.has(block.id)) {
      const nextNarratedBlock = data.blocks.slice(blockIndex + 1).find((candidate) => unitsByBlock.has(candidate.id));
      if (nextNarratedBlock) figure.dataset.relatedBlock = nextNarratedBlock.id;
    }
    const image = document.createElement('img');
    image.src = imagePath;
    image.alt = attrs.alt || 'Source image for the following image-derived passage';
    const imageLink = document.createElement('a');
    const imageHref = safeHref(imagePath);
    if (imageHref) imageLink.href = imageHref;
    imageLink.target = '_blank';
    imageLink.title = 'Open source image full size';
    imageLink.append(image);
    const caption = document.createElement('figcaption');
    const figureLabel = attrs.caption_text || attrs.alt || attrs.title || block.text || 'Source visual';
    caption.textContent = attrs.ocr_line_count
      ? `Image-derived text · ${attrs.ocr_line_count} OCR lines`
      : (figureLabel.length > 180 ? `${figureLabel.slice(0, 177)}…` : figureLabel);
    figure.append(imageLink, caption);
    passages.append(figure);
  }
  if (attrs.links?.length) {
    const details = document.createElement('details');
    details.className = 'links';
    const summary = document.createElement('summary');
    summary.textContent = `${attrs.links.length} link${attrs.links.length === 1 ? '' : 's'} from this passage`;
    details.append(summary);
    for (const link of attrs.links) {
      const href = safeHref(link.url);
      const anchor = document.createElement(href ? 'a' : 'span');
      anchor.textContent = link.text || link.url;
      if (href) {
        anchor.href = href;
        anchor.target = '_blank';
        anchor.rel = 'noreferrer';
      } else {
        anchor.title = `Link not opened from the player: ${link.url}`;
      }
      details.append(anchor);
    }
    passages.append(details);
  }
  for (const [unitIndex, unit] of unitsByBlock.get(block.id) || []) {
    const p = document.createElement(unit.kind === 'heading' ? 'h2' : 'p');
    p.className = `passage ${unit.kind === 'heading' ? 'heading' : ''} ${unit.source.source_kind === 'generated' ? 'generated' : ''}`;
    p.dataset.index = unitIndex;
    p.textContent = unit.text;
    p.addEventListener('click', () => select(unitIndex, false));
    passages.append(p);
  }
}
function showVisual(unit, block) {
  document.querySelectorAll('.visual').forEach((figure) => {
    figure.classList.toggle(
      'active',
      figure.dataset.imageBlock === block.id || figure.dataset.relatedBlock === block.id
    );
  });
}
function saveState() {
  try {
    localStorage.setItem(storageKey, JSON.stringify({ index, mode: mode.value, speed: speed.value }));
  } catch (_) {}
}
function cancelPendingAdvance() {
  if (pendingAdvanceTimer !== null) {
    clearTimeout(pendingAdvanceTimer);
    pendingAdvanceTimer = null;
  }
}
function select(nextIndex, autoplay) {
  cancelPendingAdvance();
  index = Math.max(0, Math.min(data.units.length - 1, nextIndex));
  const unit = data.units[index];
  const block = blocksById.get(unit.block_id);
  audio.src = unit.audio_path;
  stoppedAtBoundary = false;
  audio.playbackRate = Number(speed.value);
  document.querySelectorAll('.passage').forEach((p, i) => p.classList.toggle('active', i === index));
  const current = document.querySelector(`[data-index="${index}"]`);
  showVisual(unit, block);
  current.scrollIntoView({ behavior: 'smooth', block: 'center' });
  status.textContent = `${index + 1} / ${data.units.length} · ${unit.kind.replaceAll('_', ' ')} · ${unit.text}`;
  saveState();
  if (autoplay) startPlayback();
}
function setPlaying(playing) { play.textContent = playing ? 'Pause' : 'Play'; }
function startPlayback() {
  audio.play().catch((error) => {
    // A pause or source change that interrupts play() is expected; anything else
    // (such as a browser autoplay block) needs the reader to press Play.
    if (error && error.name === 'AbortError') return;
    setPlaying(false);
    status.textContent = `Press Play to start audio · ${data.units[index].text}`;
  });
}
play.addEventListener('click', () => {
  if (pendingAdvanceTimer !== null) {
    cancelPendingAdvance();
    stoppedAtBoundary = true;
    setPlaying(false);
    status.textContent = `Paused after ${data.units[index].text}`;
    return;
  }
  if (!audio.paused) { audio.pause(); return; }
  if (stoppedAtBoundary && index < data.units.length - 1) select(index + 1, true);
  else startPlayback();
});
document.querySelector('#replay').addEventListener('click', () => { cancelPendingAdvance(); stoppedAtBoundary = false; audio.currentTime = 0; startPlayback(); });
document.querySelector('#next').addEventListener('click', () => select(index + 1, !audio.paused));
document.querySelector('#previous').addEventListener('click', () => {
  const now = Date.now();
  const shouldMove = now - lastPrevious < 2000;
  lastPrevious = now;
  if (shouldMove) select(index - 1, true); else { stoppedAtBoundary = false; audio.currentTime = 0; startPlayback(); }
});
mode.addEventListener('change', () => {
  if (pendingAdvanceTimer !== null && mode.value !== 'continuous') {
    cancelPendingAdvance();
    stoppedAtBoundary = true;
    setPlaying(false);
  }
  saveState();
});
speed.addEventListener('change', () => { audio.playbackRate = Number(speed.value); saveState(); });
audio.addEventListener('play', () => setPlaying(true));
audio.addEventListener('pause', () => setPlaying(false));
audio.addEventListener('ended', () => {
  setPlaying(false);
  if (mode.value === 'continuous' && index < data.units.length - 1) {
    const pauseSeconds = Number(data.units[index].source?.attributes?.pause_after_seconds || 0);
    if (pauseSeconds > 0) {
      status.textContent = `${data.units[index].text} · continuing in ${pauseSeconds} seconds`;
      setPlaying(true);
      pendingAdvanceTimer = setTimeout(() => {
        pendingAdvanceTimer = null;
        select(index + 1, true);
      }, pauseSeconds * 1000);
    } else select(index + 1, true);
  } else stoppedAtBoundary = true;
});
select(Number.isInteger(savedState.index) ? savedState.index : 0, false);
</script>
</body>
</html>
'''
