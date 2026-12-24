// On-screen Settings: panel/OS updates with progress, screen and system controls.
'use strict';

const SETTINGS = (() => {
  const S = { built: false, timer: null, infoTimer: null, changes: null };
  const q = (sel) => document.querySelector('#view-settings ' + sel);
  const TITLES = { app_update: 'Updating panel software', os_check: 'Checking for OS updates', os_update: 'Installing OS updates' };

  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    return r.json();
  }
  const ago = (ts) => {
    if (!ts) return 'never';
    const m = Math.round((Date.now() / 1000 - ts) / 60);
    return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : new Date(ts * 1000).toLocaleDateString();
  };
  const fmtUp = (s) => { const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600); return (d ? d + 'd ' : '') + h + 'h'; };

  // Press-and-hold for anything that restarts or installs.
  function wireHold(btn, fn) {
    let t0 = 0, raf = 0;
    const reset = () => { cancelAnimationFrame(raf); t0 = 0; btn.style.setProperty('--p', 0); };
    btn.addEventListener('pointerdown', (e) => {
      if (btn.disabled) return;
      e.preventDefault();
      const need = cfg?.moonraker.hold_to_confirm_ms ?? 1000;
      t0 = performance.now();
      const tick = (now) => {
        if (!t0) return;
        const k = Math.min(1, (now - t0) / need);
        btn.style.setProperty('--p', k);
        if (k >= 1) { reset(); fn(); } else raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    });
    ['pointerup', 'pointerleave', 'pointercancel'].forEach((ev) => btn.addEventListener(ev, reset));
  }

  function build() {
    $('view-settings').innerHTML = `
      <div class="pp-top"><h2 class="st-title">Settings</h2><span id="st-ver" class="muted"></span></div>
      <div class="pp-body"><section class="on st-grid">
        <div class="card st-job" id="st-job" hidden>
          <div class="pp-row between"><h4 id="st-job-title"></h4><span id="st-job-msg" class="muted"></span></div>
          <ol id="st-steps" class="st-steps"></ol>
          <pre id="st-log" hidden></pre>
          <button class="pp-btn small" id="st-log-btn">Show log</button>
        </div>

        <div class="card">
          <h4>Panel software</h4>
          <div class="st-kv" id="st-app"></div>
          <div id="st-changes" class="st-changes"></div>
          <div class="pp-row wrap">
            <button class="pp-btn" id="st-app-check">Check for updates</button>
            <button class="pp-btn hold" id="st-app-update">Update now<small>hold</small></button>
          </div>
        </div>

        <div class="card">
          <h4>Operating system</h4>
          <div class="st-kv" id="st-os"></div>
          <label class="st-check"><input type="checkbox" id="st-os-reboot" checked> Reboot automatically if needed</label>
          <div class="pp-row wrap">
            <button class="pp-btn" id="st-os-check">Check for updates</button>
            <button class="pp-btn hold" id="st-os-install">Install updates<small>hold</small></button>
          </div>
        </div>

        <div class="card">
          <h4>Screen &amp; system</h4>
          <div class="pp-row wrap">
            <button class="pp-btn" id="st-reload">Reload screen</button>
            <button class="pp-btn" id="st-screen-off">Screen off</button>
            <button class="pp-btn" id="st-saver">Screen saver</button>
            <button class="pp-btn hold" id="st-restart">Restart browser<small>hold</small></button>
            <button class="pp-btn hold danger" id="st-reboot">Reboot panel<small>hold</small></button>
          </div>
        </div>

        <div class="card">
          <h4>Panel</h4>
          <div class="st-panel"><div class="st-kv" id="st-info"></div><div class="st-qr" id="st-qr"></div></div>
        </div>
      </section></div>`;

    q('#st-app-check').onclick = checkApp;
    wireHold(q('#st-app-update'), () => startJob('/api/updates/app'));
    q('#st-os-check').onclick = () => startJob('/api/updates/os/check');
    wireHold(q('#st-os-install'), () => startJob('/api/updates/os/install', { reboot: q('#st-os-reboot').checked }));
    q('#st-reload').onclick = () => location.reload();
    q('#st-screen-off').onclick = () => api('/api/screen', { on: false });
    q('#st-saver').onclick = () => sendWs({ type: 'saver_on' });
    wireHold(q('#st-restart'), () => api('/api/system/restart_kiosk', {}));
    wireHold(q('#st-reboot'), () => api('/api/system/reboot', {}));
    q('#st-log-btn').onclick = () => {
      const pre = q('#st-log'); pre.hidden = !pre.hidden;
      q('#st-log-btn').textContent = pre.hidden ? 'Show log' : 'Hide log';
      pre.scrollTop = pre.scrollHeight;
    };
    S.built = true;
  }

  async function checkApp() {
    const box = q('#st-changes');
    box.textContent = 'Checking GitHub…';
    try {
      const r = await api('/api/updates/app/check', {});
      if (!r.ok) { box.textContent = 'Check failed: ' + (r.error || ''); return; }
      box.innerHTML = r.behind
        ? `<b>${r.behind} new change(s)</b><ul>${r.changes.slice(0, 8).map((c) => `<li>${esc(c.replace(/^\w+ /, ''))}</li>`).join('')}</ul>`
        : 'You have the latest version.';
    } catch (e) { box.textContent = String(e); }
  }

  async function startJob(path, body = {}) {
    try {
      const r = await api(path, body);
      if (r.ok === false) showAlert({ title: 'Couldn’t start', message: r.error || '', level: 'error', timeout: 8 });
    } catch (e) { showAlert({ title: 'Couldn’t start', message: String(e), level: 'error', timeout: 8 }); }
    setTimeout(refresh, 400);
  }

  function renderJob(j) {
    const card = q('#st-job');
    if (!j) { card.hidden = true; return; }
    card.hidden = false;
    const running = j.state === 'running' || j.state === 'starting';
    q('#st-job-title').textContent = (TITLES[j.name] || j.name) + (running ? '…' : j.state === 'done' ? ' — done' : ' — failed');
    q('#st-job-msg').textContent = j.message || (running && j.started ? 'started ' + ago(j.started) : '');
    q('#st-steps').innerHTML = j.steps.map((st, i) => {
      let cls = '', mark = '○';
      if (i < j.step || j.state === 'done') { cls = 'done'; mark = '✓'; }
      else if (i === j.step && running) { cls = 'now'; mark = '●'; }
      else if (i === j.step && j.state === 'failed') { cls = 'fail'; mark = '✕'; }
      return `<li class="${cls}"><span>${mark}</span>${esc(st)}</li>`;
    }).join('');
    const pre = q('#st-log');
    pre.textContent = (j.log_tail || []).join('');
    if (j.state === 'failed') { pre.hidden = false; q('#st-log-btn').textContent = 'Hide log'; }
    pre.scrollTop = pre.scrollHeight;
  }

  async function refresh() {
    clearTimeout(S.timer);
    if (!$('view-settings').classList.contains('active')) return;
    let u;
    try { u = await api('/api/updates'); } catch { S.timer = setTimeout(refresh, 3000); return; } // app restarting
    const j = u.job;
    const running = j && (j.state === 'running' || j.state === 'starting');
    renderJob(j);
    q('#st-ver').textContent = 'v' + u.version;
    q('#st-app').innerHTML = `<span>Installed</span><b>v${esc(u.version)}</b>
      <span>On GitHub</span><b>${u.latest ? 'v' + esc(u.latest) + (u.latest === u.version ? ' ✓' : ' · update available') : 'couldn’t check'}</b>`;
    const o = u.os;
    const needReboot = u.reboot_required || (o && o.reboot_required);
    q('#st-os').innerHTML = `<span>Last checked</span><b>${ago(o && o.checked)}</b>
      <span>Updates</span><b>${o ? (o.count ? o.count + ' available' + (o.reboot_likely ? ' · needs reboot' : '') : 'none') : '–'}</b>
      <span>Reboot</span><b class="${needReboot ? 'warn' : ''}">${needReboot ? 'needed' : 'not needed'}</b>`;
    ['#st-app-check', '#st-app-update', '#st-os-check', '#st-os-install'].forEach((id) => (q(id).disabled = running || !u.host_helper));
    q('#st-app-update').classList.toggle('primary', !!(u.latest && u.latest !== u.version));
    q('#st-os-install').classList.toggle('primary', !!(o && o.count));
    markGear(u);
    S.timer = setTimeout(refresh, running ? 1500 : 8000);
  }

  async function refreshInfo() {
    clearTimeout(S.infoTimer);
    if (!$('view-settings').classList.contains('active')) return;
    try {
      const i = await api('/api/panel/info');
      const h = i.host || {};
      q('#st-info').innerHTML = `
        <span>Admin portal</span><b>${esc(i.portal || '–')}</b>
        <span>Name</span><b>${esc(h.hostname || '–')}</b>
        <span>Address</span><b>${esc((h.ips || []).join(', ') || '–')}</b>
        <span>CPU temp</span><b class="${h.throttled && h.throttled !== '0x0' ? 'warn' : ''}">${h.cpu_temp_c ?? '–'} °C${h.throttled && h.throttled !== '0x0' ? ' · throttled' : ''}</b>
        <span>Uptime</span><b>${h.uptime_seconds ? fmtUp(h.uptime_seconds) : '–'}</b>
        <span>Model</span><b>${esc(h.model || '–')}</b>`;
      setHTML(q('#st-qr'), i.portal ? QR.svg(i.portal) + '<span>Scan to open the admin portal</span>' : '');
    } catch { /* ignore */ }
    S.infoTimer = setTimeout(refreshInfo, 10000);
  }

  // Small teal light on the Settings gear when an update is waiting.
  function markGear(u) {
    const avail = (u.latest && u.latest !== u.version) || (u.os && u.os.count);
    $('settings-btn').classList.toggle('has-update', !!avail);
  }
  async function poll() {
    try { markGear(await api('/api/updates')); } catch { /* ignore */ }
  }
  setTimeout(poll, 5000);
  setInterval(poll, 15 * 60 * 1000);

  function onShow() {
    if (!S.built) build();
    refresh();
    refreshInfo();
  }

  return { onShow };
})();
window.SETTINGS = SETTINGS;
