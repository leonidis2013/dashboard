// dashboard launcher: nav rail, iframe apps, printer strip, home tiles, alerts, blanking.
'use strict';

const $ = (id) => document.getElementById(id);
// Write HTML/text only when it changed. Updates arrive often (the printer every 1.5 s),
// and rebuilding identical markup makes the browser redo layout and paint for nothing.
function setHTML(el, html) { if (el.__html !== html) { el.__html = html; el.innerHTML = html; } }
function setText(el, text) { if (el.textContent !== text) el.textContent = text; }
let cfg = null;
let state = { page: 'home', screen_on: true, printer: {}, ha: {}, health: {}, cds: {} };
let ws = null;
let loadedVersion = null; // the app version this page was loaded from
const frames = {}; // app id -> { view, iframe, url }

// ---------------------------------------------------------------- config
async function loadConfig() {
  const r = await fetch('/api/launcher', { cache: 'no-store' });
  cfg = await r.json();
  buildNav();
  renderTiles();
  show(state.page, false);
  // Open "Keep loaded" apps in the background right away, so the first tap is instant and
  // they stay signed in and connected from then on.
  setTimeout(() => cfg.apps.filter((a) => a.keep_loaded).forEach(ensureFrame), 1500);
}

function allPages() {
  return [{ id: 'home', name: 'Home', icon: 'home' }, ...cfg.apps,
    ...(cfg.cds?.enabled ? [{ id: 'cds', name: 'CDs', icon: 'disc' }] : [])];
}


function buildNav() {
  const sb = $('settings-btn');
  sb.innerHTML = '<span class="light"></span>' + icon('settings', 'Settings') + '<span class="name">Settings</span>';
  sb.onclick = () => show('settings', true);
  const box = $('apps');
  box.innerHTML = '';
  for (const a of allPages()) {
    const b = document.createElement('button');
    b.className = 'app-btn';
    b.dataset.page = a.id;
    b.innerHTML = `<span class="light"></span>` + icon(a.icon, a.name) + `<span class="name">${esc(a.name)}</span>`;
    b.addEventListener('click', () => show(a.id, true));
    box.appendChild(b);
  }
  // Drop frames for apps that were removed or whose URL changed.
  for (const id of Object.keys(frames)) {
    const app = cfg.apps.find((a) => a.id === id);
    if (!app || app.url !== frames[id].url) dropFrame(id);
    else applyView(frames[id].iframe, app);
  }
  markHealth();
}

// ---------------------------------------------------------------- pages
function ensureFrame(app) {
  if (frames[app.id]) return frames[app.id];
  const view = document.createElement('div');
  view.className = 'view';
  const iframe = document.createElement('iframe');
  iframe.src = app.url;
  iframe.allow = 'fullscreen; autoplay; clipboard-read; clipboard-write';
  applyView(iframe, app);
  const off = document.createElement('div');
  off.className = 'offline';
  off.hidden = true;
  off.innerHTML = `<b>${esc(app.name)} is offline</b><span>Retrying automatically…</span>`;
  view.append(iframe, off);
  $('views').appendChild(view);
  // Remember whether the app was reachable when its page was loaded: only a page that
  // never loaded needs reloading later. Apps like Home Assistant and Fluidd reconnect
  // by themselves after a blip, and reloading them would throw away their state.
  frames[app.id] = { view, iframe, url: app.url, off, loadedDown: state.health[app.id] === false };
  applyHealth(app.id);
  return frames[app.id];
}

// View mode per app. Sites like Fluidd/Mainsail/Home Assistant pick their layout from the
// page width, so we render the frame at a chosen width and scale it to fill the screen:
//   auto    - the site sees the real width
//   mobile  - the site sees ~820 px (touch/mobile layout), scaled up
//   desktop - the site sees at least 1400 px (full layout), scaled down if the screen is smaller
const VIEW_WIDTH = { mobile: 820, desktop: 1400 };
function viewMode(app) {
  if (app.view) return app.view;
  if (app.type === 'printer') return 'mobile';   // Fluidd/Mainsail touch layout by default
  return (+app.zoom || 100) >= 150 ? 'mobile' : 'auto';   // settings from v1.7.0
}
function applyView(iframe, app, boxWidth) {
  const mode = viewMode(app);
  const w = boxWidth || $('views').clientWidth || innerWidth;
  let z = 1;
  if (mode === 'mobile') z = Math.max(1, w / VIEW_WIDTH.mobile);
  if (mode === 'desktop') z = Math.min(1, w / VIEW_WIDTH.desktop);
  iframe.dataset.view = mode;
  iframe.style.width = z === 1 ? '' : `${100 / z}%`;
  iframe.style.height = z === 1 ? '' : `${100 / z}%`;
  iframe.style.transform = z === 1 ? '' : `scale(${z})`;
  iframe.style.transformOrigin = '0 0';
}
window.addEventListener('resize', () => {
  if (!cfg) return;
  for (const [id, f] of Object.entries(frames)) {
    const app = cfg.apps.find((a) => a.id === id);
    if (app) applyView(f.iframe, app);
  }
});

function dropFrame(id) {
  const f = frames[id];
  if (!f) return;
  f.iframe.src = 'about:blank';
  f.view.remove();
  delete frames[id];
}

function show(page, fromUser) {
  if (!cfg) return;
  const pages = allPages();
  if (page !== 'settings' && !pages.some((p) => p.id === page)) page = 'home';
  const prev = state.page;
  state.page = page;

  $('view-home').classList.toggle('active', page === 'home');
  $('view-settings').classList.toggle('active', page === 'settings');
  $('view-cds').classList.toggle('active', page === 'cds');
  if (page === 'settings' && window.SETTINGS) SETTINGS.onShow();
  if (page === 'cds' && window.CDS) CDS.onShow();
  for (const app of cfg.apps) {
    if (app.id === page) ensureFrame(app);
    const f = frames[app.id];
    if (!f) continue;
    f.view.classList.toggle('active', app.id === page);
    // Heavy apps (webcams) are unloaded when you leave them.
    if (app.id !== page && app.id === prev && !app.keep_loaded) dropFrame(app.id);
  }
  document.querySelectorAll('.app-btn').forEach((b) =>
    b.classList.toggle('active', b.dataset.page === page));
  if (window.KB && prev !== page) KB.hide(false);
  if (fromUser) sendWs({ type: 'page', page });
  renderPrinter();
}

// ---------------------------------------------------------------- health
function applyHealth(id) {
  const f = frames[id];
  if (!f) return;
  const ok = state.health[id] !== false;
  f.off.hidden = ok;
  if (!ok) return;
  if (f.loadedDown) { f.loadedDown = false; f.iframe.src = f.url; } // never loaded: load it now
}

function markHealth() {
  // Each rail button gets a status light: green when the app answers, gray when it doesn't.
  document.querySelectorAll('.app-btn').forEach((b) => {
    const id = b.dataset.page;
    const app = cfg && cfg.apps.find((a) => a.id === id);
    const down = id === 'cds' ? !state.cds?.drive?.connected : !!app && state.health[id] === false;
    b.classList.toggle('down', down);
    b.title = down ? 'Not available' : '';
  });
  Object.keys(frames).forEach(applyHealth);
}

// ---------------------------------------------------------------- printer
function fmtDur(s) {
  if (s == null || s < 0) return '';
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${m}m` : `${m}m`;
}

function renderPrinter() {
  const p = state.printer || {};
  const online = p.online && p.klippy === 'ready';
  const st = !p.online ? 'offline' : (p.klippy !== 'ready' ? (p.klippy || 'error') : p.state);
  $('p-dot').className = 'dot ' + (online ? 'ok' : 'bad');
  $('p-state').className = 'pill ' + st;
  setText($('p-state'), st || '–');
  const active = st === 'printing' || st === 'paused';
  setText($('p-file'), active ? (p.file || '') : (p.klippy !== 'ready' && p.message ? p.message : ''));
  $('p-bar').style.width = (active ? p.progress : 0) + '%';
  setText($('p-pct'), active ? `${p.progress}%` : '');
  setText($('p-eta'), active && p.eta_seconds ? `${fmtDur(p.eta_seconds)} left` : '');
  setText($('p-layer'), active && p.layer ? `L ${p.layer}/${p.layers || '?'}` : '');
  setText($('p-hotend'), p.hotend ? `${p.hotend[0]}°` + (p.hotend[1] ? ` / ${p.hotend[1]}°` : '') : '–');
  setText($('p-bed'), p.bed ? `${p.bed[0]}°` + (p.bed[1] ? ` / ${p.bed[1]}°` : '') : '–');
  $('b-pause').hidden = st !== 'printing';
  $('b-resume').hidden = st !== 'paused';
  $('b-cancel').hidden = !active;
  // The top bar only appears while a print is running or paused.
  // Not on Home (the printer card shows it) or on the printer's own page.
  const curApp = cfg && cfg.apps.find((a) => a.id === state.page);
  $('strip').hidden = !active || state.page === 'home' || (curApp && curApp.type === 'printer');
  // E-stop only when the printer is connected (it can't do anything otherwise).
  $('estop').hidden = !(cfg?.moonraker.enabled && p.online && p.klippy === 'ready');

  // Home screen printer card: only while the printer is connected.
  const card = $('h-printer');
  const papp = cfg && cfg.apps.find((a) => a.type === 'printer');
  card.hidden = !(papp && p.online);
  if (!card.hidden) {
    card.onclick = () => show(papp.id, true);
    setHTML(card, `
      <div class="hp-head"><span class="hp-name">${icon('printer')} ${esc(papp.name)}</span><span class="pill ${st}">${esc(st || '–')}</span></div>
      ${active ? `<div class="hp-file">${esc((p.file || '').split('/').pop().replace(/\.gcode$/i, ''))}</div>
        <div class="hp-prog"><div class="bar"><div class="bar-fill" style="width:${p.progress}%"></div></div><b>${p.progress}%</b></div>
        <div class="hp-stats"><span>${p.eta_seconds ? fmtDur(p.eta_seconds) + ' left' : ''}</span><span>${p.layer ? 'Layer ' + p.layer + '/' + (p.layers || '?') : ''}</span>
          <span>Hotend ${p.hotend ? p.hotend[0] + '°' : '–'}</span><span>Bed ${p.bed ? p.bed[0] + '°' : '–'}</span></div>`
      : `<div class="hp-stats"><span>Hotend ${p.hotend ? p.hotend[0] + '°' + (p.hotend[1] ? ' → ' + p.hotend[1] + '°' : '') : '–'}</span>
          <span>Bed ${p.bed ? p.bed[0] + '°' + (p.bed[1] ? ' → ' + p.bed[1] + '°' : '') : '–'}</span></div>`}`);
  }
}

// ---------------------------------------------------------------- weather
function dayName(iso, i) {
  if (i === 0) return 'Today';
  const d = new Date(iso + 'T12:00:00');
  return d.toLocaleDateString('en-US', { weekday: 'short' });
}

function renderWeather() {
  const w = state.weather || {};
  const now = $('h-wx-now'), days = $('h-wx-days');
  if (!w.ok) {
    setHTML(now, w.disabled ? '' : `<div class="muted hm-wx-err">${esc(w.error || 'Loading weather…')}</div>`);
    setHTML(days, '');
    return;
  }
  const c = w.current;
  setHTML(now, `${wxIcon(c.condition, 'wx-big')}
    <div><div class="hm-temp">${c.temp ?? '–'}<span>${esc(c.unit || '°')}</span></div>
      <div class="hm-cond">${esc(WX_NAMES[c.condition] || c.condition)}</div>
      <div class="hm-meta">${c.feels != null ? 'Feels ' + c.feels + '°' : ''}${c.humidity != null ? ' · ' + c.humidity + '% humidity' : ''}${c.wind ? ' · ' + esc(c.wind) : ''}</div></div>`);
  setHTML(days, (w.daily || []).slice(0, 6).map((d, i) => `
    <div class="hm-day">
      <div class="hm-dname">${dayName(d.date, i)}</div>
      ${wxIcon(d.condition)}
      <div class="hm-hilo"><b>${d.hi ?? '–'}°</b> <span>${d.lo ?? '–'}°</span></div>
      <div class="hm-precip">${d.precip ? '💧 ' + d.precip + '%' : '&nbsp;'}</div>
    </div>`).join(''));
}

async function printer(action) {
  try {
    const r = await fetch('/api/printer/action/' + action, { method: 'POST' });
    const j = await r.json();
    if (!j.ok) showAlert({ title: 'Printer command failed', message: j.error || `HTTP ${j.status}`, level: 'error' });
  } catch (e) {
    showAlert({ title: 'Printer command failed', message: String(e), level: 'error' });
  }
}

// E-stop is a single tap on purpose: it must never be slow.
$('estop').addEventListener('click', () => printer('estop'));

// Pause / resume / cancel need a press-and-hold so a bump can't trigger them.
document.querySelectorAll('.hold').forEach((btn) => {
  let t0 = 0, raf = 0;
  const reset = () => { cancelAnimationFrame(raf); t0 = 0; btn.style.setProperty('--p', 0); };
  btn.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    const need = cfg?.moonraker.hold_to_confirm_ms ?? 1000;
    t0 = performance.now();
    const tick = (now) => {
      if (!t0) return;
      const p = Math.min(1, (now - t0) / need);
      btn.style.setProperty('--p', p);
      if (p >= 1) { reset(); printer(btn.dataset.action); } else raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
  });
  ['pointerup', 'pointerleave', 'pointercancel'].forEach((ev) => btn.addEventListener(ev, reset));
});

// ---------------------------------------------------------------- home tiles
function renderTiles() {
  const box = $('h-tiles');
  if (!cfg) return;
  const states = state.ha?.states || {};
  const sig = JSON.stringify([cfg.tiles, cfg.tiles.map((t) => states[t.entity_id] || null)]);
  if (box.__sig === sig) return;
  box.__sig = sig;
  box.innerHTML = '';
  for (const t of cfg.tiles) {
    const s = states[t.entity_id];
    const el = document.createElement(t.type === 'toggle' ? 'button' : 'div');
    el.className = 'tile ' + (t.type || 'sensor');
    let value = s ? esc(s.state) : '–';
    if (s && s.unit) value += ` <small>${esc(s.unit)}</small>`;
    if (t.type === 'toggle') {
      const on = s && s.state === 'on';
      el.classList.toggle('on', on);
      value = s ? (on ? 'On' : 'Off') : '–';
      el.addEventListener('click', () =>
        fetch('/api/ha/toggle', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ entity_id: t.entity_id }) }));
    }
    el.innerHTML = `<span class="label">${esc(t.label || s?.name || t.entity_id)}</span><span class="value">${value}</span>`;
    box.appendChild(el);
  }
}

// ---------------------------------------------------------------- alerts & blanking
function showAlert(a) {
  const el = document.createElement('div');
  el.className = 'alert ' + (a.level || 'info');
  el.innerHTML = `<h3>${esc(a.title || 'Alert')}</h3>${a.message ? `<p>${esc(a.message)}</p>` : ''}<button>OK</button>`;
  const close = () => el.remove();
  el.querySelector('button').addEventListener('click', close);
  $('alerts').appendChild(el);
  if (a.timeout) setTimeout(close, a.timeout * 1000);
}

function renderBlank() {
  $('blank').hidden = state.screen_on !== false;
}
// First touch on a dark screen only wakes it; it never presses what's underneath.
$('blank').addEventListener('pointerdown', (e) => {
  e.preventDefault();
  state.screen_on = true;
  renderBlank();
  sendWs({ type: 'wake' });
});

// ---------------------------------------------------------------- websocket
function sendWs(msg) {
  if (ws && ws.readyState === 1) ws.send(JSON.stringify(msg));
}

function applyKey(key, value) {
  state[key] = value;
  if (key === 'printer') renderPrinter();
  if (key === 'ha') renderTiles();
  if (key === 'weather') renderWeather();
  if (key === 'health') markHealth();
  if (key === 'cds') { markHealth(); if (window.CDS) CDS.update(); }
  if (key === 'screen_on') renderBlank();
  if (key === 'saver' && window.SAVER) SAVER.set(!!value);
}

function connect() {
  ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws');
  ws.onopen = () => { $('offline-banner').hidden = true; };
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.type === 'state') {
      // After an update the service restarts with a new version: pick up the new page.
      if (loadedVersion && m.state.version && m.state.version !== loadedVersion) { location.reload(); return; }
      loadedVersion = m.state.version || loadedVersion;
      for (const [k, v] of Object.entries(m.state)) if (k !== 'page') applyKey(k, v);
      show(m.state.page, false);
    } else if (m.type === 'patch') {
      if (m.key !== 'page') applyKey(m.key, m.value);
    } else if (m.type === 'go') {
      show(m.page, false);
    } else if (m.type === 'reload') {
      location.reload();
    } else if (m.type === 'config') {
      loadConfig();
    } else if (m.type === 'alert') {
      showAlert(m);
    } else if (m.type === 'kb') {
      if (window.KB && (!cfg || cfg.display.keyboard !== false)) KB.onMessage(m);
    }
  };
  ws.onclose = () => {
    $('offline-banner').hidden = false;
    setTimeout(connect, 2000);
  };
}

// ---------------------------------------------------------------- misc
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function tickClock() {
  const now = new Date();
  const h24 = !!(cfg && cfg.display.clock_24h);
  const t = now.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: !h24 });
  setText($('clock'), t.replace(/\s?[AP]M$/, ''));
  const [hm, ap] = t.split(' ');
  setHTML($('h-time'), esc(hm) + (ap ? `<span class="ampm">${ap}</span>` : ''));
  setText($('h-date'), now.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' }));
}

document.addEventListener('contextmenu', (e) => e.preventDefault());
setInterval(tickClock, 1000);
tickClock();

(async function start() {
  for (;;) {
    try { await loadConfig(); break; } catch { await new Promise((r) => setTimeout(r, 2000)); }
  }
  renderPrinter();
  connect();
})();
