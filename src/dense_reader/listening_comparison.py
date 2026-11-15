from __future__ import annotations

import html
import json
import posixpath
from pathlib import Path


def join_page_path(prefix: str, name: str) -> str:
    """Join a page-relative directory prefix and a file path into a normalized URL path."""
    return posixpath.normpath(posixpath.join(prefix, name))


def write_listening_comparison(
    sample: dict,
    polly_manifest: dict,
    output_path: Path,
    *,
    local_audio_prefix: str = ".",
    polly_audio_prefix: str = "polly-joanna",
) -> None:
    """Write the A/B page.

    ``local_audio_prefix`` locates the sample file's directory and ``polly_audio_prefix``
    the Polly manifest's directory, both relative to the page.
    """
    polly_by_id = {item["sample_id"]: item for item in polly_manifest["items"]}
    items = []
    for item in sample["items"]:
        polly = polly_by_id[item["sample_id"]]
        items.append(
            {
                "sampleId": item["sample_id"],
                "category": item["category"],
                "source": item["document_slug"],
                "unitId": item["unit_id"],
                "text": item["spoken_text"],
                "sourceUrl": item["source"].get("source_url"),
                "localAudio": join_page_path(local_audio_prefix, item["local_audio_path"]),
                "pollyAudio": join_page_path(polly_audio_prefix, polly["audio_path"]),
            }
        )
    payload = {
        "items": items,
        "pollyVoice": polly_manifest["voice"],
        "pollyRegion": polly_manifest["region"],
        "estimatedCost": polly_manifest["total_estimated_cost_usd"],
    }
    serialized = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    page = COMPARISON_TEMPLATE.replace("__DATA__", serialized).replace(
        "__VOICE__", html.escape(polly_manifest["voice"])
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(page, encoding="utf-8")


COMPARISON_TEMPLATE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dense Reader voice comparison</title>
<style>
:root { font-family: system-ui, sans-serif; color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; background: #f2efe8; color: #24231f; }
main { max-width: 64rem; margin: auto; padding: 1rem; }
h1 { font: 700 clamp(1.7rem, 5vw, 2.7rem)/1.1 Georgia, serif; }
.intro { max-width: 48rem; line-height: 1.55; }
.toolbar { position: sticky; top: 0; z-index: 3; display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; padding: .7rem; margin: 1rem 0; background: #252a27; color: white; border-radius: .7rem; }
.toolbar button { margin-left: auto; padding: .35rem .6rem; }
.sample { margin: 1rem 0; padding: 1rem; background: #fff; border-radius: .8rem; box-shadow: 0 2px 10px #0002; }
.sample h2 { margin: 0 0 .4rem; font-size: 1rem; color: #77513c; }
.spoken { font: 1.15rem/1.55 Georgia, serif; }
.voices { display: grid; grid-template-columns: 1fr 1fr; gap: .8rem; }
.voice { padding: .75rem; border: 1px solid #c9c1b3; border-radius: .6rem; }
.voice h3 { margin: 0 0 .5rem; font-size: .95rem; }
audio { display: block; width: 100%; }
.review { display: grid; grid-template-columns: 12rem 1fr; gap: .6rem; margin-top: .8rem; }
select, textarea { width: 100%; font: inherit; }
textarea { min-height: 4rem; }
.saved { color: #386641; font-size: .85rem; min-height: 1.2rem; }
@media (max-width: 42rem) { .voices, .review { grid-template-columns: 1fr; } }
@media (prefers-color-scheme: dark) {
  body { background: #171a18; color: #eee; }
  .sample { background: #252a27; }
  .sample h2 { color: #e1ad84; }
  .voice { border-color: #666; }
}
</style>
</head>
<body>
<main>
<h1>Voice comparison</h1>
<p class="intro">Compare the same narration input in the free local baseline and Amazon Polly Neural __VOICE__. Citation, math, OCR, and table examples are intentionally retained as stress cases; this page tests voice quality before narration policy.</p>
<div class="toolbar"><label>Playback speed <select id="speed"><option>.75</option><option>.9</option><option selected>1</option><option>1.1</option><option>1.25</option><option>1.5</option></select>×</label><span id="progress"></span><button id="export" type="button">Download reviews</button></div>
<section id="samples"></section>
</main>
<script id="comparison-data" type="application/json">__DATA__</script>
<script>
const data = JSON.parse(document.querySelector('#comparison-data').textContent);
const container = document.querySelector('#samples');
const speed = document.querySelector('#speed');
const storageKey = 'dense-reader-voice-comparison-v1';
let reviews = {};
try { reviews = JSON.parse(localStorage.getItem(storageKey) || '{}'); } catch (_) {}
function save() {
  try { localStorage.setItem(storageKey, JSON.stringify(reviews)); } catch (_) {}
  updateProgress();
}
function updateProgress() {
  const reviewed = Object.values(reviews).filter((review) => review.preference || review.notes).length;
  document.querySelector('#progress').textContent = `${reviewed} / ${data.items.length} reviewed`;
}
for (const [index, item] of data.items.entries()) {
  const article = document.createElement('article');
  article.className = 'sample';
  article.innerHTML = `<h2></h2><p class="spoken"></p><div class="voices"><div class="voice"><h3>A · Local Microsoft Zira</h3><audio controls preload="none"></audio></div><div class="voice"><h3></h3><audio controls preload="none"></audio></div></div><div class="review"><label>Preference<select><option value="">Not reviewed</option><option value="polly">B · Polly</option><option value="local">A · Local</option><option value="tie">Tie / neither</option></select></label><label>Notes<textarea placeholder="Naturalness, pronunciation, pacing, citation handling…"></textarea></label></div><div class="saved"></div>`;
  article.querySelector('h2').textContent = `${index + 1}. ${item.category.replaceAll('_', ' ')} · ${item.source} · ${item.unitId}`;
  article.querySelector('.spoken').textContent = item.text;
  const audio = article.querySelectorAll('audio');
  audio[0].src = item.localAudio;
  article.querySelectorAll('h3')[1].textContent = `B · Polly Neural ${data.pollyVoice}`;
  audio[1].src = item.pollyAudio;
  const select = article.querySelector('select');
  const notes = article.querySelector('textarea');
  const saved = article.querySelector('.saved');
  const existing = reviews[item.sampleId] || {};
  select.value = existing.preference || '';
  notes.value = existing.notes || '';
  function record() {
    reviews[item.sampleId] = { preference: select.value, notes: notes.value };
    saved.textContent = 'Saved locally';
    save();
  }
  select.addEventListener('change', record);
  notes.addEventListener('input', record);
  container.append(article);
}
document.querySelectorAll('audio').forEach((audio) => {
  audio.playbackRate = Number(speed.value);
  audio.addEventListener('play', () => {
    document.querySelectorAll('audio').forEach((other) => { if (other !== audio) other.pause(); });
  });
});
speed.addEventListener('change', () => {
  document.querySelectorAll('audio').forEach((audio) => { audio.playbackRate = Number(speed.value); });
});
document.querySelector('#export').addEventListener('click', () => {
  const review = {
    schema: 'dense-reader-listening-review-v1',
    generatedAt: new Date().toISOString(),
    comparison: { provider: 'Amazon Polly', voice: data.pollyVoice, region: data.pollyRegion },
    reviews,
  };
  const url = URL.createObjectURL(new Blob([JSON.stringify(review, null, 2)], {type: 'application/json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'dense-reader-listening-review.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
updateProgress();
</script>
</body>
</html>
'''
