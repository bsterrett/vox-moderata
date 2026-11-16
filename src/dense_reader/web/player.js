// Structure-aware sentence player shared by the local player.html and the hosted site.
// `data` is the player payload; `media` maps a bundle-relative path to a playable URL:
//   media.url(path)         -> URL for audio or image elements (sync)
//   media.prefetch(paths)   -> start downloading upcoming files (optional)
//   media.recover()         -> promise; refresh expired links after a load error (optional)
// `store` keeps notes and, when hosted, the synchronized reading position:
//   store.version, store.position          -> published version and saved position (or null)
//   store.savePosition(position)           -> promise of {conflict: newerPosition} or {}
//   store.listNotes(), addNote(note), updateNote(id, changes), deleteNote(id) -> promises
// Without a store, notes are kept in this browser only.
function startPlayer(data, media, store) {
const tracks = data.sectionTracks;
const audio = document.querySelector('#audio');
const passages = document.querySelector('#passages');
const status = document.querySelector('#status');
const play = document.querySelector('#play');
const modeButton = document.querySelector('#mode');
const formatSelect = document.querySelector('#format');
const gapSelect = document.querySelector('#gap');
const speed = document.querySelector('#speed');
const MODE_LABELS = { continuous: 'Continuous', manual: 'Stop after each sentence' };
// Format B boundaries are found from timeupdate events, which arrive about every
// quarter second; the silence between sentences absorbs that delay.
const SPEECH_END_TOLERANCE = 0.03;
const TRACK_END_TOLERANCE = 0.05;
let advanceTimer = null;
let audioRole = null; // 'unit' (format A), 'gap' (format A table silence), or 'track' (format B)
let loadedPath = null;
let boundaryHandled = false;
let followingPlayback = false;
let playIntent = false; // whether the reader expects audio to be playing
let recovering = false;
let automaticRetries = 0;
const MAX_AUTOMATIC_RETRIES = 1;
const storageKey = `dense-reader-spike:${data.sourceUrl}`;
const lastModeKey = 'dense-reader-spike:last-mode';
function readStorage(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key) || 'null') ?? fallback; } catch (_) { return fallback; }
}
function writeStorage(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) {}
}
const savedState = readStorage(storageKey, {});
store = store || createLocalStore(`${storageKey}:notes`);
const device = /Android|iPhone|iPad|Mobile/i.test(navigator.userAgent) ? 'phone' : 'computer';
// Neither mode is the default: use this document's last mode, else the last mode used anywhere.
const startMode = [savedState.mode, readStorage(lastModeKey, null)].find((value) => value in MODE_LABELS) || 'manual';
if (!tracks) formatSelect.querySelector('option[value="B"]').disabled = true;
formatSelect.value = savedState.format === 'A' || !tracks ? 'A' : 'B';
if ([...gapSelect.options].some((option) => option.value === String(savedState.gap))) gapSelect.value = String(savedState.gap);
if ([...speed.options].some((option) => option.value === String(savedState.speed))) speed.value = String(savedState.speed);
const blocksById = new Map(data.blocks.map((block) => [block.id, block]));
const unitsByBlock = new Map();
for (const [unitIndex, unit] of data.units.entries()) {
  if (!unitsByBlock.has(unit.block_id)) unitsByBlock.set(unit.block_id, []);
  unitsByBlock.get(unit.block_id).push([unitIndex, unit]);
}
const sectionOfUnit = [];
for (const [sectionIndex, section] of (tracks?.sections || []).entries()) {
  for (let index = section.first_unit; index < section.end_unit; index += 1) sectionOfUnit[index] = sectionIndex;
}
// Sections start at heading units; two quick Next presses jump to the next one.
const sectionStarts = data.units.flatMap((unit, index) => (unit.kind === 'heading' ? [index] : []));
// LaTeX in source text is shown as notation without its \( \) or \[ \] delimiters.
const LATEX = /\\\((.+?)\\\)|\\\[(.+?)\\\]/gs;
function appendWithNotation(element, text) {
  let last = 0;
  for (const match of text.matchAll(LATEX)) {
    element.append(text.slice(last, match.index));
    const code = document.createElement('code');
    code.className = 'math';
    code.textContent = match[1] ?? match[2];
    element.append(code);
    last = match.index + match[0].length;
  }
  element.append(text.slice(last));
}
// Plain one-line text for the status line and the lock screen.
function displayText(text) {
  return text.replace(LATEX, (match, inline, display) => inline ?? display);
}
function notationText(fragment) {
  return fragment.replace(/^\\[(\[]|\\[)\]]$/g, '');
}
// A reading that only repeats the symbol (Q read as "Q") needs no note.
function differsFromNotation(reading) {
  const squash = (value) => value.replace(/[\s{}_\\]/g, '').toLowerCase();
  return squash(notationText(reading.original)) !== squash(reading.reading);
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
const skippedCounts = new Map();
for (const block of data.blocks) {
  const owner = block.source.attributes?.skipped_with;
  if (owner) skippedCounts.set(owner, (skippedCounts.get(owner) || 0) + 1);
}
const skippedGroups = new Map();
for (const [blockIndex, block] of data.blocks.entries()) {
  const attrs = block.source.attributes || {};
  if (attrs.narration_disposition === 'skipped') {
    // Not narrated, but still on screen: grouped under the heading that announces the skip.
    let group = skippedGroups.get(attrs.skipped_with);
    if (!group) {
      group = document.createElement('details');
      group.className = 'skipped';
      const summary = document.createElement('summary');
      const count = skippedCounts.get(attrs.skipped_with);
      summary.textContent = `Not narrated · ${count} passage${count === 1 ? '' : 's'}`;
      group.append(summary);
      skippedGroups.set(attrs.skipped_with, group);
      passages.append(group);
    }
    const item = document.createElement(block.kind === 'heading' ? 'h3' : 'p');
    item.textContent = block.text;
    group.append(item);
    continue;
  }
  if (attrs.narration_disposition === 'on_demand') {
    const details = document.createElement('details');
    details.className = 'reference';
    const summary = document.createElement('summary');
    const label = attrs.reference_kind === 'footnote'
      ? `Footnote ${attrs.reference_label || ''}`.trim()
      : attrs.reference_kind === 'note' ? 'Note' : 'Reference material';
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
    image.src = media.url(imagePath);
    image.alt = attrs.alt || 'Source image for the following image-derived passage';
    image.title = 'Tap to view full size; tap again to close';
    image.addEventListener('click', () => figure.classList.toggle('expanded'));
    const caption = document.createElement('figcaption');
    const figureLabel = attrs.caption_text || attrs.alt || attrs.title || block.text || 'Source visual';
    caption.textContent = attrs.ocr_line_count
      ? `Image-derived text · ${attrs.ocr_line_count} OCR lines`
      : (figureLabel.length > 180 ? `${figureLabel.slice(0, 177)}…` : figureLabel);
    figure.append(image, caption);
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
    appendWithNotation(p, unit.text);
    p.addEventListener('click', () => dispatch({ type: 'select', index: unitIndex, autoplay: false }));
    passages.append(p);
    const readings = (unit.source.attributes?.ai_readings || []).filter(differsFromNotation);
    if (readings.length) {
      // Generated wording is always labelled and shown beside the original notation.
      const note = document.createElement('p');
      note.className = 'ai-reading';
      note.append('AI-written reading: ');
      readings.forEach((item, position) => {
        if (position) note.append('; ');
        const code = document.createElement('code');
        code.className = 'math';
        code.textContent = notationText(item.original);
        note.append(code, ` read as “${item.reading}”`);
      });
      passages.append(note);
    }
    if (unit.source.attributes?.skipped_section_announcement) {
      const note = document.createElement('p');
      note.className = 'announcement';
      note.textContent = `Heard as: “${unit.spoken_text}”`;
      passages.append(note);
    }
    const noteList = document.createElement('div');
    noteList.className = 'note-list';
    noteList.dataset.notesFor = unitIndex;
    passages.append(noteList);
    // A long press on a touchscreen opens a note for that sentence.
    p.addEventListener('contextmenu', (event) => {
      if (event.pointerType !== 'touch') return;
      event.preventDefault();
      openNoteEditor(unitIndex, null);
    });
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
let navigation = PlayerNavigation.create(data.units.length, { index: savedState.index, mode: startMode, sectionStarts });
function currentUnit() { return data.units[navigation.index]; }
function format() { return formatSelect.value === 'B' && tracks ? 'B' : 'A'; }
function saveState() {
  writeStorage(storageKey, {
    index: navigation.index, mode: navigation.mode, speed: speed.value, format: format(), gap: gapSelect.value,
    saved_at: new Date().toISOString(),
  });
  writeStorage(lastModeKey, navigation.mode);
}
// Seconds of silence after a unit in continuous mode: the reader's table gap for
// inspection units, otherwise none.
function inspectionPause(unit) {
  return Number(unit.source?.attributes?.pause_after_seconds || 0) > 0 ? Number(gapSelect.value) : 0;
}
// Format B position of a unit: its section track and [start, speechEnd, end] offsets.
function trackFor(index) {
  const section = tracks?.sections[sectionOfUnit[index]];
  if (!section) return null;
  const variant = section.variants[gapSelect.value] || section.variants.default;
  const [start, speechEnd, end] = variant.units[index - section.first_unit];
  return { path: variant.path, start, speechEnd, end };
}
// Files the player is likely to need next, so they can be downloaded ahead.
function upcomingPaths(index) {
  if (format() === 'B') {
    const paths = [trackFor(index)?.path];
    const nextSection = tracks.sections[sectionOfUnit[index] + 1];
    if (nextSection) paths.push(trackFor(nextSection.first_unit)?.path);
    return paths.filter(Boolean);
  }
  const paths = data.units.slice(index, index + 8).map((unit) => unit.audio_path);
  const gapFile = tracks?.gap_files?.[gapSelect.value];
  if (gapFile) paths.push(gapFile);
  return paths;
}
function setSource(path, role) {
  audioRole = role;
  if (loadedPath !== path) {
    loadedPath = path;
    audio.src = media.url(path);
  }
  audio.defaultPlaybackRate = audio.playbackRate = Number(speed.value);
}
// A seek requested before the new source's metadata arrives is applied when it does;
// only the latest request counts.
let pendingSeek = null;
function seekTo(seconds) {
  if (audio.readyState >= 1) {
    pendingSeek = null;
    audio.currentTime = seconds;
  } else {
    pendingSeek = seconds;
  }
}
function loadAudio(index, natural) {
  boundaryHandled = false;
  if (format() === 'A') {
    setSource(data.units[index].audio_path, 'unit');
    seekTo(0);
    return;
  }
  const position = trackFor(index);
  // When playback itself moves on within a track, keep playing from where it is.
  const continuing = natural && audioRole === 'track' && loadedPath === position.path;
  setSource(position.path, 'track');
  if (!continuing) seekTo(position.start);
}
function setPlaying(playing) { play.textContent = playing ? 'Pause' : 'Play'; }
function renderMode() {
  modeButton.dataset.mode = navigation.mode;
  modeButton.textContent = `Mode: ${MODE_LABELS[navigation.mode]}`;
  modeButton.setAttribute('aria-label', `Mode: ${MODE_LABELS[navigation.mode]}. Tap to switch.`);
}
function scrollToActive(smooth) {
  document.querySelector(`[data-index="${navigation.index}"]`)?.scrollIntoView({ behavior: smooth ? 'smooth' : 'auto', block: 'center' });
}
const mediaSession = 'mediaSession' in navigator ? navigator.mediaSession : null;
function updateMediaSession() {
  if (!mediaSession || typeof MediaMetadata === 'undefined') return;
  const unit = currentUnit();
  const title = displayText(unit.text);
  const image = document.querySelector('.visual.active img');
  const artwork = image ? safeHref(image.getAttribute('src')) : null;
  mediaSession.metadata = new MediaMetadata({
    title: title.length > 160 ? `${title.slice(0, 157)}…` : title,
    artist: data.title,
    album: `${navigation.index + 1} / ${data.units.length} · ${MODE_LABELS[navigation.mode]} · ${format()}`,
    artwork: artwork ? [{ src: artwork }] : [],
  });
}
function updatePositionState() {
  if (!mediaSession?.setPositionState) return;
  const duration = audio.duration;
  if (!Number.isFinite(duration) || duration <= 0) return;
  try {
    mediaSession.setPositionState({
      duration,
      playbackRate: audio.playbackRate || 1,
      position: Math.min(Math.max(audio.currentTime, 0), duration),
    });
  } catch (_) {}
}
function startPlayback() {
  playIntent = true;
  if (audio.error) {
    // The current file failed to load; Play is the reader's request to try again.
    automaticRetries = 0;
    recoverAudio(true);
    return;
  }
  audio.play().catch((error) => {
    // A pause or source change that interrupts play() is expected; anything else
    // (such as a browser autoplay block) needs the reader to press Play.
    if (error && error.name === 'AbortError') return;
    setPlaying(false);
    status.textContent = `Press Play to start audio · ${displayText(currentUnit().text)}`;
  });
}
function loadUnit(index, autoplay) {
  const unit = data.units[index];
  const block = blocksById.get(unit.block_id);
  loadAudio(index, followingPlayback);
  document.querySelectorAll('.passage').forEach((p) => p.classList.toggle('active', Number(p.dataset.index) === index));
  showVisual(unit, block);
  scrollToActive(true);
  status.textContent = `${index + 1} / ${data.units.length} · ${unit.kind.replaceAll('_', ' ')} · ${displayText(unit.text)}`;
  updateMediaSession();
  saveState();
  schedulePositionSync();
  if (autoplay) startPlayback();
  else {
    playIntent = false;
    audio.pause();
  }
  media.prefetch?.(upcomingPaths(index));
}
function startGap(seconds) {
  status.textContent = `${displayText(currentUnit().text)} · continuing in ${seconds} seconds`;
  setPlaying(true);
  // Format B tracks already contain the silence; checkBoundary continues at its end.
  if (format() === 'B') return;
  const gapPath = tracks?.gap_files?.[String(seconds)];
  if (gapPath) {
    setSource(gapPath, 'gap');
    seekTo(0);
    startPlayback();
  } else {
    // No silent file was built for this player, so fall back to a timer.
    advanceTimer = setTimeout(() => { advanceTimer = null; followPlayback({ type: 'advanceDue' }); }, seconds * 1000);
  }
}
function cancelGap() {
  clearTimeout(advanceTimer);
  advanceTimer = null;
  audio.pause();
}
function applyEffect(effect) {
  switch (effect.type) {
    case 'load': loadUnit(effect.index, effect.autoplay); break;
    case 'play': startPlayback(); break;
    case 'pause': playIntent = false; audio.pause(); syncPositionNow(); break;
    case 'restart': loadAudio(navigation.index, false); startPlayback(); break;
    case 'cancelAdvance': cancelGap(); break;
    case 'scheduleAdvance': startGap(effect.seconds); break;
    case 'stoppedAtBoundary':
      playIntent = false;
      audio.pause();
      syncPositionNow();
      setPlaying(false);
      status.textContent = `Paused after ${displayText(currentUnit().text)}`;
      break;
  }
}
function dispatch(event) {
  const result = PlayerNavigation.reduce(navigation, event);
  navigation = result.state;
  result.effects.forEach(applyEffect);
}
// Dispatch an event caused by playback reaching a boundary rather than by the reader.
function followPlayback(event) {
  followingPlayback = true;
  try { dispatch(event); } finally { followingPlayback = false; }
  checkBoundary();
}
// Format B: turn the playhead position into sentence-boundary events.
function checkBoundary(trackEnded = false) {
  if (audioRole !== 'track' || pendingSeek !== null) return;
  const position = trackFor(navigation.index);
  if (!position || position.path !== loadedPath) return;
  const now = trackEnded ? Infinity : audio.currentTime;
  if (navigation.pendingAdvance) {
    if (now >= position.end - TRACK_END_TOLERANCE) followPlayback({ type: 'advanceDue' });
    return;
  }
  if (boundaryHandled) return;
  const pause = inspectionPause(currentUnit());
  const isLast = navigation.index >= data.units.length - 1;
  const stopsAtSpeechEnd = navigation.mode !== 'continuous' || pause > 0 || isLast;
  const boundary = stopsAtSpeechEnd ? position.speechEnd - SPEECH_END_TOLERANCE : position.end - TRACK_END_TOLERANCE;
  if (now >= boundary) {
    boundaryHandled = true;
    followPlayback({ type: 'ended', pauseSeconds: pause });
  }
}
// Seconds of the current sentence already heard (Infinity once it has ended).
function elapsedInSentence() {
  if (navigation.stoppedAtBoundary || navigation.pendingAdvance || audioRole === 'gap') return Infinity;
  if (audioRole === 'track') return audio.currentTime - (trackFor(navigation.index)?.start ?? 0);
  return audio.ended ? Infinity : audio.currentTime;
}
// The same actions serve the on-screen buttons and the lock screen.
const actions = {
  play: () => dispatch({ type: 'togglePlay', audioPaused: true }),
  pause: () => dispatch({ type: 'togglePlay', audioPaused: false }),
  previoustrack: () => dispatch({ type: 'previous', now: Date.now(), elapsed: elapsedInSentence() }),
  nexttrack: () => dispatch({ type: 'next', audioPaused: audio.paused, now: Date.now() }),
};
if (mediaSession) {
  for (const [action, handler] of Object.entries(actions)) {
    try { mediaSession.setActionHandler(action, handler); } catch (_) {}
  }
}
play.addEventListener('click', () => dispatch({ type: 'togglePlay', audioPaused: audio.paused }));
document.querySelector('#replay').addEventListener('click', () => dispatch({ type: 'replay' }));
document.querySelector('#next').addEventListener('click', () => actions.nexttrack());
document.querySelector('#previous').addEventListener('click', () => actions.previoustrack());
modeButton.addEventListener('click', () => {
  dispatch({ type: 'modeChanged', mode: navigation.mode === 'continuous' ? 'manual' : 'continuous' });
  renderMode();
  updateMediaSession();
  saveState();
});
function reloadCurrent() {
  dispatch({ type: 'select', index: navigation.index, autoplay: !audio.paused });
}
formatSelect.addEventListener('change', reloadCurrent);
gapSelect.addEventListener('change', reloadCurrent);
speed.addEventListener('change', () => { audio.defaultPlaybackRate = audio.playbackRate = Number(speed.value); saveState(); });
audio.addEventListener('play', () => {
  setPlaying(true);
  if (mediaSession) mediaSession.playbackState = 'playing';
  updatePositionState();
});
audio.addEventListener('pause', () => {
  if (!navigation.pendingAdvance) setPlaying(false);
  if (mediaSession) mediaSession.playbackState = 'paused';
  updatePositionState();
});
audio.addEventListener('loadedmetadata', () => {
  if (pendingSeek !== null) {
    audio.currentTime = pendingSeek;
    pendingSeek = null;
  }
  updatePositionState();
});
for (const name of ['seeked', 'ratechange']) audio.addEventListener(name, updatePositionState);
audio.addEventListener('timeupdate', () => checkBoundary());
audio.addEventListener('ended', () => {
  if (audioRole === 'gap') followPlayback({ type: 'advanceDue' });
  else if (audioRole === 'track') checkBoundary(true);
  else followPlayback({ type: 'ended', pauseSeconds: inspectionPause(currentUnit()) });
});
// Refresh links (hosted) and reload the current sentence, playing only if the
// reader expected playback.
function recoverAudio(autoplay) {
  if (recovering) return;
  recovering = true;
  status.textContent = `Reloading audio · ${displayText(currentUnit().text)}`;
  Promise.resolve(media.recover ? media.recover() : null).then(() => {
    loadedPath = null;
    dispatch({ type: 'select', index: navigation.index, autoplay });
  }).catch(() => {
    setPlaying(false);
    status.textContent = 'Audio could not be loaded. Check the connection, then press Play to try again.';
  }).finally(() => { recovering = false; });
}
audio.addEventListener('error', () => {
  // For example, a link that expired while the phone was locked. Retry once on our
  // own; after that, wait for the reader to press Play so a lasting error cannot loop.
  if (automaticRetries < MAX_AUTOMATIC_RETRIES) {
    automaticRetries += 1;
    recoverAudio(playIntent);
    return;
  }
  setPlaying(false);
  status.textContent = 'Audio could not be loaded. Check the connection, then press Play to try again.';
});
audio.addEventListener('playing', () => { automaticRetries = 0; });
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') document.querySelectorAll('.visual.expanded').forEach((figure) => figure.classList.remove('expanded'));
});
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') scrollToActive(false);
  else syncPositionNow();
});

// ---- Reading position shared between devices -------------------------------------------
const resume = document.querySelector('#resume');
let syncTimer = null;
let syncInFlight = false;
let syncAgain = false;
let conflictPending = false;
function positionRecord() {
  const unit = currentUnit();
  return {
    version: store.version || 'local',
    unit_id: unit.unit_id,
    unit_index: navigation.index,
    block_id: unit.block_id,
    sentence: unit.text.slice(0, 4000),
    mode: navigation.mode,
    device,
    saved_at: new Date().toISOString(),
  };
}
// Find a saved sentence again: same unit and text, else the same text anywhere.
function unitIndexFor(anchor) {
  if (!anchor) return null;
  const same = data.units[anchor.unit_index];
  if (same && same.unit_id === anchor.unit_id && same.text.slice(0, 4000) === anchor.sentence) return anchor.unit_index;
  const found = data.units.findIndex((unit) => unit.text.slice(0, 4000) === anchor.sentence);
  return found >= 0 ? found : null;
}
function schedulePositionSync() {
  if (!store.savePosition || syncTimer) return;
  syncTimer = setTimeout(syncPositionNow, 4000);
}
async function syncPositionNow() {
  clearTimeout(syncTimer);
  syncTimer = null;
  if (!store.savePosition || conflictPending) return;
  if (syncInFlight) {
    syncAgain = true;
    return;
  }
  syncInFlight = true;
  try {
    const result = await store.savePosition(positionRecord());
    if (result?.conflict) offerPosition(result.conflict);
  } catch (_) {
    // Offline or signed out: the next sentence change or pause tries again.
  } finally {
    syncInFlight = false;
    if (syncAgain && !conflictPending) {
      syncAgain = false;
      syncPositionNow();
    }
  }
}
// Another device saved a different place: let the reader choose rather than guessing.
function offerPosition(position) {
  const index = unitIndexFor(position);
  if (index === null || index === navigation.index) return;
  conflictPending = true;
  const where = position.device === device ? 'In another window' : `On your ${position.device}`;
  document.querySelector('#resume-text').textContent =
    `${where} you were at sentence ${index + 1}: “${displayText(data.units[index].text).slice(0, 90)}”`;
  resume.hidden = false;
  document.querySelector('#resume-go').onclick = () => {
    resume.hidden = true;
    conflictPending = false;
    dispatch({ type: 'select', index, autoplay: false });
  };
  document.querySelector('#resume-stay').onclick = () => {
    resume.hidden = true;
    conflictPending = false;
    syncPositionNow();
  };
}

// ---- Notes ------------------------------------------------------------------------------
const NOTE_KIND_LABELS = { research: 'Research', feedback: 'Feedback' };
const lastKindKey = 'dense-reader-spike:last-note-kind';
let notes = [];
const editor = document.createElement('dialog');
editor.className = 'note-editor';
editor.innerHTML = `
  <blockquote></blockquote>
  <fieldset><legend hidden>Kind of note</legend>
    <label><input type="radio" name="note-kind" value="research"> Research</label>
    <label><input type="radio" name="note-kind" value="feedback"> Feedback on the app</label>
  </fieldset>
  <textarea maxlength="10000" aria-label="Note text" placeholder="Type, or use the keyboard's microphone"></textarea>
  <div class="message" role="status"></div>
  <div class="actions">
    <button type="button" class="danger" data-action="delete">Delete</button>
    <button type="button" data-action="cancel">Cancel</button>
    <button type="button" class="primary" data-action="save">Save</button>
  </div>`;
document.body.append(editor);
const editorText = editor.querySelector('textarea');
const editorMessage = editor.querySelector('.message');
let editing = null; // { unitIndex, note }
function openNoteEditor(unitIndex, note) {
  editing = { unitIndex, note };
  editor.querySelector('blockquote').textContent = displayText(data.units[unitIndex].text);
  const kind = note?.kind || readStorage(lastKindKey, 'research');
  editor.querySelectorAll('input[name="note-kind"]').forEach((input) => { input.checked = input.value === kind; });
  editorText.value = note?.text || '';
  editorMessage.textContent = '';
  editor.querySelector('[data-action="delete"]').hidden = !note;
  editor.showModal();
  editorText.focus();
}
function anchorFor(unitIndex) {
  const unit = data.units[unitIndex];
  return {
    version: store.version || 'local',
    unit_id: unit.unit_id,
    unit_index: unitIndex,
    block_id: unit.block_id,
    sentence: unit.text.slice(0, 4000),
  };
}
editor.addEventListener('click', async (event) => {
  const action = event.target.dataset?.action;
  if (!action) return;
  if (action === 'cancel') {
    editor.close();
    return;
  }
  const { unitIndex, note } = editing;
  const kind = editor.querySelector('input[name="note-kind"]:checked')?.value || 'research';
  try {
    if (action === 'delete') {
      await store.deleteNote(note.id);
      notes = notes.filter((item) => item.id !== note.id);
    } else {
      const text = editorText.value.trim();
      if (!text) {
        editorMessage.textContent = 'Write something first, or press Cancel.';
        return;
      }
      writeStorage(lastKindKey, kind);
      if (note) {
        const updated = await store.updateNote(note.id, { kind, text });
        notes = notes.map((item) => (item.id === note.id ? updated : item));
      } else {
        notes = [...notes, await store.addNote({ kind, text, anchor: anchorFor(unitIndex) })];
      }
    }
    editor.close();
    renderNotes();
  } catch (_) {
    editorMessage.textContent = 'The note could not be saved. Check the connection and try again; your text is still here.';
  }
});
function noteButton(note, withSentence) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = `note-entry ${note.kind}`;
  const label = document.createElement('b');
  label.textContent = `✎ ${NOTE_KIND_LABELS[note.kind] || 'Note'}`;
  button.append(label, ` · ${note.text}`);
  if (withSentence) button.append(`\n“${displayText(note.anchor.sentence).slice(0, 120)}”`);
  return button;
}
const summary = document.createElement('details');
summary.className = 'notes-summary';
passages.before(summary);
function renderNotes() {
  document.querySelectorAll('.note-list').forEach((list) => list.replaceChildren());
  summary.replaceChildren();
  const heading = document.createElement('summary');
  heading.textContent = `Your notes · ${notes.length}`;
  summary.append(heading);
  summary.hidden = notes.length === 0;
  for (const note of notes) {
    const index = unitIndexFor(note.anchor);
    const inline = noteButton(note, false);
    inline.addEventListener('click', () => openNoteEditor(index ?? navigation.index, note));
    if (index !== null) document.querySelector(`[data-notes-for="${index}"]`)?.append(inline);
    const listed = noteButton(note, true);
    listed.addEventListener('click', () => {
      if (index !== null) dispatch({ type: 'select', index, autoplay: false });
    });
    summary.append(listed);
  }
}
document.querySelector('#note').addEventListener('click', () => openNoteEditor(navigation.index, null));
store.listNotes().then((list) => { notes = list || []; renderNotes(); }).catch(() => {
  summary.hidden = false;
  summary.replaceChildren(Object.assign(document.createElement('summary'), { textContent: 'Notes could not be loaded' }));
});

// Start where the reader left off. A newer place saved on another device is offered, not imposed.
const serverIndex = unitIndexFor(store.position);
if (serverIndex !== null && savedState.saved_at === undefined) navigation = { ...navigation, index: serverIndex };
renderMode();
loadUnit(navigation.index, false);
if (serverIndex !== null && savedState.saved_at !== undefined && serverIndex !== navigation.index
    && String(store.position.saved_at) > String(savedState.saved_at)) {
  offerPosition(store.position);
}
}

// Notes kept in this browser only, for the local player.
function createLocalStore(key) {
  const read = () => {
    try { return JSON.parse(localStorage.getItem(key) || '[]'); } catch (_) { return []; }
  };
  const write = (notes) => {
    try { localStorage.setItem(key, JSON.stringify(notes)); } catch (_) {}
  };
  const newId = () => (crypto.randomUUID ? crypto.randomUUID().replaceAll('-', '') : `${Date.now()}${Math.random()}`.replace('.', ''));
  return {
    version: null,
    position: null,
    listNotes: async () => read(),
    async addNote(note) {
      const now = new Date().toISOString();
      const saved = { ...note, id: newId(), created_at: now, updated_at: now };
      write([...read(), saved]);
      return saved;
    },
    async updateNote(id, changes) {
      let updated = null;
      write(read().map((note) => (note.id === id ? (updated = { ...note, ...changes, updated_at: new Date().toISOString() }) : note)));
      return updated;
    },
    async deleteNote(id) {
      write(read().filter((note) => note.id !== id));
    },
  };
}
