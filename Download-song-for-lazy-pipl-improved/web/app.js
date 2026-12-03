(() => {
  'use strict';

  window.addEventListener('error', (e) => {
    window.__bootErr = `${e.message} @${e.lineno || 0}:${e.colno || 0}`;
  });
  const uiFinish = (window.uiFinish = window.uiFinish || { layout: 0, handler: 0, frames: 0 });

  const boot = () => {
if (window.__booting) return;
window.__booting = true;
const MAX_RENDERED_TRACKS = 300;
const GLASS_DEFAULTS = {
  blur: 18,
  depth: 12,
  strength: 90,
  chromaticAberration: 3
};

const state = {
  api: null,
  status: 'idle',
  counts: null,
  tracks: [],
  logLines: [],
  pointerFrame: 0,
  lastPointerEvent: null,
  pointerPasses: 0,
  pointerReached: false,
  gun: 0,
  redrawTimer: 0
};

const countFrame = () => {
  window.uiFinish.frames += 1;
  requestAnimationFrame(countFrame);
};
requestAnimationFrame(countFrame);

const els = {};
let wiredApi = null; // set once the channel is bound: boots are idempotent

function $(id) {
  return document.getElementById(id);
}

function cacheEls() {
  els.statusBadge = $('statusBadge');
  els.statusText = $('statusText');
  els.countsPill = $('countsPill');
  els.toastHost = $('toastHost');
  els.tabFileBtn = $('tabFileBtn');
  els.tabYandexBtn = $('tabYandexBtn');
  els.tabFile = $('tabFile');
  els.tabYandex = $('tabYandex');
  els.inputPath = $('inputPath');
  els.pickInputBtn = $('pickInputBtn');
  els.loadFileBtn = $('loadFileBtn');
  els.yandexInput = $('yandexInput');
  els.pasteYandexBtn = $('pasteYandexBtn');
  els.importYandexBtn = $('importYandexBtn');
  els.outputPath = $('outputPath');
  els.pickOutputBtn = $('pickOutputBtn');
  els.openOutputBtn = $('openOutputBtn');
  els.skipExisting = $('skipExisting');
  els.timeoutInput = $('timeoutInput');
  els.retriesInput = $('retriesInput');
  els.startBtn = $('startBtn');
  els.stopBtn = $('stopBtn');
  els.clearAllBtn = $('clearAllBtn');
  els.tracksList = $('tracksList');
  els.tracksCount = $('tracksCount');
  els.tracksNote = $('tracksNote');
  els.logOutput = $('logOutput');
  els.copyLogBtn = $('copyLogBtn');
  els.clearLogBtn = $('clearLogBtn');
  els.progressLabel = $('progressLabel');
  els.progressPercent = $('progressPercent');
  els.progressFill = $('progressFill');
  els.progressTrack = document.querySelector('.progress-track');
}

// ---------------------------
// Liquid glass (static CSS)
// ---------------------------
function redrawGlass(glass) {
  const glassBox = glass.querySelector('.glass-box');
  const content = glass.querySelector('.panel-content');
  if (!glassBox || !content) return;

  const rect = content.getBoundingClientRect();
  const width = Math.max(1, Math.round(rect.width));
  const height = Math.max(1, Math.round(rect.height));
  const key = `${width}x${height}`;
  // The layer fills the card (inset 0), so resizing it cannot re-enter
  // layout -> ResizeObserver: an unchanged size needs no work at all.
  if (glass.dataset.glassKey === key) return;
  glass.dataset.glassKey = key;

  glassBox.style.height = `${height}px`;
  glassBox.style.width = `${width}px`;
  // The refraction, rim and chromatic fringe are now static CSS gradients,
  // and the background is blurred once in .app-bg-image. A live SVG
  // backdrop-filter on six full cards used to drop the whole UI to ~1 fps.
}

function redrawAllGlass() {
  document.querySelectorAll('[data-glass]').forEach(redrawGlass);
}

// Supreme "gun": a higher --gun resumes animation (play state + duration)
// while a set of delayed calls switch it off. Any CSS on/off of glass-blur,
// background size or blob animation queues heavy frames; everything that
// can be deferred therefore rides on the gun.
function gunPulse(delays = [80, 260]) {
  state.gun += 1;
  const gun = String(state.gun);
  document.documentElement.style.setProperty('--gun', gun);
  delays.forEach((delay) => setTimeout(() => fireGun(gun), delay));
}

function fireGun(expected) {
  if (Number(expected) !== state.gun) return;
  document.documentElement.style.setProperty('--gun', '0');
}

function scheduleRedraw() {
  if (state.redrawTimer) return;
  state.redrawTimer = setTimeout(() => {
    state.redrawTimer = 0;
    redrawAllGlass();
    gunPulse();
  }, 180);
}

function initGlass() {
  const cards = document.querySelectorAll('[data-glass]');
  cards.forEach(redrawGlass);
  if (typeof ResizeObserver !== 'undefined') {
    // Cards only: the observed box must not be resized by the observer itself.
    const ro = new ResizeObserver(scheduleRedraw);
    cards.forEach((glass) => ro.observe(glass));
  }
  window.addEventListener('resize', scheduleRedraw);
}

// ---------------------------
// Pointer-reactive highlight
// ---------------------------
function setPointerVars(el, clientX, clientY, active) {
  const rect = el.getBoundingClientRect();
  const x = ((clientX - rect.left) / Math.max(rect.width, 1)) * 100;
  const y = ((clientY - rect.top) / Math.max(rect.height, 1)) * 100;
  el.style.setProperty('--mouse-x', `${Math.max(0, Math.min(100, x)).toFixed(2)}%`);
  el.style.setProperty('--mouse-y', `${Math.max(0, Math.min(100, y)).toFixed(2)}%`);
  el.style.setProperty('--pointer-active', active ? '1' : '0');
}

function handlePointerFrame() {
  state.pointerFrame = 0;
  const ev = state.lastPointerEvent;
  if (!ev) return;
  const x = ev.clientX;
  const y = ev.clientY;
  document.documentElement.style.setProperty('--mouse-x', `${(x / window.innerWidth) * 100}%`);
  document.documentElement.style.setProperty('--mouse-y', `${(y / window.innerHeight) * 100}%`);
  let touched = false;
  document.querySelectorAll('[data-glass]').forEach((glass) => {
    const rect = glass.getBoundingClientRect();
    const inside = x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom;
    if (inside) {
      setPointerVars(glass, x, y, true);
      touched = true;
    } else if (glass.style.getPropertyValue('--pointer-active') !== '0') {
      glass.style.setProperty('--pointer-active', '0');
    }
  });
  // Keep updating until the whole catalog has been rewritten once after load;
  // after that, only glass under the cursor and the glass that lost it are touched.
  if (!touched && !state.pointerReached) {
    const total = document.querySelectorAll('[data-glass]').length;
    if (state.pointerPasses >= total) {
      state.pointerReached = true;
    } else {
      state.pointerPasses += 1;
    }
  }
}

function initPointerEffects() {
  const onMove = (ev) => {
    state.lastPointerEvent = ev;
    if (!state.pointerFrame) {
      state.pointerFrame = window.requestAnimationFrame(handlePointerFrame);
    }
  };
  window.addEventListener('pointermove', onMove, { passive: true });
  window.addEventListener('pointerleave', () => {
    document.querySelectorAll('[data-glass]').forEach((glass) => {
      glass.style.setProperty('--pointer-active', '0');
    });
  });
  window.addEventListener('blur', () => {
    document.querySelectorAll('[data-glass]').forEach((glass) => {
      glass.style.setProperty('--pointer-active', '0');
    });
  });
}

// ---------------------------
// UI helpers
// ---------------------------
function escapeHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function normalizeLevel(level) {
  const l = String(level || 'info').toLowerCase();
  if (l === 'warn') return 'warning';
  if (l === 'ok' || l === 'success') return 'success';
  return l;
}

function statusLabel(status) {
  const s = String(status || 'idle').toLowerCase();
  const map = {
    idle: 'Готово',
    ready: 'Готово',
    running: 'В работе',
    loading: 'Загрузка',
    downloading: 'Загрузка',
    importing: 'Импорт',
    stopping: 'Остановка',
    done: 'Завершено',
    completed: 'Завершено',
    error: 'Ошибка',
    failed: 'Ошибка',
    stopped: 'Остановлено',
    cancelled: 'Остановлено'
  };
  return map[s] || status || 'Готово';
}

function setStatus(status) {
  state.status = String(status || 'idle').toLowerCase();
  const label = statusLabel(state.status);
  els.statusText.textContent = label;
  let badgeStatus = 'idle';
  if (['running', 'loading', 'downloading', 'importing'].includes(state.status)) badgeStatus = 'running';
  else if (['done', 'completed', 'ready'].includes(state.status)) badgeStatus = state.status === 'ready' ? 'idle' : 'done';
  else if (['error', 'failed'].includes(state.status)) badgeStatus = 'error';
  else if (['stopped', 'cancelled', 'stopping'].includes(state.status)) badgeStatus = 'stopped';
  els.statusBadge.setAttribute('data-status', badgeStatus);
}

function updateCounts(counts) {
  state.counts = counts || state.counts;
  const c = state.counts || {};
  const total = c.total ?? c.tracks ?? state.tracks.length ?? 0;
  const downloaded = c.downloaded ?? c.done ?? c.completed;
  const failed = c.failed ?? c.errors;
  let text = `Треки: ${total}`;
  if (downloaded !== undefined && failed !== undefined) {
    text = `Треки: ${total} • Готово: ${downloaded} • Ошибки: ${failed}`;
  } else if (downloaded !== undefined) {
    text = `Треки: ${total} • Готово: ${downloaded}`;
  }
  els.countsPill.textContent = text;
  els.tracksCount.textContent = String(total ?? state.tracks.length ?? 0);
}

function showToast(message, level) {
  const lvl = normalizeLevel(level);
  const toast = document.createElement('div');
  toast.className = `toast toast-${lvl}`;
  toast.textContent = String(message ?? '');
  while (els.toastHost.children.length >= 2) {
    els.toastHost.firstElementChild?.remove();
  }
  els.toastHost.appendChild(toast);
  const ttl = 3200;
  setTimeout(() => {
    toast.classList.add('removing');
    setTimeout(() => toast.remove(), 200);
  }, ttl);
}

function formatDuration(value) {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'number' && Number.isFinite(value)) {
    const total = Math.max(0, Math.round(value));
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, '0')}`;
  }
  const str = String(value);
  if (/^\d+:\d{2}$/.test(str)) return str;
  const num = Number(str);
  if (Number.isFinite(num)) return formatDuration(num);
  return str;
}

function getTrackName(track) {
  if (!track) return 'Без названия';
  return (
    track.display_name ||
    track.displayName ||
    track.title ||
    track.name ||
    [track.artist, track.track].filter(Boolean).join(' - ') ||
    'Без названия'
  );
}

function renderTracks(items) {
  state.tracks = Array.isArray(items) ? items : [];
  const total = state.tracks.length;
  els.tracksCount.textContent = String(total);
  if (!total) {
    els.tracksList.innerHTML = '<div class="empty-state" id="tracksEmpty">Список треков пуст</div>';
    els.tracksNote.hidden = true;
    els.tracksNote.textContent = '';
    updateCounts(state.counts || { total: 0 });
    return;
  }

  const limit = Math.min(total, MAX_RENDERED_TRACKS);
  const frag = document.createDocumentFragment();
  for (let i = 0; i < limit; i += 1) {
    const t = state.tracks[i] || {};
    const row = document.createElement('div');
    row.className = 'track-row';
    row.setAttribute('role', 'listitem');

    const idx = document.createElement('span');
    idx.className = 'track-index';
    idx.textContent = String(i + 1);

    const name = document.createElement('span');
    name.className = 'track-name';
    name.title = getTrackName(t);
    name.textContent = getTrackName(t);

    const dur = document.createElement('span');
    dur.className = 'track-duration';
    dur.textContent = formatDuration(t.duration ?? t.length ?? t.time);

    row.append(idx, name, dur);
    frag.appendChild(row);
  }

  els.tracksList.innerHTML = '';
  els.tracksList.appendChild(frag);

  if (total > limit) {
    els.tracksNote.hidden = false;
    els.tracksNote.textContent = `Показаны первые ${limit} из ${total} треков для сохранения производительности.`;
  } else {
    els.tracksNote.hidden = true;
    els.tracksNote.textContent = '';
  }

  if (!state.counts) updateCounts({ total });
}

function appendLog(message, level) {
  if (String(level || '').toLowerCase() === 'clear') {
    clearLogUI();
    return;
  }
  const lvl = normalizeLevel(level);
  const line = String(message ?? '');
  state.logLines.push({ message: line, level: lvl });
  const div = document.createElement('span');
  div.className = `log-line level-${lvl}`;
  div.textContent = line + '\n';
  els.logOutput.appendChild(div);
  els.logOutput.scrollTop = els.logOutput.scrollHeight;
}

function setLog(lines) {
  state.logLines = [];
  els.logOutput.textContent = '';
  if (Array.isArray(lines)) {
    lines.forEach((l) => {
      if (l && typeof l === 'object') appendLog(l.message ?? l.text ?? '', l.level ?? 'info');
      else appendLog(l, 'info');
    });
  } else if (typeof lines === 'string') {
    els.logOutput.textContent = lines;
    state.logLines = lines ? [{ message: lines, level: 'info' }] : [];
  }
}

function clearLogUI() {
  state.logLines = [];
  els.logOutput.textContent = '';
}

function setProgress(value, label) {
  let v = Number(value);
  if (!Number.isFinite(v)) v = 0;
  // Backend sends 0-100; only treat genuine fractions as 0-1.
  if (v > 0 && v < 1) v = v * 100;
  v = Math.max(0, Math.min(100, v));
  const pct = Math.round(v);
  els.progressFill.style.width = `${v}%`;
  els.progressPercent.textContent = `${pct}%`;
  const text = label ? String(label) : (pct === 0 ? 'Ожидание' : 'Выполнение');
  els.progressLabel.textContent = text;
  if (els.progressTrack) {
    els.progressTrack.setAttribute('aria-valuenow', String(pct));
    els.progressTrack.setAttribute('aria-label', text);
  }
}

function applyState(payload) {
  if (!payload || typeof payload !== 'object') return;
  if (payload.status) setStatus(payload.status);
  if (payload.counts) updateCounts(payload.counts);
  if (payload.options) applyOptions(payload.options);
  if (Array.isArray(payload.tracks)) renderTracks(payload.tracks);
  if (payload.log !== undefined) setLog(payload.log);
  if (payload.progress !== undefined) {
    setProgress(payload.progress, payload.progressLabel || payload.label || '');
  }
}

function applyOptions(options) {
  const o = options || {};
  if (o.inputPath !== undefined && o.inputPath !== null) els.inputPath.value = String(o.inputPath);
  if (o.outputPath !== undefined && o.outputPath !== null) els.outputPath.value = String(o.outputPath);
  if (o.yandexInput !== undefined && o.yandexInput !== null) els.yandexInput.value = String(o.yandexInput);
  if (o.skipExisting !== undefined) els.skipExisting.checked = Boolean(o.skipExisting);
  if (o.timeout !== undefined && o.timeout !== null && o.timeout !== '') els.timeoutInput.value = String(o.timeout);
  if (o.retries !== undefined && o.retries !== null && o.retries !== '') els.retriesInput.value = String(o.retries);
}

function getOptions() {
  return {
    inputPath: els.inputPath.value.trim(),
    outputPath: els.outputPath.value.trim(),
    yandexInput: els.yandexInput.value,
    skipExisting: !!els.skipExisting.checked,
    timeout: Number.parseInt(els.timeoutInput.value, 10) || 0,
    retries: Number.parseInt(els.retriesInput.value, 10) || 0
  };
}

function syncOptions() {
  if (state.api && typeof state.api.setOptions === 'function') {
    try {
      state.api.setOptions(getOptions());
    } catch (err) {
      console.warn('setOptions failed', err);
    }
  }
}

// ---------------------------
// API wiring
// ---------------------------
function safeApiCall(fnName, ...args) {
  const api = state.api;
  const fn = api && api[fnName];
  if (typeof fn !== 'function') {
    showToast(`API недоступен: ${fnName}`, 'warning');
    return;
  }
  try {
    const result = fn.apply(api, args);
    return result;
  } catch (err) {
    console.error(fnName, err);
    showToast(`Ошибка вызова ${fnName}: ${err.message || err}`, 'error');
  }
}

function wireSignals(api) {
  const connect = (name, handler) => {
    const sig = api && api[name];
    if (sig && typeof sig.connect === 'function') {
      try {
        sig.connect(handler);
      } catch (err) {
        console.warn('Signal connect failed', name, err);
      }
    }
  };

  connect('log', (message, level) => appendLog(message, level));
  connect('progress', (value, label) => setProgress(value, label));
  connect('state', (status, counts) => {
    if (status !== undefined) setStatus(status);
    if (counts !== undefined) updateCounts(counts);
  });
  connect('tracks', (items) => renderTracks(items));
  connect('toast', (message, level) => showToast(message, level));
  connect('inputPicked', (path) => {
    els.inputPath.value = String(path || '');
    syncOptions();
  });
  connect('outputPicked', (path) => {
    els.outputPath.value = String(path || '');
    syncOptions();
  });
  connect('yandexPasted', (text) => {
    els.yandexInput.value = String(text || '');
    syncOptions();
    showToast('Текст вставлен из буфера обмена', 'success');
  });
}

function initQWebChannel() {
  if (typeof QWebChannel === 'undefined' || typeof qt === 'undefined' || !qt.webChannelTransport) {
    console.warn('QWebChannel/qt transport not available. Running in browser preview mode.');
    setStatus('idle');
    setProgress(0, 'Ожидание (без API)');
    showToast('Интерфейс запущен без QWebChannel. API недоступен.', 'warning');
    return;
  }

  try {
    new QWebChannel(qt.webChannelTransport, (channel) => {
      window.api = channel.objects.api;
      state.api = window.api;
      wiredApi = window.api;
      wireSignals(state.api);

      if (state.api && typeof state.api.getState === 'function') {
        try {
          state.api.getState((payload) => {
            applyState(payload);
            syncOptions();
          });
        } catch (err) {
          console.warn('getState failed', err);
        }
      } else {
        syncOptions();
      }
      showToast('Подключено к API', 'success');
    });
  } catch (err) {
    console.error('QWebChannel init failed', err);
    showToast('Не удалось подключиться к QWebChannel', 'error');
  }
}

// ---------------------------
// Events
// ---------------------------
function bindEvents() {
  const activateTab = (name) => {
    const fileActive = name === 'file';
    els.tabFileBtn.classList.toggle('is-active', fileActive);
    els.tabYandexBtn.classList.toggle('is-active', !fileActive);
    els.tabFileBtn.setAttribute('aria-selected', String(fileActive));
    els.tabYandexBtn.setAttribute('aria-selected', String(!fileActive));
    els.tabFile.hidden = !fileActive;
    els.tabYandex.hidden = fileActive;
    const target = fileActive ? els.inputPath : els.yandexInput;
    if (target) target.focus();
    // The card grows, the ListboxObserver re-renders its glass, the blob
    // animation restarts: all of it rides on the gun.
    scheduleRedraw();
  };
  els.tabFileBtn.addEventListener('click', () => activateTab('file'));
  els.tabYandexBtn.addEventListener('click', () => activateTab('yandex'));

  els.pickInputBtn.addEventListener('click', () => safeApiCall('pickInput'));
  els.loadFileBtn.addEventListener('click', () => {
    const path = els.inputPath.value.trim();
    syncOptions();
    safeApiCall('loadFile', path);
  });

  els.pasteYandexBtn.addEventListener('click', async () => {
    // Prefer the native Qt clipboard bridge: it works on file:// pages where
    // navigator.clipboard.readText() is often blocked.
    if (state.api && typeof state.api.pasteYandex === 'function') {
      safeApiCall('pasteYandex');
      return;
    }
    if (navigator.clipboard && typeof navigator.clipboard.readText === 'function') {
      try {
        const text = await navigator.clipboard.readText();
        if (typeof text === 'string') {
          els.yandexInput.value = text;
          syncOptions();
          showToast('Текст вставлен из буфера обмена', 'info');
          return;
        }
      } catch (err) {
        console.warn('Clipboard read failed', err);
      }
    }
    showToast('Буфер обмена недоступен. Используйте Ctrl+V.', 'warning');
    els.yandexInput.focus();
  });

  els.importYandexBtn.addEventListener('click', () => {
    const text = els.yandexInput.value;
    syncOptions();
    safeApiCall('importYandex', text);
  });

  els.pickOutputBtn.addEventListener('click', () => safeApiCall('pickOutput'));
  els.openOutputBtn.addEventListener('click', () => safeApiCall('openOutput'));

  els.startBtn.addEventListener('click', () => {
    syncOptions();
    safeApiCall('start');
  });
  els.stopBtn.addEventListener('click', () => safeApiCall('stop'));

  els.clearAllBtn.addEventListener('click', () => {
    // "Clear" in download panel: clear all per spec naming? buttons include Clear. Use api.clear('all')
    // Also clear local UI promptly for responsiveness; backend state will follow.
    safeApiCall('clear', 'all');
  });

  els.clearLogBtn.addEventListener('click', () => {
    safeApiCall('clear', 'log');
    clearLogUI();
  });

  els.copyLogBtn.addEventListener('click', async () => {
    safeApiCall('copyLog');
    // Also try local clipboard for convenience; selection/Ctrl+C still works regardless.
    const text = els.logOutput.innerText || els.logOutput.textContent || '';
    if (text && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      try {
        await navigator.clipboard.writeText(text);
        showToast('Лог скопирован', 'success');
        return;
      } catch (_) {
        // ignore, api.copyLog may handle it
      }
    }
  });

  const optionInputs = [els.inputPath, els.outputPath, els.yandexInput, els.skipExisting, els.timeoutInput, els.retriesInput];
  optionInputs.forEach((el) => {
    const evt = el.type === 'checkbox' ? 'change' : 'change';
    el.addEventListener(evt, () => syncOptions());
  });
  // Also sync text inputs on blur for safety
  [els.inputPath, els.outputPath].forEach((el) => el.addEventListener('blur', syncOptions));

  // Ctrl+C in log is native; ensure log is focusable and selectable.
  els.logOutput.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c') {
      // native copy, nothing to prevent
    }
  });
}

function initDefaults() {
  setStatus('idle');
  setProgress(0, 'Ожидание');
  renderTracks([]);
  clearLogUI();
  updateCounts({ total: 0 });
}

function finishLoading() {
  const root = document.documentElement;
  if (!root.classList.contains('is-loading')) return;
  // Every style switch below re-renders all cards. Holding the gun during a
  // whole frame pass (not a same-frame rewrite) is what has proven reliable
  // here, so the class changes happen one task apart. A timeout drives this
  // instead of requestAnimationFrame: frames are throttled hard while the
  // window is occluded, and the load phase must never get stuck there.
  gunPulse([1200]);
  root.classList.add('ui-ready');
  // Drop the load-phase overrides only after the compositor committed its
  // style pass, so no single frame gets both the stable layout and the full
  // filter stack.
  setTimeout(() => {
    root.classList.remove('is-loading');
    setTimeout(() => {
      redrawAllGlass();
      gunPulse([120, 360, 900]);
    }, 60);
  }, 48);
}

function init() {
  if (wiredApi) return; // a restarted renderer re-binds from a clean slate
  cacheEls();
  initDefaults();
  bindEvents();
  initGlass();
  initPointerEffects();
  initQWebChannel();
  document.documentElement.setAttribute('data-native-boot', '');

  // Polish once fonts and layout settled: top the scroll container up so its
  // scrollbars never appear on the first frames, then mark the layout done
  // for the native probe (which shows the view and closes the splash).
  // Both a timeout and a frame path run: frames are throttled on a hidden
  // window, the timeout is not.
  let polished = false;
  const polish = () => {
    if (polished) return;
    polished = true;
    redrawAllGlass();
    document.querySelector('.app-main').scrollTop = 0;
    uiFinish.layout = 1;
    if (uiFinish.handler) uiFinish.handler();
    setTimeout(finishLoading, 160);
  };
  setTimeout(polish, 260);
  window.requestAnimationFrame(() => window.requestAnimationFrame(polish));
}

  init();
};

  // Exposed so the native boot handshake (desktop_app.py) can start the UI
  // again after a renderer restart, which drops every binding.
  window.__lazyPipBoot = boot;

  // Start only after the module body: the native handshake may call boot()
  // synchronously while this module is still running.
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    setTimeout(boot, 0);
  }
})();
