from __future__ import annotations

import json
from pathlib import Path

from .listening_comparison import join_page_path


def write_narration_comparison(
    changed_sample: dict,
    original_manifest: dict,
    revised_manifest: dict,
    output_path: Path,
    *,
    original_audio_prefix: str = "../listening-sample/polly-joanna",
    revised_audio_prefix: str = "polly-joanna",
) -> None:
    """Write the original-versus-prepared page; prefixes locate each manifest's directory from the page."""
    original_by_id = {item["sample_id"]: item for item in original_manifest["items"]}
    revised_by_id = {item["sample_id"]: item for item in revised_manifest["items"]}
    items = []
    for item in changed_sample["items"]:
        original = original_by_id[item["sample_id"]]
        revised = revised_by_id[item["sample_id"]]
        items.append(
            {
                "sampleId": item["sample_id"],
                "category": item["category"],
                "sourceText": item["source_text"],
                "beforeText": item["input_spoken_text"],
                "afterText": item["spoken_text"],
                "rules": [
                    transformation["rule"]
                    for transformation in item["preparation"]["transformations"]
                ],
                "pauseAfterSeconds": item.get("pause_after_seconds", 0),
                "beforeAudio": join_page_path(original_audio_prefix, original["audio_path"]),
                "afterAudio": join_page_path(revised_audio_prefix, revised["audio_path"]),
            }
        )
    payload = {
        "voice": revised_manifest["voice"],
        "items": items,
        "estimatedCost": revised_manifest["total_estimated_cost_usd"],
    }
    serialized = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(TEMPLATE.replace("__DATA__", serialized), encoding="utf-8")


TEMPLATE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Narration preparation comparison</title>
<style>
:root { font-family: system-ui, sans-serif; color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; background: #f2efe8; color: #24231f; }
main { max-width: 64rem; margin: auto; padding: 1rem; }
h1 { font: 700 clamp(1.7rem, 5vw, 2.7rem)/1.1 Georgia, serif; }
.intro { max-width: 50rem; line-height: 1.5; }
.toolbar { position: sticky; top: 0; z-index: 2; display: flex; flex-wrap: wrap; gap: .6rem; align-items: center; padding: .7rem; background: #252a27; color: white; border-radius: .7rem; }
.toolbar button { margin-left: auto; }
.sample { margin: 1rem 0; padding: 1rem; background: white; border-radius: .8rem; box-shadow: 0 2px 10px #0002; }
.sample h2 { margin-top: 0; font-size: 1rem; color: #77513c; }
.source { font: 1.05rem/1.5 Georgia, serif; }
.changed { display: grid; grid-template-columns: 1fr 1fr; gap: .8rem; }
.version { padding: .7rem; border: 1px solid #c9c1b3; border-radius: .6rem; }
.version h3 { margin: 0 0 .4rem; font-size: .95rem; }
.version p { min-height: 4rem; }
audio, select, textarea { width: 100%; }
.review { display: grid; grid-template-columns: 12rem 1fr; gap: .6rem; margin-top: .8rem; }
textarea { min-height: 4rem; }
@media (max-width: 42rem) { .changed, .review { grid-template-columns: 1fr; } .version p { min-height: auto; } }
@media (prefers-color-scheme: dark) { body { background: #171a18; color: #eee; } .sample { background: #252a27; } .sample h2 { color: #e1ad84; } .version { border-color: #666; } }
</style></head><body><main>
<h1>Narration preparation comparison</h1>
<p class="intro">The voice and settings are identical. Only the prepared speech input changes. Compare whether each transformation improves meaning and listening effort.</p>
<div class="toolbar"><label>Speed <select id="speed"><option>.75</option><option>.9</option><option selected>1</option><option>1.1</option><option>1.25</option><option>1.5</option></select>×</label><span id="progress"></span><button id="export" type="button">Download reviews</button></div>
<section id="samples"></section>
</main>
<script id="data" type="application/json">__DATA__</script>
<script>
const data = JSON.parse(document.querySelector('#data').textContent);
const container = document.querySelector('#samples');
const speed = document.querySelector('#speed');
const storageKey = 'dense-reader-narration-comparison-v1';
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
  article.innerHTML = `<h2></h2><p class="source"></p><p class="rules"></p><div class="changed"><div class="version before"><h3>A · Original Polly input</h3><p></p><audio controls preload="none"></audio></div><div class="version after"><h3>B · Prepared Polly input</h3><p></p><audio controls preload="none"></audio></div></div><div class="review"><label>Preference<select><option value="">Not reviewed</option><option value="prepared">B · Prepared</option><option value="original">A · Original</option><option value="tie">Tie / neither</option></select></label><label>Notes<textarea placeholder="Meaning, listening effort, remaining problems…"></textarea></label></div>`;
  article.querySelector('h2').textContent = `${index + 1}. ${item.category.replaceAll('_', ' ')} · ${item.sampleId}`;
  article.querySelector('.source').textContent = item.sourceText;
  article.querySelector('.rules').textContent = `Preparation: ${item.rules.join(', ')}${item.pauseAfterSeconds ? ` · planned ${item.pauseAfterSeconds}-second pause` : ''}`;
  article.querySelector('.before p').textContent = item.beforeText;
  article.querySelector('.after p').textContent = item.afterText;
  const audio = article.querySelectorAll('audio');
  audio[0].src = item.beforeAudio; audio[1].src = item.afterAudio;
  const select = article.querySelector('select'); const notes = article.querySelector('textarea');
  const existing = reviews[item.sampleId] || {}; select.value = existing.preference || ''; notes.value = existing.notes || '';
  function record() { reviews[item.sampleId] = {preference: select.value, notes: notes.value}; save(); }
  select.addEventListener('change', record); notes.addEventListener('input', record);
  container.append(article);
}
document.querySelectorAll('audio').forEach((audio) => {
  audio.playbackRate = Number(speed.value);
  audio.addEventListener('play', () => document.querySelectorAll('audio').forEach((other) => { if (other !== audio) other.pause(); }));
});
speed.addEventListener('change', () => document.querySelectorAll('audio').forEach((audio) => { audio.playbackRate = Number(speed.value); }));
document.querySelector('#export').addEventListener('click', () => {
  const payload = {schema: 'dense-reader-narration-review-v1', generatedAt: new Date().toISOString(), voice: data.voice, reviews};
  const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], {type: 'application/json'}));
  const link = document.createElement('a'); link.href = url; link.download = 'dense-reader-narration-review.json'; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
updateProgress();
</script></body></html>'''
