const PlayerNavigation = (() => {
  // A second Previous or Next within this window goes back a sentence or skips a section.
  const DOUBLE_PREVIOUS_MS = 2000;
  const DOUBLE_NEXT_MS = 2000;
  // Previous this soon after a sentence starts means the reader wanted the one that
  // just ended (provisional; decision 2026-11-15).
  const PREVIOUS_GRACE_SECONDS = 3;
  function clampIndex(count, index) {
    return Math.max(0, Math.min(count - 1, Number.isInteger(index) ? index : 0));
  }
  function create(count, options = {}) {
    return {
      count,
      index: clampIndex(count, options.index),
      mode: options.mode === 'continuous' ? 'continuous' : 'manual',
      stoppedAtBoundary: false,
      pendingAdvance: false,
      lastPreviousAt: -Infinity,
      lastNextAt: -Infinity,
      sectionStarts: (options.sectionStarts || []).filter(Number.isInteger).sort((a, b) => a - b),
    };
  }
  function cancelPending(state, effects) {
    if (state.pendingAdvance) {
      state.pendingAdvance = false;
      effects.push({ type: 'cancelAdvance' });
    }
  }
  function select(state, index, autoplay, effects) {
    cancelPending(state, effects);
    state.index = clampIndex(state.count, index);
    state.stoppedAtBoundary = false;
    effects.push({ type: 'load', index: state.index, autoplay });
  }
  function restart(state, effects) {
    cancelPending(state, effects);
    state.stoppedAtBoundary = false;
    effects.push({ type: 'restart' });
  }
  function reduce(previous, event) {
    const state = { ...previous };
    const effects = [];
    const hasNext = state.index < state.count - 1;
    switch (event.type) {
      case 'select':
        select(state, event.index, Boolean(event.autoplay), effects);
        break;
      case 'togglePlay':
        if (state.pendingAdvance) {
          // Play/pause during an inspection pause cancels the automatic advance.
          cancelPending(state, effects);
          state.stoppedAtBoundary = true;
          effects.push({ type: 'stoppedAtBoundary' });
        } else if (!event.audioPaused) {
          effects.push({ type: 'pause' });
        } else if (state.stoppedAtBoundary && hasNext) {
          select(state, state.index + 1, true, effects);
        } else {
          effects.push({ type: 'play' });
        }
        break;
      case 'replay':
        restart(state, effects);
        break;
      case 'next': {
        const now = Number(event.now);
        const skipSection = now - state.lastNextAt < DOUBLE_NEXT_MS;
        state.lastNextAt = now;
        const sectionStart = skipSection ? state.sectionStarts.find((start) => start > state.index) : undefined;
        select(state, sectionStart ?? state.index + 1, !event.audioPaused, effects);
        break;
      }
      case 'previous': {
        const now = Number(event.now);
        const justStarted = typeof event.elapsed === 'number' && event.elapsed < PREVIOUS_GRACE_SECONDS;
        const moveBack = justStarted || now - state.lastPreviousAt < DOUBLE_PREVIOUS_MS;
        state.lastPreviousAt = now;
        if (moveBack) select(state, state.index - 1, true, effects);
        else restart(state, effects);
        break;
      }
      case 'modeChanged':
        state.mode = event.mode === 'continuous' ? 'continuous' : 'manual';
        if (state.pendingAdvance && state.mode !== 'continuous') {
          cancelPending(state, effects);
          state.stoppedAtBoundary = true;
          effects.push({ type: 'stoppedAtBoundary' });
        }
        break;
      case 'ended': {
        const seconds = Number(event.pauseSeconds) || 0;
        if (state.mode === 'continuous' && hasNext) {
          if (seconds > 0) {
            state.pendingAdvance = true;
            effects.push({ type: 'scheduleAdvance', seconds });
          } else {
            select(state, state.index + 1, true, effects);
          }
        } else {
          state.stoppedAtBoundary = true;
          effects.push({ type: 'stoppedAtBoundary' });
        }
        break;
      }
      case 'advanceDue':
        if (state.pendingAdvance) {
          state.pendingAdvance = false;
          select(state, state.index + 1, true, effects);
        }
        break;
      default:
        throw new Error(`Unknown navigation event: ${event.type}`);
    }
    return { state, effects };
  }
  return { create, reduce, DOUBLE_PREVIOUS_MS, DOUBLE_NEXT_MS, PREVIOUS_GRACE_SECONDS };
})();
