// dashboard admin portal
'use strict';

const $ = (id) => document.getElementById(id);
let cfg = null;
let dirty = false;

// ---------------------------------------------------------------- helpers
async function api(path, opts = {}) {
  const r = await fetch(path, {
    ...opts,
    headers: opts.body && typeof opts.body === 'string' ? { 'Content-Type': 'application/json' } : {},
  });
  if (r.status === 401 && !path.startsWith('/api/auth')) { location.reload(); throw new Error('login'); }
  const type = r.headers.get('content-type') || '';
  const data = type.includes('json') ? await r.json() : null;
  if (!r.ok) throw new Error((data && data.detail) || `HTTP ${r.status}`);
  return data;
}
const post = (p, body = {}) => api(p, { method: 'POST', body: JSON.stringify(body) });

function toast(msg, bad = false) {
  const t = $('toast');
  t.textContent = msg;
  t.style.borderColor = bad ? 'var(--bad)' : 'var(--line)';
  t.style.display = 'block';
  clearTimeout(t._h);
  t._h = setTimeout(() => (t.style.display = 'none'), 3000);
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function setDirty(v = true) { dirty = v; $('savebar').classList.toggle('show', v); }

function getPath(obj, path) { return path.split('.').reduce((o, k) => o?.[k], obj); }
function setPath(obj, path, val) {
  const ks = path.split('.'); const last = ks.pop();
  ks.reduce((o, k) => o[k], obj)[last] = val;
}

// ---------------------------------------------------------------- login
async function boot() {
  const s = await api('/api/auth/status');
  if (s.logged_in) return start();
  $('login').hidden = false;
  const setup = !s.has_password;
  $('login-title').textContent = setup ? 'Create admin password' : 'Log in';
  $('login-hint').textContent = setup ? 'First visit: choose the password for this panel’s portal.' : '';
  $('login-pw2').hidden = !setup;
  $('login-go').textContent = setup ? 'Create & log in' : 'Log in';
  const go = async () => {
    $('login-err').textContent = '';
    try {
      if (setup) {
        if ($('login-pw').value !== $('login-pw2').value) throw new Error('Passwords don’t match');
        await post('/api/auth/setup', { password: $('login-pw').value });
      } else {
        await post('/api/auth/login', { password: $('login-pw').value });
      }
      location.reload();
    } catch (e) { $('login-err').textContent = e.message; }
  };
  $('login-go').onclick = go;
  // Note: an on* handler that returns false cancels the key, so never return the comparison.
  for (const el of [$('login-pw'), $('login-pw2')]) {
    el.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
  }
  $('login-pw').focus();
}

// ---------------------------------------------------------------- main
async function start() {
  $('app').hidden = false;
  cfg = await api('/api/config');
  render();
  const tab = location.hash.slice(1);
  if (tab && tab !== 'status') document.querySelector(`#tabs button[data-tab="${tab}"]`)?.click();
  refreshStatus();
  shot();
  setInterval(refreshStatus, 5000);
}

function render() {
  document.querySelectorAll('[data-k]').forEach((el) => {
    const v = getPath(cfg, el.dataset.k);
    if (el.type === 'checkbox') el.checked = !!v; else el.value = v ?? '';
  });
  renderApps();
  renderTiles();
  renderPresets();
  renderSources();
  renderPageSelects();
  setDirty(false);
}

document.querySelectorAll('[data-k]').forEach((el) => {
  el.addEventListener('input', () => {
    let v = el.type === 'checkbox' ? el.checked : el.value;
    if (el.type === 'number' || el.dataset.k === 'display.rotation') v = Number(v);
    setPath(cfg, el.dataset.k, v);
    setDirty();
  });
});

$('tabs').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  document.querySelectorAll('#tabs button').forEach((x) => x.classList.toggle('active', x === b));
  document.querySelectorAll('section.tab').forEach((s) => s.classList.toggle('active', s.id === 'tab-' + b.dataset.tab));
  history.replaceState(null, '', '#' + b.dataset.tab);
  if (b.dataset.tab === 'status') shot();
});

// ---------------------------------------------------------------- apps & tiles tables
function moveBtns(list, i, rerender) {
  const wrap = document.createElement('div');
  wrap.className = 'row';
  const mk = (label, fn, cls = '') => {
    const b = document.createElement('button');
    b.className = 'btn small ' + cls; b.textContent = label;
    b.onclick = () => { fn(); rerender(); setDirty(); };
    wrap.appendChild(b);
  };
  mk('↑', () => i > 0 && list.splice(i - 1, 0, list.splice(i, 1)[0]));
  mk('↓', () => i < list.length - 1 && list.splice(i + 1, 0, list.splice(i, 1)[0]));
  mk('✕', () => list.splice(i, 1), 'danger');
  return wrap;
}

function cellInput(obj, key, opts = {}) {
  let el;
  if (opts.options) {
    el = document.createElement('select');
    el.innerHTML = opts.options.map((o) => `<option value="${esc(o)}">${esc(o)}</option>`).join('');
  } else {
    el = document.createElement('input');
    if (opts.type) el.type = opts.type;
    if (opts.placeholder) el.placeholder = opts.placeholder;
  }
  if (el.type === 'checkbox') el.checked = !!obj[key]; else el.value = obj[key] ?? '';
  el.addEventListener('input', () => {
    obj[key] = el.type === 'checkbox' ? el.checked : el.value;
    setDirty();
    if (opts.onChange) opts.onChange();
  });
  const td = document.createElement('td'); td.appendChild(el); return td;
}

const TYPES = [['web', 'Web page'], ['printer', 'Printer (Klipper)'], ['homeassistant', 'Home Assistant']];
function typeCell(a) {
  a.type = a.type || 'web';
  const sel = document.createElement('select');
  sel.innerHTML = TYPES.map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
  sel.value = a.type;
  sel.addEventListener('input', () => {
    // Only one printer and one Home Assistant: picking it here clears it elsewhere.
    if (sel.value !== 'web') cfg.apps.forEach((o) => { if (o !== a && o.type === sel.value) o.type = 'web'; });
    a.type = sel.value;
    setDirty(); renderApps(); renderSources();
  });
  const td = document.createElement('td'); td.appendChild(sel); return td;
}

function zoomCell(a) {
  const sel = document.createElement('select');
  sel.innerHTML = [['auto', 'Auto'], ['mobile', 'Mobile'], ['desktop', 'Desktop']].map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
  sel.value = a.view || ((+a.zoom || 100) >= 150 ? 'mobile' : 'auto');
  sel.addEventListener('input', () => { a.view = sel.value; delete a.zoom; setDirty(); });
  const td = document.createElement('td'); td.appendChild(sel); return td;
}

function renderSources() {
  const pr = cfg.apps.find((a) => a.type === 'printer');
  const ha = cfg.apps.find((a) => a.type === 'homeassistant');
  $('printer-src').innerHTML = pr ? `Printer address: <b>${esc(pr.url)}</b> (from the “${esc(pr.name)}” app). Moonraker is reached through it, or on port 7125.`
    : 'No app has the type <b>Printer</b> yet — set it in the Apps tab.';
  $('ha-src').innerHTML = ha ? `Home Assistant address: <b>${esc(ha.url)}</b> (from the “${esc(ha.name)}” app). The token is on the Passwords tab.`
    : 'No app has the type <b>Home Assistant</b> yet — set it in the Apps tab.';
}

// Copy each table's column titles onto its cells so phones can show them as card labels.
function labelTable(body) {
  const heads = [...body.closest('table').querySelectorAll('thead th')].map((th) => th.textContent.trim());
  for (const tr of body.querySelectorAll('tr:not(.health-row)')) {
    [...tr.children].forEach((td, i) => {
      td.dataset.label = heads[i] || '';
      if (!heads[i]) td.classList.add('actions');
      if (td.querySelector('input[type=checkbox]')) td.classList.add('check');
      if (/^(URL|Entity ID)$/.test(heads[i] || '')) td.classList.add('wide');
    });
  }
}

function renderApps() {
  const body = $('apps-body'); body.innerHTML = '';
  cfg.apps.forEach((a, i) => {
    const tr = document.createElement('tr');
    tr.append(
      cellInput(a, 'id', { onChange: renderPageSelects }),
      cellInput(a, 'name', { onChange: renderPageSelects }),
      cellInput(a, 'icon', { options: Object.keys(ICONS) }),
      typeCell(a),
      cellInput(a, 'url', { placeholder: 'http://…', onChange: () => { paintHealth(); renderSources(); } }),
      zoomCell(a),
      cellInput(a, 'keep_loaded', { type: 'checkbox' }),
    );
    const td = document.createElement('td'); td.appendChild(moveBtns(cfg.apps, i, () => { renderApps(); renderPageSelects(); }));
    tr.appendChild(td); tr.className = 'app-row'; body.appendChild(tr);

    const hr = document.createElement('tr');
    hr.className = 'health-row';
    const hc = document.createElement('td'); hc.colSpan = 8;
    hc.innerHTML = `<div class="health"><span class="health-text"></span><button class="btn small">Test now</button></div>`;
    hc.querySelector('button').onclick = async () => {
      hc.querySelector('.health-text').innerHTML = '<span class="dot"></span> Testing…';
      try { appTests.set(a, { ...(await post('/api/health/test', { url: a.url })), url: a.url, manual: true }); }
      catch (e) { appTests.set(a, { ok: false, error: e.message, url: a.url, manual: true }); }
      paintHealth();
    };
    hr.appendChild(hc); body.appendChild(hr);
    healthCells.set(a, hc);
  });
  labelTable(body);
  paintHealth();
}

// ---------------------------------------------------------------- per-app health
const appTests = new WeakMap(); // app object -> result of "Test now"
const healthCells = new WeakMap(); // app object -> its health table cell
let savedHealth = {};
let savedUrls = {};

function healthHtml(r) {
  if (!r) return '<span class="dot"></span> <span class="muted">Not checked yet</span>';
  const when = r.checked ? ` <span class="muted">· ${r.manual ? 'tested' : 'checked'} ${new Date(r.checked * 1000).toLocaleTimeString()}</span>` : '';
  if (!r.ok) return `<span class="dot bad"></span> <b>Offline</b> · ${esc(r.error || 'HTTP ' + r.status)}${when}`;
  const parts = [`HTTP ${r.status}`, `${r.ms} ms`];
  if (r.final_url && r.final_url.replace(/\/$/, '') !== (r.url || '').replace(/\/$/, '') && r.manual)
    parts.push('→ ' + esc(r.final_url));
  if (r.frame_blocked)
    return `<span class="dot warn"></span> <b>Reachable, but it refuses to show inside the panel</b> · ${esc(r.frame_blocked)}` +
      ` · ${parts.join(' · ')}${when}<div class="hint">The site sends a header that blocks framing. For Home Assistant set <code>http: use_x_frame_options: false</code> and restart it; for other sites remove the header in their own config or your proxy.</div>`;
  if (r.status >= 400)
    return `<span class="dot warn"></span> <b>Reachable, but returned an error</b> · ${parts.join(' · ')}${when}<div class="hint">Check the path in the URL.</div>`;
  return `<span class="dot ok"></span> <b>Online</b> · ${parts.join(' · ')}${when}`;
}

function paintHealth() {
  if (!cfg) return;
  for (const a of cfg.apps) {
    const cell = healthCells.get(a); if (!cell) continue;
    const test = appTests.get(a);
    let r;
    if (test && test.url === a.url) r = test;
    else if (savedUrls[a.id] === a.url) r = savedHealth[a.id];
    else r = null;
    const txt = cell.querySelector('.health-text');
    txt.innerHTML = r || savedUrls[a.id] === a.url ? healthHtml(r)
      : '<span class="dot"></span> <span class="muted">URL changed — press Test now, or save to start automatic checks</span>';
  }
}

async function refreshHealth() {
  if (!$('tab-apps').classList.contains('active')) return;
  try {
    savedHealth = await api('/api/health');
    const saved = await api('/api/config');
    savedUrls = Object.fromEntries(saved.apps.map((x) => [x.id, x.url]));
    paintHealth();
  } catch { /* ignore */ }
}
setInterval(refreshHealth, 5000);
$('tabs').addEventListener('click', (e) => { if (e.target.closest('button')?.dataset.tab === 'apps') refreshHealth(); });
$('add-app').onclick = () => {
  cfg.apps.push({ id: 'app' + (cfg.apps.length + 1), name: 'New app', icon: 'globe', type: 'web', url: 'http://', keep_loaded: true });
  renderApps(); renderPageSelects(); setDirty();
};

function renderTiles() {
  const body = $('tiles-body'); body.innerHTML = '';
  cfg.tiles.forEach((t, i) => {
    const tr = document.createElement('tr');
    tr.append(
      cellInput(t, 'entity_id', { placeholder: 'sensor.shop_temperature' }),
      cellInput(t, 'label'),
      cellInput(t, 'type', { options: ['sensor', 'toggle'] }),
    );
    const td = document.createElement('td'); td.appendChild(moveBtns(cfg.tiles, i, renderTiles));
    tr.appendChild(td); body.appendChild(tr);
  });
  labelTable(body);
}
$('add-tile').onclick = () => { cfg.tiles.push({ entity_id: '', label: '', type: 'sensor' }); renderTiles(); setDirty(); };

function renderPresets() {
  const body = $('presets-body'); body.innerHTML = '';
  cfg.moonraker.presets = cfg.moonraker.presets || [];
  cfg.moonraker.presets.forEach((pr, i) => {
    const tr = document.createElement('tr');
    const num = (k) => { const td = cellInput(pr, k, { type: 'number' }); td.firstChild.addEventListener('input', () => (pr[k] = Number(td.firstChild.value))); return td; };
    tr.append(cellInput(pr, 'name'), num('extruder'), num('heater_bed'));
    const td = document.createElement('td'); td.appendChild(moveBtns(cfg.moonraker.presets, i, renderPresets));
    tr.appendChild(td); body.appendChild(tr);
  });
  labelTable(body);
}
$('add-preset').onclick = () => { cfg.moonraker.presets.push({ name: 'New', extruder: 200, heater_bed: 60 }); renderPresets(); setDirty(); };

function renderPageSelects() {
  const opts = [{ id: 'home', name: 'Home' }, ...cfg.apps]
    .map((a) => `<option value="${esc(a.id)}">${esc(a.name)} (${esc(a.id)})</option>`).join('');
  $('home-page-sel').innerHTML = opts; $('home-page-sel').value = cfg.display.home_page;
  const cur = $('go-page').value; $('go-page').innerHTML = opts; if (cur) $('go-page').value = cur;
}

// ---------------------------------------------------------------- save
$('save').onclick = async () => {
  try { await api('/api/config', { method: 'PUT', body: JSON.stringify(cfg) }); cfg = await api('/api/config'); render(); toast('Saved — panel updated'); }
  catch (e) { toast(e.message, true); }
};
$('discard').onclick = async () => { cfg = await api('/api/config'); render(); };
window.addEventListener('beforeunload', (e) => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });

// ---------------------------------------------------------------- status & control
function fmtUptime(s) {
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return (d ? d + 'd ' : '') + h + 'h ' + m + 'm';
}

let seenVersion = null;
async function refreshStatus() {
  let s;
  try { s = await api('/api/status'); } catch { return; }
  // A new version is running (update finished): reload so the portal and Remote view are current.
  if (seenVersion && s.version !== seenVersion && !dirty) { location.reload(); return; }
  seenVersion = s.version;
  $('v').textContent = 'v' + s.version;
  const h = s.host || {};
  const dot = (ok) => `<span class="dot ${ok ? 'ok' : 'bad'}"></span>`;
  const p = s.state.printer || {};
  $('status-kv').innerHTML = `
    <span>Host helper</span><span>${dot(s.host_helper)} ${s.host_helper ? esc(h.hostname || '') : 'not running'}</span>
    <span>Model</span><span>${esc(h.model || '–')}</span>
    <span>Kiosk browser</span><span>${dot(s.kiosk_browser)} ${s.launchers_connected} launcher(s) connected</span>
    <span>Showing</span><span>${esc(s.state.page)} · screen ${s.state.screen_on ? 'on' : 'off'} · idle ${s.state.idle_seconds}s</span>
    <span>Printer</span><span>${dot(p.online)} ${esc(p.online ? (p.klippy === 'ready' ? p.state : p.klippy) : 'offline' + (p.error ? ' — ' + p.error : ''))}</span>
    <span>Home Assistant</span><span>${cfg.apps.some((a) => a.type === 'homeassistant') && cfg.homeassistant.token ? dot(s.state.ha.online) + (s.state.ha.online ? ' connected' : ' not reachable') : 'off'}</span>
    <span>MQTT</span><span>${cfg.mqtt.enabled ? dot(s.mqtt) + (s.mqtt ? ' running' : ' stopped') : 'off'}</span>
    <span>CPU temp</span><span>${h.cpu_temp_c ?? '–'} °C${h.throttled && h.throttled !== '0x0' ? ` · <b style="color:var(--warn)">throttled ${esc(h.throttled)}</b>` : ''}</span>
    <span>Uptime</span><span>${h.uptime_seconds ? fmtUptime(h.uptime_seconds) : '–'}</span>`;
  const hl = s.ha_login || {};
  $('ha-login-state').innerHTML = cfg.homeassistant.autologin
    ? `<br>Auto-login: <b style="color:${hl.state === 'ok' ? 'var(--ok)' : hl.state === 'paused' ? 'var(--bad)' : 'var(--muted)'}">${esc(hl.detail || 'waiting for Home Assistant to open on the panel')}</b>`
    : '';
  document.querySelector('#tabs button[data-tab="updates"]').classList.toggle('has-update', !!(s.latest && s.latest !== s.version));
  const row = $('update-row');
  row.innerHTML = s.latest && s.latest !== s.version
    ? `<span>Update available: <b>v${esc(s.latest)}</b></span><button class="btn primary" data-goto="updates">Open Updates</button>`
    : `<span class="muted">${s.latest ? 'App is up to date' : 'Couldn’t check GitHub'}</span><button class="btn small" data-goto="updates">Updates</button>`;
}

document.addEventListener('click', async (e) => {
  const b = e.target.closest('[data-sys]'); if (!b) return;
  const a = b.dataset.sys;
  if ((a === 'reboot' || a === 'update') && !confirm(a === 'reboot' ? 'Reboot the Pi?' : 'Pull the latest version and rebuild?')) return;
  try { const r = await post('/api/system/' + a); toast(r.ok === false ? (r.error || 'Failed') : (r.detail || 'Done'), r.ok === false); }
  catch (err) { toast(err.message, true); }
});

$('screen-on').onclick = () => post('/api/screen', { on: true }).then(() => toast('Screen on'));
$('screen-off').onclick = () => post('/api/screen', { on: false }).then(() => toast('Screen off'));
$('go-btn').onclick = () => post('/api/page', { page: $('go-page').value }).then(() => { toast('Switched'); setTimeout(shot, 1200); });
$('alert-btn').onclick = () => post('/api/alert', { title: $('alert-text').value || 'Test alert', timeout: 10 }).then(() => toast('Alert sent'));

async function shot() {
  try {
    const r = await fetch('/api/screenshot');
    if (!r.ok) throw new Error((await r.json()).detail);
    const url = URL.createObjectURL(await r.blob());
    const old = $('shot').src; $('shot').src = url; if (old.startsWith('blob:')) URL.revokeObjectURL(old);
    $('shot-msg').textContent = 'Taken ' + new Date().toLocaleTimeString();
  } catch (e) { $('shot-msg').textContent = e.message; }
}
$('shot-btn').onclick = shot;

$('test-ha').onclick = async () => {
  $('test-ha-msg').textContent = dirty ? 'Save first, then test.' : 'Testing…';
  if (dirty) return;
  const r = await post('/api/test/homeassistant');
  $('test-ha-msg').textContent = r.ok ? 'Connected ✓' : 'Failed: ' + (r.error || 'HTTP ' + r.status);
};

$('test-weather').onclick = async () => {
  $('test-weather-msg').textContent = dirty ? 'Save first, then test.' : 'Testing…';
  if (dirty) return;
  const r = await post('/api/test/weather');
  $('test-weather-msg').textContent = r.ok
    ? `${r.source}: ${r.current.temp}${r.current.unit}, ${r.current.condition}, ${r.daily.length}-day forecast ✓`
    : 'Failed: ' + r.error;
};

// ---------------------------------------------------------------- backup & account
$('restore').onchange = async (e) => {
  const f = e.target.files[0]; if (!f) return;
  if (!confirm('Replace all settings with this backup?')) return;
  try { await api('/api/restore', { method: 'POST', body: await f.text() }); cfg = await api('/api/config'); render(); toast('Restored'); }
  catch (err) { toast(err.message, true); }
  e.target.value = '';
};
$('pw-btn').onclick = async () => {
  try { await post('/api/auth/password', { current: $('pw-cur').value, new: $('pw-new').value }); toast('Password changed'); $('pw-cur').value = $('pw-new').value = ''; }
  catch (e) { toast(e.message, true); }
};
$('logout').onclick = async () => { await post('/api/auth/logout'); location.reload(); };

boot();

// ---------------------------------------------------------------- remote control
const remote = { ws: null, down: false, lastMove: 0 };

function rvState(text) { $('rv-state').textContent = text ? '· ' + text : ''; }
function rvSend(m) { if (remote.ws && remote.ws.readyState === 1) remote.ws.send(JSON.stringify(m)); }

function rvConnect() {
  if (remote.ws) return;
  rvState('connecting…');
  const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/remote');
  remote.ws = ws;
  ws.onopen = () => rvState('live');
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.t === 'frame') $('rv').src = 'data:image/jpeg;base64,' + m.data;
    else if (m.t === 'error') rvState('error: ' + m.message);
    else if (m.t === 'reloaded') { rvState('screen refreshed'); setTimeout(() => remote.ws && rvState('live'), 2500); }
  };
  ws.onclose = () => {
    const wasMe = remote.ws === ws;
    remote.ws = null;
    if (wasMe && $('tab-remote').classList.contains('active')) { rvState('reconnecting…'); setTimeout(rvConnect, 2000); }
    else rvState('');
  };
}
function rvDisconnect() { const ws = remote.ws; remote.ws = null; if (ws) ws.close(); rvState(''); }

$('tabs').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.tab === 'remote') rvConnect(); else rvDisconnect();
});
document.addEventListener('visibilitychange', () => {
  if (document.hidden) rvDisconnect();
  else if ($('tab-remote').classList.contains('active')) rvConnect();
});

function rvPos(e) {
  const r = $('rv').getBoundingClientRect();
  return { x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
           y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) };
}
const img = $('rv');
img.addEventListener('pointerdown', (e) => {
  e.preventDefault(); $('rv-wrap').focus();
  img.setPointerCapture(e.pointerId); remote.down = true;
  rvSend({ t: 'mouse', type: 'mousePressed', ...rvPos(e) });
});
img.addEventListener('pointermove', (e) => {
  const now = performance.now();
  if (now - remote.lastMove < 33) return; // ~30 moves/s is plenty
  remote.lastMove = now;
  rvSend({ t: 'mouse', type: 'mouseMoved', down: remote.down, ...rvPos(e) });
});
const rvUp = (e) => {
  if (!remote.down) return;
  remote.down = false;
  rvSend({ t: 'mouse', type: 'mouseReleased', ...rvPos(e) });
};
img.addEventListener('pointerup', rvUp);
img.addEventListener('pointercancel', rvUp);
img.addEventListener('wheel', (e) => { e.preventDefault(); rvSend({ t: 'wheel', dx: e.deltaX, dy: e.deltaY, ...rvPos(e) }); }, { passive: false });
img.addEventListener('contextmenu', (e) => e.preventDefault());

$('rv-wrap').addEventListener('keydown', (e) => {
  const mods = (e.altKey ? 1 : 0) | (e.ctrlKey ? 2 : 0) | (e.metaKey ? 4 : 0) | (e.shiftKey ? 8 : 0);
  if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) rvSend({ t: 'text', text: e.key });
  else rvSend({ t: 'key', key: e.key, mods });
  e.preventDefault();
});
document.querySelectorAll('[data-rkey]').forEach((b) =>
  b.addEventListener('click', () => rvSend({ t: 'key', key: b.dataset.rkey, mods: 0 })));
$('rv-send').onclick = () => { rvSend({ t: 'text', text: $('rv-text').value }); $('rv-text').value = ''; };
$('rv-text').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('rv-send').click(); });
$('rv-reload').onclick = () => post('/api/system/reload').then(() => {
  toast('Launcher reloaded'); rvDisconnect(); setTimeout(() => { $('rv') && rvConnect(); }, 2500);
});

// ---------------------------------------------------------------- updates
const JOB_TITLES = { app_update: 'Updating dashboard', os_check: 'Checking for OS updates', os_update: 'Installing OS updates' };
const upd = { timer: null, lastJobKey: null, startVersion: null };

function openTab(name) { document.querySelector(`#tabs button[data-tab="${name}"]`)?.click(); }
document.addEventListener('click', (e) => { const g = e.target.closest('[data-goto]'); if (g) openTab(g.dataset.goto); });

function ago(ts) {
  if (!ts) return 'never';
  const m = Math.round((Date.now() / 1000 - ts) / 60);
  return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : new Date(ts * 1000).toLocaleDateString();
}

function renderJob(j) {
  const card = $('job-card');
  if (!j) { card.hidden = true; return; }
  card.hidden = false;
  const running = j.state === 'running' || j.state === 'starting';
  $('job-title').textContent = (JOB_TITLES[j.name] || j.name) + (running ? '…' : j.state === 'done' ? ' — done' : ' — failed');
  $('job-msg').textContent = j.message || (running ? 'started ' + ago(j.started) : '');
  $('job-steps').innerHTML = j.steps.map((st, i) => {
    let cls = '', mark = '○';
    if (i < j.step || j.state === 'done') { cls = 'done'; mark = '✓'; }
    else if (i === j.step && running) { cls = 'now'; mark = '●'; }
    else if (i === j.step && j.state === 'failed') { cls = 'fail'; mark = '✕'; }
    return `<li class="${cls}"><span class="mark">${mark}</span>${esc(st)}</li>`;
  }).join('');
  $('job-log').textContent = (j.log_tail || []).join('');
  if (j.state === 'failed') $('job-log-wrap').open = true;
  const pre = $('job-log'); pre.scrollTop = pre.scrollHeight;
}

async function refreshUpdates() {
  let u;
  try { u = await api('/api/updates'); } catch { return schedUpdates(3000); } // app restarting during update
  if (!upd.startVersion) upd.startVersion = u.version;
  const j = u.job;
  const running = j && (j.state === 'running' || j.state === 'starting');
  renderJob(j);
  // After an app update the portal itself may have changed: reload it.
  if (j && j.name === 'app_update' && j.state === 'done' && u.version !== upd.startVersion) {
    toast('Updated to v' + u.version + ' — reloading');
    setTimeout(() => location.reload(), 1500);
    return;
  }
  $('app-kv').innerHTML = `<span>Installed</span><span>v${esc(u.version)}</span>
    <span>On GitHub</span><span>${u.latest ? 'v' + esc(u.latest) + (u.latest === u.version ? ' ✓' : ' — <b style="color:var(--accent)">update available</b>') : 'couldn’t check'}</span>`;
  const o = u.os;
  $('os-kv').innerHTML = `<span>Last checked</span><span>${ago(o && o.checked)}</span>
    <span>Updates</span><span>${o ? (o.count ? `<b style="color:var(--accent)">${o.count} available</b>` + (o.reboot_likely ? ' · likely needs a reboot' : '') : 'none') : '–'}</span>
    <span>Reboot</span><span>${u.reboot_required || (o && o.reboot_required) ? '<b style="color:var(--warn)">needed</b>' : 'not needed'}</span>`;
  $('os-list-wrap').hidden = !(o && o.count);
  if (o && o.count) $('os-list').textContent = o.packages.join(', ');
  $('os-reboot-now').hidden = !(u.reboot_required || (o && o.reboot_required));
  ['app-check', 'app-update', 'app-force', 'os-check', 'os-install'].forEach((id) => ($(id).disabled = running || !u.host_helper));
  // Update buttons stay the normal color unless something is actually waiting.
  $('app-update').classList.toggle('primary', !!(u.latest && u.latest !== u.version));
  $('os-install').classList.toggle('primary', !!(o && o.count));
  schedUpdates(running ? 1500 : 10000);
}

function schedUpdates(ms) {
  clearTimeout(upd.timer);
  if ($('tab-updates').classList.contains('active')) upd.timer = setTimeout(refreshUpdates, ms);
}
$('tabs').addEventListener('click', (e) => { if (e.target.closest('button')?.dataset.tab === 'updates') refreshUpdates(); });

async function startJob(path, body = {}) {
  try {
    const r = await post(path, body);
    if (r.ok === false) toast(r.error || 'Could not start', true);
    upd.startVersion = null;
    setTimeout(refreshUpdates, 400);
  } catch (e) { toast(e.message, true); }
}
$('app-check').onclick = async () => {
  $('app-changes').textContent = 'Checking GitHub…';
  try {
    const r = await post('/api/updates/app/check');
    if (!r.ok) { $('app-changes').textContent = 'Check failed: ' + r.error; return; }
    $('app-changes').innerHTML = r.behind
      ? `<b>${r.behind} new change(s):</b><br>` + r.changes.map((c) => '• ' + esc(c.replace(/^\w+ /, ''))).join('<br>')
      : 'You have the latest version.';
  } catch (e) { $('app-changes').textContent = e.message; }
};
$('app-update').onclick = () => startJob('/api/updates/app');
$('app-force').onclick = () => confirm('Rebuild and restart the app even if nothing changed?') && startJob('/api/updates/app', { force: true });
$('os-check').onclick = () => startJob('/api/updates/os/check');
$('os-install').onclick = () => confirm('Install operating system updates now?') && startJob('/api/updates/os/install', { reboot: $('os-reboot').checked });
$('os-reboot-now').onclick = () => confirm('Reboot the Pi now?') && post('/api/system/reboot').then(() => toast('Rebooting'));
