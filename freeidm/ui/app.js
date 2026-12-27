'use strict';

/* ── helpers ──────────────────────────────────────────────────────── */
const $ = (id) => document.getElementById(id);
const api = () => window.pywebview.api;

function bytes(n) {
  if (n === null || n === undefined || n < 0) return '—';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, v = Number(n);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (v < 10 && i > 0 ? v.toFixed(1) : Math.round(v)) + ' ' + u[i];
}
function speed(n) { return !n || n < 1 ? '—' : bytes(n) + '/s'; }
function eta(s) {
  if (s === null || s === undefined || s < 0) return '—';
  s = Math.round(s);
  if (s < 60) return s + 's';
  if (s < 3600) return Math.floor(s / 60) + 'm ' + (s % 60) + 's';
  return Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm';
}
function dur(s) {
  if (!s) return '';
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(x).padStart(2, '0');
}
function esc(t) {
  const d = document.createElement('div');
  d.textContent = t === null || t === undefined ? '' : String(t);
  return d.innerHTML;
}

let bannerTimer = null;
function banner(msg, kind = 'error', ms = 6000) {
  const el = $('banner');
  el.textContent = msg;
  el.className = 'banner ' + (kind === 'error' ? '' : kind);
  clearTimeout(bannerTimer);
  if (ms) bannerTimer = setTimeout(() => el.classList.add('hidden'), ms);
}
function hideBanner() { $('banner').classList.add('hidden'); clearTimeout(bannerTimer); }

/* ── rendering ────────────────────────────────────────────────────── */
const STATUS_TEXT = {
  queued: 'Queued', probing: 'Preparing', downloading: 'Downloading',
  merging: 'Processing', paused: 'Paused', done: 'Completed',
  failed: 'Failed', cancelled: 'Cancelled',
};
const cards = new Map();
let selectedId = null;
let lastItems = [];

function makeCard(it) {
  const el = document.createElement('div');
  el.className = 'card';
  el.innerHTML = `
    <div class="thumb" data-thumb></div>
    <div class="card-main">
      <div class="card-title" data-title></div>
      <div class="bar" data-bar><i></i></div>
      <div class="card-sub" data-sub></div>
    </div>
    <div class="card-actions" data-actions></div>`;
  const inActions = (e) => !!e.target.closest('[data-actions]');
  el.addEventListener('click', (e) => { if (!inActions(e)) selectCard(it.id); });
  el.addEventListener('dblclick', (e) => { if (!inActions(e)) doAction('openfile', it.id); });
  el.addEventListener('contextmenu', (e) => {
    if (inActions(e)) return;
    e.preventDefault();
    selectCard(it.id);
    openCtx(e.clientX, e.clientY, it.id);
  });
  cards.set(it.id, el);
  return el;
}

function selectCard(id) {
  selectedId = id;
  for (const [cid, el] of cards) el.classList.toggle('selected', cid === selectedId);
}

const ACTIVE = ['downloading', 'queued', 'probing', 'merging'];

/* ── right-click menu ─────────────────────────────────────────────── */
function closeCtx() { $('ctx').classList.add('hidden'); }

function placeCtx(x, y) {
  const ctx = $('ctx');
  ctx.classList.remove('hidden');
  ctx.style.left = '0px';
  ctx.style.top = '0px';
  const r = ctx.getBoundingClientRect();
  ctx.style.left = Math.max(6, Math.min(x, window.innerWidth - r.width - 8)) + 'px';
  ctx.style.top = Math.max(6, Math.min(y, window.innerHeight - r.height - 8)) + 'px';
}

function buildCtx(rows) {
  const ctx = $('ctx');
  ctx.innerHTML = '';
  for (const r of rows) {
    if (!r) { ctx.appendChild(document.createElement('hr')); continue; }
    const b = document.createElement('button');
    b.textContent = r.label;
    if (r.danger) b.className = 'danger';
    b.disabled = !!r.disabled;
    // stop the bubble: an item that rebuilds the menu detaches this button,
    // and the outside-click handler would then read it as a click outside.
    b.onclick = (ev) => { ev.stopPropagation(); r.onClick(); };
    ctx.appendChild(b);
  }
}

function openCtx(x, y, id) {
  const it = lastItems.find((i) => i.id === id);
  if (!it) return;
  const done = it.status === 'done';
  const active = ACTIVE.includes(it.status);
  const failed = it.status === 'failed' || it.status === 'cancelled';
  const run = (act) => () => { closeCtx(); doAction(act, id); };

  buildCtx([
    { label: 'Open file', disabled: !done, onClick: run('openfile') },
    { label: 'Open folder', onClick: run('open') },
    { label: 'Copy link', onClick: run('copy') },
    null,
    active ? { label: 'Pause', onClick: run('pause') }
           : { label: 'Resume', disabled: done, onClick: run('resume') },
    { label: 'Retry', disabled: !failed, onClick: run('retry') },
    null,
    { label: 'Remove from list', onClick: run('remove') },
    { label: 'Delete file from disk', danger: true, disabled: !done,
      onClick: () => confirmDelete(id, it.title) },
  ]);
  placeCtx(x, y);
}

function confirmDelete(id, title) {
  // Deleting is irreversible, so ask - but in the menu, not a native dialog.
  buildCtx([
    { label: 'Delete ' + (title || 'this file').slice(0, 28) + '?', disabled: true,
      onClick: () => {} },
    { label: 'Yes, delete it from disk', danger: true,
      onClick: () => { closeCtx(); doAction('removefile', id); } },
    { label: 'Cancel', onClick: closeCtx },
  ]);
}

function actionsFor(it) {
  const b = [];
  if (it.status === 'downloading' || it.status === 'queued' || it.status === 'probing'
      || it.status === 'merging') {
    b.push(['pause', '❚❚', 'Pause']);
  } else if (it.status === 'paused') {
    b.push(['resume', '▶', 'Resume']);
  } else if (it.status === 'failed' || it.status === 'cancelled') {
    b.push(['retry', '↻', 'Retry']);
  }
  if (it.status === 'done') b.push(['open', '📂', 'Open folder']);
  b.push(['remove', '✕', 'Remove']);
  return b;
}

function paintCard(el, it) {
  const thumb = el.querySelector('[data-thumb]');
  if (it.thumbnail && thumb.tagName !== 'IMG') {
    const img = document.createElement('img');
    img.className = 'thumb'; img.src = it.thumbnail; img.alt = '';
    img.setAttribute('data-thumb', '');
    img.onerror = () => { img.replaceWith(Object.assign(document.createElement('div'),
      { className: 'thumb', textContent: '📄' })); };
    thumb.replaceWith(img);
  } else if (!it.thumbnail && thumb.tagName !== 'IMG' && !thumb.textContent) {
    thumb.textContent = it.kind === 'media' ? '🎬' : '📄';
  }

  const title = el.querySelector('[data-title]');
  if (title.textContent !== it.title) title.textContent = it.title;

  const bar = el.querySelector('[data-bar]');
  const fill = bar.firstElementChild;
  const indet = (it.status === 'probing' || it.status === 'merging'
                 || (it.status === 'downloading' && !it.total));
  bar.classList.toggle('indet', indet);
  bar.classList.toggle('ok', it.status === 'done');
  bar.classList.toggle('bad', it.status === 'failed' || it.status === 'cancelled');
  fill.style.width = (it.status === 'done' ? 100 : (indet ? 35 : it.percent)) + '%';

  const tags = [];
  if (it.audio_only) tags.push('<span class="tag audio">MP3</span>');
  else if (it.kind === 'media') tags.push(`<span class="tag media">${esc(it.format_label || 'video')}</span>`);
  else tags.push('<span class="tag">FILE</span>');
  if (it.kind === 'direct' && it.connections > 1 && it.status === 'downloading')
    tags.push(`<span class="tag">${it.connections}×</span>`);

  let line;
  if (it.status === 'failed') {
    line = `<span class="card-err" title="${esc(it.error)}">${esc(it.error || 'Failed')}</span>`;
  } else if (it.status === 'done') {
    line = `${tags.join('')}<span>${bytes(it.total)}</span><span>·</span><span>Completed</span>`;
  } else if (it.status === 'downloading') {
    line = `${tags.join('')}<span>${bytes(it.downloaded)} / ${bytes(it.total)}</span>`
         + `<span>·</span><span>${speed(it.speed)}</span>`
         + `<span>·</span><span>${eta(it.eta)} left</span>`;
  } else {
    line = `${tags.join('')}<span>${STATUS_TEXT[it.status] || it.status}</span>`
         + (it.total ? `<span>·</span><span>${bytes(it.total)}</span>` : '');
  }
  const sub = el.querySelector('[data-sub]');
  if (sub.innerHTML !== line) sub.innerHTML = line;

  const want = actionsFor(it).map((a) => a[0]).join(',');
  const acts = el.querySelector('[data-actions]');
  if (acts.dataset.sig !== want) {
    acts.dataset.sig = want;
    acts.innerHTML = '';
    for (const [act, glyph, tip] of actionsFor(it)) {
      const b = document.createElement('button');
      b.className = 'icon-btn'; b.textContent = glyph; b.title = tip;
      b.onclick = () => doAction(act, it.id);
      acts.appendChild(b);
    }
  }
  el.className = 'card'
    + (it.status === 'done' ? ' done' : it.status === 'failed' ? ' failed' : '')
    + (it.id === selectedId ? ' selected' : '');
}

function render(state) {
  const list = $('list'), items = state.items;
  lastItems = items;
  if (selectedId && !items.some((i) => i.id === selectedId)) selectedId = null;
  $('btn-retry-all').classList.toggle('hidden', !state.stats.failed);
  $('empty').classList.toggle('hidden', items.length > 0);
  list.classList.toggle('hidden', items.length === 0);

  const seen = new Set();
  let prev = null;
  for (const it of items) {
    seen.add(it.id);
    let el = cards.get(it.id);
    if (!el) { el = makeCard(it); }
    paintCard(el, it);
    // keep DOM order in sync with queue order
    const after = prev ? prev.nextSibling : list.firstChild;
    if (el !== after) list.insertBefore(el, after);
    prev = el;
  }
  for (const [id, el] of cards) {
    if (!seen.has(id)) { el.remove(); cards.delete(id); }
  }

  const s = state.stats;
  $('stat-speed').textContent = s.active ? speed(s.speed) : '—';
  const parts = [];
  if (s.active) parts.push(s.active + ' active');
  if (s.queued) parts.push(s.queued + ' queued');
  if (s.done) parts.push(s.done + ' done');
  if (s.failed) parts.push(s.failed + ' failed');
  $('stat-counts').textContent = parts.length ? parts.join(' · ') : 'idle';
}

/* ── actions ──────────────────────────────────────────────────────── */
async function doAction(act, id) {
  try {
    if (act === 'remove') await api().remove(id);
    else if (act === 'pause') await api().pause(id);
    else if (act === 'resume') await api().resume(id);
    else if (act === 'retry') {
      banner('Retrying…', 'busy', 2500);
      await api().retry(id);
    }
    else if (act === 'open') await api().open_folder(id);
    else if (act === 'openfile') {
      const ok = await api().open_file(id);
      if (!ok) banner('That file is not on disk yet.', 'info', 2500);
    } else if (act === 'copy') {
      const ok = await api().copy_link(id);
      banner(ok ? 'Link copied.' : 'Could not copy the link.',
             ok ? 'info' : 'error', 2000);
    } else if (act === 'removefile') {
      await api().remove(id, true);
      banner('File deleted.', 'info', 2500);
    }
    tick();
  } catch (e) { banner(String(e)); }
}

function urlValue() { return $('url').value.trim(); }

async function quickDownload() {
  const url = urlValue();
  if (!url) { banner('Paste a link into the box first.', 'info', 3000); $('url').focus(); return; }
  const q = $('quick-quality').value;
  $('btn-quick').disabled = true;
  banner('Reading link…', 'busy', 0);
  try {
    const res = await api().quick_add(url, q === 'audio' ? null : q, q === 'audio');
    if (res.kind === 'playlist') { hideBanner(); openPlaylist(res); }
    else { hideBanner(); $('url').value = ''; }
    tick();
  } catch (e) { banner(String(e && e.message ? e.message : e)); }
  finally { $('btn-quick').disabled = false; }
}

async function fetchFormats() {
  const url = urlValue();
  if (!url) { banner('Paste a link into the box first.', 'info', 3000); $('url').focus(); return; }
  $('btn-fetch').disabled = true;
  banner('Reading link…', 'busy', 0);
  try {
    const info = await api().probe(url);
    hideBanner();
    if (info.kind === 'playlist') openPlaylist(info);
    else if (info.kind === 'direct') { openDirect(info); }
    else openPicker(info);
  } catch (e) { banner(String(e && e.message ? e.message : e)); }
  finally { $('btn-fetch').disabled = false; }
}

/* ── format picker ────────────────────────────────────────────────── */
let pickInfo = null;

function openPicker(info) {
  pickInfo = info;
  $('pick-title').textContent = info.title;
  const bits = [info.site, info.duration ? dur(info.duration) : null]
    .filter(Boolean).join(' · ');
  $('pick-sub').textContent = bits;
  const th = $('pick-thumb');
  if (info.thumbnail) { th.src = info.thumbnail; th.classList.remove('hidden'); }
  else th.classList.add('hidden');

  const box = $('pick-formats');
  box.innerHTML = '';
  if (!info.formats.length) {
    box.innerHTML = '<div class="hint" style="padding:14px">No formats found for this link.</div>';
  }
  const vids = info.formats.filter((f) => f.kind === 'video').reverse();
  const auds = info.formats.filter((f) => f.kind !== 'video');
  for (const f of vids.concat(auds)) {
    const b = document.createElement('button');
    b.className = 'fmt';
    const size = f.filesize ? (f.estimated ? '~' : '') + bytes(f.filesize) : '—';
    b.innerHTML = `<span class="fmt-q">${esc(f.label)}</span>`
      + `<span class="fmt-note">${esc(f.ext.toUpperCase())}`
      + (f.vcodec ? ' · ' + esc(f.vcodec) : '')
      + (f.abr ? ' · ' + Math.round(f.abr) + ' kbps' : '')
      + ` · ${esc(f.note)}</span>`
      + `<span class="fmt-size">${size}</span>`;
    b.onclick = () => chooseFormat(f);
    box.appendChild(b);
  }
  $('pick-hint').textContent = 'Sizes above 1080p are estimates';
  $('picker').classList.remove('hidden');
}

async function chooseFormat(f) {
  closePicker();
  try {
    await api().add(pickInfo, f.id, f.label, f.kind === 'audio');
    $('url').value = '';
    tick();
  } catch (e) { banner(String(e)); }
}

async function openDirect(info) {
  try {
    await api().add(info, null, '', false);
    $('url').value = '';
    tick();
  } catch (e) { banner(String(e)); }
}

function closePicker() { $('picker').classList.add('hidden'); }

/* ── playlist picker ──────────────────────────────────────────────── */
let plInfo = null;

function openPlaylist(info) {
  plInfo = info;
  $('plist-title').textContent = info.title;
  $('plist-sub').textContent = info.count + ' items';
  const box = $('plist-items');
  box.innerHTML = '';
  info.entries.forEach((e, i) => {
    const row = document.createElement('label');
    row.className = 'pl-item';
    row.innerHTML = `<input type="checkbox" checked>`
      + `<span class="pl-num">${i + 1}</span>`
      + `<span class="pl-title">${esc(e.title)}</span>`
      + `<span class="pl-dur">${dur(e.duration)}</span>`;
    row.querySelector('input').onchange = updatePlCount;
    box.appendChild(row);
  });
  updatePlCount();
  $('plist').classList.remove('hidden');
}
function plChecks() { return Array.from($('plist-items').querySelectorAll('input')); }
function updatePlCount() {
  const n = plChecks().filter((c) => c.checked).length;
  $('plist-count').textContent = n + ' of ' + plChecks().length + ' selected';
  $('plist-add').disabled = n === 0;
}
async function addPlaylist() {
  const q = $('plist-quality').value;
  const urls = plInfo.entries.filter((_, i) => plChecks()[i].checked).map((e) => e.url);
  $('plist').classList.add('hidden');
  banner(`Queueing ${urls.length} item(s)…`, 'busy', 0);
  try {
    const r = await api().add_many(urls, q === 'audio' ? null : q, q === 'audio');
    if (r.failed) banner(`${r.added} queued, ${r.failed} could not be read`, 'info');
    else hideBanner();
    $('url').value = '';
    tick();
  } catch (e) { banner(String(e)); }
}

/* ── settings ─────────────────────────────────────────────────────── */
const SET_MAP = {
  's-dir': 'download_dir', 's-categorize': 'categorize', 's-template': 'filename_template',
  's-concurrent': 'max_concurrent', 's-connections': 'connections', 's-retries': 'retries',
  's-quality': 'default_quality', 's-audiofmt': 'audio_format',
  's-sponsor': 'sponsorblock', 's-subs': 'subtitles', 's-sublangs': 'subtitle_langs',
  's-meta': 'embed_metadata', 's-chapters': 'embed_chapters',
  's-clip': 'clipboard_watch', 's-cookies': 'cookies_browser', 's-proxy': 'proxy',
  's-tray': 'close_to_tray', 's-notify': 'notify_on_complete',
};

async function openSettings() {
  const s = await api().get_settings();
  for (const [elId, key] of Object.entries(SET_MAP)) {
    const el = $(elId);
    if (el.type === 'checkbox') el.checked = !!s[key];
    else el.value = s[key] ?? '';
  }
  $('s-update-msg').textContent = '';
  $('settings').classList.remove('hidden');
}

async function saveSettings() {
  const out = {};
  for (const [elId, key] of Object.entries(SET_MAP)) {
    const el = $(elId);
    if (el.type === 'checkbox') out[key] = el.checked;
    else if (el.type === 'number') out[key] = parseInt(el.value, 10) || 0;
    else out[key] = el.value;
  }
  out.embed_thumbnail = out.embed_metadata;   // one switch drives both
  out.embed_subtitles = out.subtitles;
  try {
    await api().save_settings(out);
    $('settings').classList.add('hidden');
    $('quick-quality').value = out.default_quality;
    banner('Settings saved', 'info', 2200);
  } catch (e) { banner(String(e)); }
}

async function browseFolder() {
  const p = await api().choose_folder();
  if (p) $('s-dir').value = p;
}

async function updateYtdlp() {
  const msg = $('s-update-msg');
  $('s-update').disabled = true;
  msg.textContent = 'Updating…';
  try { msg.textContent = await api().update_ytdlp(); }
  catch (e) { msg.textContent = String(e); }
  finally { $('s-update').disabled = false; }
}

/* ── clipboard suggestion ─────────────────────────────────────────── */
let clipUrl = null;
function showClip(url) {
  if (url === clipUrl) return;
  clipUrl = url;
  if (!url) { $('clip').classList.add('hidden'); return; }
  $('clip-url').textContent = url;
  $('clip').classList.remove('hidden');
}
async function acceptClip() {
  const u = clipUrl;
  $('clip').classList.add('hidden');
  await api().dismiss_clipboard();
  clipUrl = null;
  $('url').value = u;
  quickDownload();
}
async function dismissClip() {
  $('clip').classList.add('hidden');
  clipUrl = null;
  await api().dismiss_clipboard();
}

/* ── drag and drop ────────────────────────────────────────────────── */
let dragDepth = 0;

function firstUrl(text) {
  return (text || '').split(/\r?\n/)
    .map((t) => t.trim())
    .find((t) => /^https?:\/\//i.test(t)) || '';
}

function initDragDrop() {
  const zone = $('dropzone');
  document.addEventListener('dragenter', (e) => {
    e.preventDefault(); dragDepth++; zone.classList.remove('hidden');
  });
  document.addEventListener('dragover', (e) => e.preventDefault());
  document.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) zone.classList.add('hidden');
  });
  document.addEventListener('drop', (e) => {
    e.preventDefault();
    dragDepth = 0;
    zone.classList.add('hidden');
    const dt = e.dataTransfer;
    const url = firstUrl(dt.getData('text/uri-list')) || firstUrl(dt.getData('text/plain'));
    if (!url) { banner('That is not a link.', 'info', 2500); return; }
    $('url').value = url;
    quickDownload();
  });
}

/* ── paste anywhere to download ───────────────────────────────────── */
function initPaste() {
  document.addEventListener('paste', (e) => {
    if (document.activeElement === $('url')) return;   // normal paste
    const url = firstUrl((e.clipboardData || {}).getData
      ? e.clipboardData.getData('text') : '');
    if (!url) return;
    e.preventDefault();
    $('url').value = url;
    quickDownload();
  });
}

/* ── keyboard ─────────────────────────────────────────────────────── */
function initKeys() {
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      for (const m of ['picker', 'plist', 'settings']) $(m).classList.add('hidden');
      closeCtx();
      return;
    }
    const el = document.activeElement || {};
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(el.tagName)) return;

    if ((e.ctrlKey && e.key.toLowerCase() === 'l') || e.key === '/') {
      e.preventDefault(); $('url').focus(); return;
    }
    if (!selectedId) return;
    const it = lastItems.find((i) => i.id === selectedId);
    if (!it) return;

    if (e.key === 'Delete') { e.preventDefault(); doAction('remove', selectedId); }
    else if (e.key === ' ') {
      e.preventDefault();
      doAction(ACTIVE.includes(it.status) ? 'pause' : 'resume', selectedId);
    } else if (e.key === 'Enter' && it.status === 'done') {
      e.preventDefault(); doAction('openfile', selectedId);
    }
  });
  document.addEventListener('click', (ev) => {
    if (!ev.target.closest('#ctx')) closeCtx();
  });
  window.addEventListener('blur', closeCtx);
  $('list').addEventListener('scroll', closeCtx);
}

/* ── polling ──────────────────────────────────────────────────────── */
let polling = false;
async function tick() {
  if (polling) return;
  polling = true;
  try {
    const st = await api().get_state();
    render(st);
    showClip(st.clipboard || null);
    const limitEl = $('limit');
    if (document.activeElement !== limitEl) limitEl.value = st.stats.limit_kb;
  } catch (e) { /* window closing */ }
  finally { polling = false; }
}

function loop() {
  tick();
  setTimeout(loop, 450);
}

/* ── wiring ───────────────────────────────────────────────────────── */
window.addEventListener('pywebviewready', async () => {
  $('btn-quick').onclick = quickDownload;
  $('btn-fetch').onclick = fetchFormats;
  $('btn-clear').onclick = () => { $('url').value = ''; $('url').focus(); };
  $('btn-settings').onclick = openSettings;
  $('btn-clear-done').onclick = async () => {
    const st = await api().get_state();
    const n = st.items.filter((i) => ['done', 'cancelled'].includes(i.status)).length;
    if (!n) { banner('Nothing finished to clear.', 'info', 2500); return; }
    await api().clear_finished();
    tick();
  };

  $('url').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') (e.ctrlKey || e.shiftKey) ? fetchFormats() : quickDownload();
  });
  $('quick-quality').onchange = () => api().set_default_quality($('quick-quality').value);
  $('limit').onchange = () => api().set_speed_limit(parseInt($('limit').value, 10) || 0);

  $('pick-close').onclick = closePicker;
  $('pick-cancel').onclick = closePicker;
  $('plist-close').onclick = () => $('plist').classList.add('hidden');
  $('plist-cancel').onclick = () => $('plist').classList.add('hidden');
  $('plist-add').onclick = addPlaylist;
  $('plist-all').onclick = () => { plChecks().forEach((c) => c.checked = true); updatePlCount(); };
  $('plist-none').onclick = () => { plChecks().forEach((c) => c.checked = false); updatePlCount(); };

  $('set-close').onclick = () => $('settings').classList.add('hidden');
  $('set-cancel').onclick = () => $('settings').classList.add('hidden');
  $('set-save').onclick = saveSettings;
  $('s-browse').onclick = browseFolder;
  $('s-update').onclick = updateYtdlp;

  $('btn-retry-all').onclick = async () => {
    const n = await api().retry_all();
    banner(n ? `Requeued ${n} download${n === 1 ? '' : 's'}.` : 'Nothing to retry.',
           'info', 2500);
    tick();
  };
  $('clip-add').onclick = acceptClip;
  $('clip-dismiss').onclick = dismissClip;

  initDragDrop();
  initPaste();
  initKeys();

  const s = await api().get_settings();
  $('quick-quality').value = s.default_quality;
  $('url').focus();
  loop();
});
