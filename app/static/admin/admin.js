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

function renderApps() {
  const body = $('apps-body'); body.innerHTML = '';
  cfg.apps.forEach((a, i) => {
    const tr = document.createElement('tr');
    tr.append(
      cellInput(a, 'id', { onChange: renderPageSelects }),
      cellInput(a, 'name', { onChange: renderPageSelects }),
      cellInput(a, 'icon', { options: Object.keys(ICONS) }),
      cellInput(a, 'url', { placeholder: 'http://…' }),
      cellInput(a, 'keep_loaded', { type: 'checkbox' }),
    );
    const td = document.createElement('td'); td.appendChild(moveBtns(cfg.apps, i, () => { renderApps(); renderPageSelects(); }));
    tr.appendChild(td); body.appendChild(tr);
  });
}
$('add-app').onclick = () => {
  cfg.apps.push({ id: 'app' + (cfg.apps.length + 1), name: 'New app', icon: 'globe', url: 'http://', keep_loaded: true });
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
}
$('add-tile').onclick = () => { cfg.tiles.push({ entity_id: '', label: '', type: 'sensor' }); renderTiles(); setDirty(); };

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

async function refreshStatus() {
  let s;
  try { s = await api('/api/status'); } catch { return; }
  $('v').textContent = 'v' + s.version;
  const h = s.host || {};
  const dot = (ok) => `<span class="dot ${ok ? 'ok' : 'bad'}"></span>`;
  const p = s.state.printer || {};
  $('status-kv').innerHTML = `
    <span>Host helper</span><span>${dot(s.host_helper)} ${s.host_helper ? esc(h.hostname || '') : 'not running'}</span>
    <span>Model</span><span>${esc(h.model || '–')}</span>
    <span>Kiosk browser</span><span>${dot(s.kiosk_browser)} ${s.launchers_connected} launcher(s) connected</span>
    <span>Showing</span><span>${esc(s.state.page)} · screen ${s.state.screen_on ? 'on' : 'off'} · idle ${s.state.idle_seconds}s</span>
    <span>Printer</span><span>${dot(p.online)} ${esc(p.online ? (p.klippy === 'ready' ? p.state : p.klippy) : 'offline')}</span>
    <span>Home Assistant</span><span>${cfg.homeassistant.enabled ? dot(s.state.ha.online) + (s.state.ha.online ? ' connected' : ' not reachable') : 'off'}</span>
    <span>MQTT</span><span>${cfg.mqtt.enabled ? dot(s.mqtt) + (s.mqtt ? ' running' : ' stopped') : 'off'}</span>
    <span>CPU temp</span><span>${h.cpu_temp_c ?? '–'} °C${h.throttled && h.throttled !== '0x0' ? ` · <b style="color:var(--warn)">throttled ${esc(h.throttled)}</b>` : ''}</span>
    <span>Uptime</span><span>${h.uptime_seconds ? fmtUptime(h.uptime_seconds) : '–'}</span>`;
  const row = $('update-row');
  if (s.latest && s.latest !== s.version) {
    row.innerHTML = `<span>Update available: <b>v${esc(s.latest)}</b></span><button class="btn primary" data-sys="update">Update now</button>`;
  } else {
    row.innerHTML = `<span class="muted">${s.latest ? 'Up to date' : 'Couldn’t check GitHub for updates'}</span><button class="btn small" data-sys="update">Pull &amp; rebuild anyway</button>`;
  }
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
