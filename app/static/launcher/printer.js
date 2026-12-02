// Touch-first Printer page (Moonraker via the dashboard service).
'use strict';

const PP = (() => {
  const S = { built: false, tab: 'print', step: 10, ext: 10, files: null, cams: null, cam: 0,
              live: true, snapTimer: null, thumbFile: null, last: {} };
  const q = (sel) => document.querySelector('#view-printer ' + sel);

  // ---------------------------------------------------------------- helpers
  async function api(path, body) {
    const opts = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const r = await fetch(path, opts);
    return r.json();
  }
  function gcode(script, label) {
    return api('/api/printer/gcode', { script, label }).then((r) => {
      if (!r.ok) showAlert({ title: label + ' failed', message: r.error || '', level: 'error' });
    });
  }
  const p = () => S.last || {};
  const printing = () => p().state === 'printing';
  const busy = () => ['printing', 'paused'].includes(p().state);
  const ready = () => p().online && p().klippy === 'ready';
  const homed = (axes) => [...axes].every((a) => (p().homed || '').includes(a));
  const fmtDur = (s) => {
    if (s == null || s < 0) return '–';
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
    return h ? `${h}h ${m}m` : `${m}m`;
  };
  const baseName = (f) => (f || '').split('/').pop().replace(/\.(gcode|gco|g)$/i, '');

  // Press-and-hold buttons: anything with data-hold runs its handler only after a full hold.
  function wireHold(root) {
    root.querySelectorAll('[data-hold]:not([data-wired])').forEach((btn) => {
      btn.dataset.wired = '1';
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
          if (k >= 1) { reset(); btn._onHold && btn._onHold(); } else raf = requestAnimationFrame(tick);
        };
        raf = requestAnimationFrame(tick);
      });
      ['pointerup', 'pointerleave', 'pointercancel'].forEach((ev) => btn.addEventListener(ev, reset));
    });
  }
  function holdBtn(label, cls, fn) {
    const b = document.createElement('button');
    b.className = 'pp-btn hold ' + (cls || '');
    b.dataset.hold = '1';
    b.innerHTML = `${label}<small>hold</small>`;
    b._onHold = fn;
    return b;
  }

  // ---------------------------------------------------------------- modals
  function modal(html, setup) {
    const m = $('modal');
    m.innerHTML = `<div class="pp-modal">${html}</div>`;
    m.hidden = false;
    m.onclick = (e) => { if (e.target === m) close(); };
    function close() { m.hidden = true; m.innerHTML = ''; }
    setup && setup(m.firstElementChild, close);
    wireHold(m);
    return close;
  }

  function confirmRun(title, text, okLabel, fn) {
    modal(`<h3>${esc(title)}</h3>${text ? `<p>${text}</p>` : ''}
      <div class="pp-row end"><button class="pp-btn" data-x>Cancel</button><button class="pp-btn primary" data-ok>${esc(okLabel)}</button></div>`,
    (el, close) => {
      el.querySelector('[data-x]').onclick = close;
      el.querySelector('[data-ok]').onclick = () => { close(); fn(); };
    });
  }

  function keypad(title, value, max, fn) {
    let v = String(value || '');
    modal(`<h3>${esc(title)}</h3><div class="pp-kp-val"></div>
      <div class="pp-kp">${[1, 2, 3, 4, 5, 6, 7, 8, 9, 'C', 0, '⌫'].map((k) => `<button class="pp-btn" data-k="${k}">${k}</button>`).join('')}</div>
      <div class="pp-row end"><button class="pp-btn" data-x>Cancel</button><button class="pp-btn" data-zero>Off</button><button class="pp-btn primary" data-ok>Set</button></div>`,
    (el, close) => {
      const show = () => (el.querySelector('.pp-kp-val').textContent = (v || '0') + '°');
      show();
      el.querySelectorAll('[data-k]').forEach((b) => (b.onclick = () => {
        const k = b.dataset.k;
        if (k === 'C') v = ''; else if (k === '⌫') v = v.slice(0, -1);
        else if (v.length < 3) v = (v === '0' ? '' : v) + k;
        show();
      }));
      el.querySelector('[data-x]').onclick = close;
      el.querySelector('[data-zero]').onclick = () => { close(); fn(0); };
      el.querySelector('[data-ok]').onclick = () => {
        const n = Math.min(max, parseInt(v || '0', 10));
        close(); fn(n);
      };
    });
  }

  // ---------------------------------------------------------------- build
  function build() {
    const root = $('view-printer');
    root.innerHTML = `
      <div class="pp-top">
        <div class="pp-tabs">
          <button data-tab="print">Print</button><button data-tab="control">Control</button>
          <button data-tab="macros">Macros</button><button data-tab="files">Files</button>
          <button data-tab="web">Web UI</button>
        </div>
        <div class="pp-state"><span id="pp-msg" class="muted"></span><span id="pp-pill" class="pill"></span></div>
      </div>
      <div class="pp-body">
        <section data-pp="print" class="pp-print">
          <div class="card pp-job">
            <div class="pp-thumbbox"><img id="pp-thumb" alt=""></div>
            <div class="pp-jobinfo">
              <div id="pp-file" class="pp-file"></div>
              <div id="pp-pct" class="pp-pct"></div>
              <div class="bar pp-bar"><div id="pp-bar" class="bar-fill"></div></div>
              <div id="pp-stats" class="pp-stats"></div>
              <div id="pp-actions" class="pp-row"></div>
            </div>
          </div>
          <div class="card pp-tempcard" id="pp-temps-a"></div>
          <div class="card pp-cam">
            <div class="pp-row between"><h4 id="pp-cam-name">Camera</h4>
              <div class="pp-row"><button class="pp-btn small" id="pp-cam-mode">Live</button><button class="pp-btn small" id="pp-cam-next" hidden>Next</button></div></div>
            <div class="pp-cambox"><img id="pp-cam" alt=""><div id="pp-cam-msg" class="muted"></div></div>
          </div>
        </section>

        <section data-pp="control" class="pp-control">
          <div class="card pp-jog">
            <div class="pp-row between"><h4>Move</h4><div id="pp-pos" class="pp-pos"></div></div>
            <div class="pp-seg" id="pp-steps">${[0.1, 1, 10, 50].map((n) => `<button data-step="${n}">${n} mm</button>`).join('')}</div>
            <div class="pp-jogpad">
              <div class="pp-xy">
                <span></span><button class="pp-btn jog" data-jog="Y+">Y+</button><span></span>
                <button class="pp-btn jog" data-jog="X-">X−</button><button class="pp-btn jog home" data-home="X Y">⌂ XY</button><button class="pp-btn jog" data-jog="X+">X+</button>
                <span></span><button class="pp-btn jog" data-jog="Y-">Y−</button><span></span>
              </div>
              <div class="pp-z">
                <button class="pp-btn jog" data-jog="Z+">Z+</button>
                <button class="pp-btn jog home" data-home="Z">⌂ Z</button>
                <button class="pp-btn jog" data-jog="Z-">Z−</button>
              </div>
            </div>
            <div class="pp-row wrap" id="pp-motion"></div>
          </div>
          <div class="pp-col">
            <div class="card pp-tempcard" id="pp-temps-b"></div>
            <div class="card">
              <h4>Extruder</h4>
              <div class="pp-row"><div class="pp-seg" id="pp-ext">${[5, 10, 25, 50].map((n) => `<button data-ext="${n}">${n}</button>`).join('')}</div>
                <button class="pp-btn" data-extrude="-1">Retract</button><button class="pp-btn" data-extrude="1">Extrude</button></div>
              <h4 style="margin-top:14px">Part fan · <span id="pp-fan"></span></h4>
              <div class="pp-row">${[0, 25, 50, 75, 100].map((n) => `<button class="pp-btn" data-fan="${n}">${n === 0 ? 'Off' : n + '%'}</button>`).join('')}</div>
              <div class="pp-row" style="margin-top:14px">
                <div class="pp-adj"><span>Speed</span><button class="pp-btn" data-adj="speed:-5">−</button><b id="pp-speed"></b><button class="pp-btn" data-adj="speed:5">+</button></div>
                <div class="pp-adj"><span>Flow</span><button class="pp-btn" data-adj="flow:-1">−</button><b id="pp-flow"></b><button class="pp-btn" data-adj="flow:1">+</button></div>
              </div>
            </div>
          </div>
        </section>

        <section data-pp="macros"><div class="pp-macros" id="pp-macros"></div></section>
        <section data-pp="web" class="pp-web"></section>
        <section data-pp="files">
          <div class="pp-row between"><h4 id="pp-files-title">Files</h4><button class="pp-btn small" id="pp-files-refresh">Refresh</button></div>
          <div class="pp-files" id="pp-files"></div>
        </section>
      </div>`;

    root.querySelectorAll('.pp-tabs button').forEach((b) => (b.onclick = () => setTab(b.dataset.tab)));
    root.querySelectorAll('[data-step]').forEach((b) => (b.onclick = () => { S.step = +b.dataset.step; paintSeg(); }));
    root.querySelectorAll('[data-ext]').forEach((b) => (b.onclick = () => { S.ext = +b.dataset.ext; paintSeg(); }));
    root.querySelectorAll('[data-jog]').forEach((b) => (b.onclick = () => jog(b.dataset.jog)));
    root.querySelectorAll('[data-home]').forEach((b) => (b.onclick = () => gcode('G28 ' + b.dataset.home, 'Homing')));
    root.querySelectorAll('[data-extrude]').forEach((b) => (b.onclick = () => extrude(+b.dataset.extrude)));
    root.querySelectorAll('[data-fan]').forEach((b) => (b.onclick = () => {
      const n = +b.dataset.fan;
      gcode(n ? `M106 S${Math.round(n * 2.55)}` : 'M107', 'Fan');
    }));
    root.querySelectorAll('[data-adj]').forEach((b) => (b.onclick = () => {
      const [what, d] = b.dataset.adj.split(':');
      const cur = what === 'speed' ? p().speed_factor : p().flow_factor;
      const n = Math.max(10, Math.min(300, (cur || 100) + +d));
      gcode(`${what === 'speed' ? 'M220' : 'M221'} S${n}`, what === 'speed' ? 'Speed' : 'Flow');
    }));
    q('#pp-cam-mode').onclick = () => { S.live = !S.live; startCam(); };
    q('#pp-cam-next').onclick = () => { S.cam = (S.cam + 1) % (S.cams || [1]).length; startCam(); };
    q('#pp-files-refresh').onclick = () => loadFiles(true);
    paintSeg();
    S.built = true;
  }

  function paintSeg() {
    document.querySelectorAll('#pp-steps button').forEach((b) => b.classList.toggle('on', +b.dataset.step === S.step));
    document.querySelectorAll('#pp-ext button').forEach((b) => b.classList.toggle('on', +b.dataset.ext === S.ext));
  }

  function setTab(t) {
    S.tab = t;
    document.querySelectorAll('#view-printer .pp-tabs button').forEach((b) => b.classList.toggle('on', b.dataset.tab === t));
    document.querySelectorAll('#view-printer [data-pp]').forEach((s) => s.classList.toggle('on', s.dataset.pp === t));
    if (t === 'files') loadFiles(false);
    // The printer's own web UI (Fluidd/Mainsail) loads only while its tab is open.
    const web = q('[data-pp="web"]');
    if (t === 'web' && S.app) {
      if (!web.firstChild || web.dataset.url !== S.app.url) {
        web.innerHTML = '';
        const f = document.createElement('iframe');
        f.src = S.app.url;
        f.allow = 'fullscreen; autoplay';
        applyView(f, S.app, web.clientWidth);
        web.appendChild(f);
        web.dataset.url = S.app.url;
      }
    } else if (web && web.firstChild) {
      web.innerHTML = '';
      web.dataset.url = '';
    }
    $('view-printer').classList.toggle('web-open', t === 'web');
    startCam();
    render(S.last);
  }

  // ---------------------------------------------------------------- actions
  function jog(dir) {
    const axis = dir[0], sign = dir[1] === '-' ? -1 : 1;
    if (printing()) return showAlert({ title: 'Printing', message: 'Moves are locked while a print is running.', level: 'warn', timeout: 4 });
    if (!homed(axis.toLowerCase())) return showAlert({ title: 'Home first', message: `The ${axis} axis isn’t homed yet. Tap ⌂ or Home all.`, level: 'warn', timeout: 5 });
    const step = axis === 'Z' ? Math.min(S.step, 10) : S.step;
    const feed = axis === 'Z' ? 600 : 6000;
    gcode(`G91\nG1 ${axis}${(sign * step).toFixed(2)} F${feed}\nG90`, 'Move');
  }

  function extrude(sign) {
    const he = (p().heaters || []).find((h) => h.id === 'extruder');
    if (!he || he.temp < 170) return showAlert({ title: 'Hotend too cold', message: 'Heat the hotend to at least 170° first.', level: 'warn', timeout: 5 });
    gcode(`M83\nG1 E${sign * S.ext} F300`, sign > 0 ? 'Extrude' : 'Retract');
  }

  function setTemp(h, t) {
    const name = h.id.includes(' ') ? h.id.split(' ')[1] : h.id;
    gcode(`SET_HEATER_TEMPERATURE HEATER=${name} TARGET=${t}`, h.name + ' temperature');
  }

  function preset(pr) {
    for (const h of p().heaters || []) if (pr[h.id] != null) setTemp(h, pr[h.id]);
  }

  // ---------------------------------------------------------------- render
  function tempsHtml(full) {
    const pp = p();
    const rows = (pp.heaters || []).map((h) => `
      <div class="pp-heater">
        <span class="pp-hname">${esc(h.name)}</span>
        <span class="pp-htemp">${h.temp.toFixed(0)}°</span>
        ${full ? `<button class="pp-btn small" data-tadj="${h.id}:-5">−5</button>` : ''}
        <button class="pp-btn pp-target ${h.target ? 'on' : ''}" data-target="${h.id}">${h.target ? h.target + '°' : 'Off'}</button>
        ${full ? `<button class="pp-btn small" data-tadj="${h.id}:5">+5</button>` : ''}
        <span class="pp-power"><i style="width:${h.power}%"></i></span>
      </div>`).join('');
    const sensors = (pp.sensors || []).map((s) => `<span>${esc(s.name)} <b>${s.temp.toFixed(0)}°</b></span>`).join('');
    const presets = (cfg.moonraker.presets || []).map((pr, i) => `<button class="pp-btn" data-preset="${i}">${esc(pr.name)}</button>`).join('');
    return `<div class="pp-row between"><h4>Temperatures</h4><div class="pp-sensors">${sensors}</div></div>${rows}
      <div class="pp-row wrap">${presets}<button class="pp-btn danger" data-allofff>All off</button></div>`;
  }

  function wireTemps(el) {
    el.querySelectorAll('[data-target]').forEach((b) => (b.onclick = () => {
      const h = p().heaters.find((x) => x.id === b.dataset.target);
      keypad(h.name + ' target', h.target, h.id === 'extruder' ? 300 : 130, (t) => setTemp(h, t));
    }));
    el.querySelectorAll('[data-tadj]').forEach((b) => (b.onclick = () => {
      const [id, d] = b.dataset.tadj.split(':');
      const h = p().heaters.find((x) => x.id === id);
      setTemp(h, Math.max(0, (h.target || (id === 'extruder' ? 180 : 50)) + +d));
    }));
    el.querySelectorAll('[data-preset]').forEach((b) => (b.onclick = () => preset(cfg.moonraker.presets[+b.dataset.preset])));
    const off = el.querySelector('[data-allofff]');
    if (off) off.onclick = () => gcode('TURN_OFF_HEATERS', 'Heaters off');
  }

  function renderTemps() {
    // Rebuild only when the heater layout changes; otherwise update numbers in place.
    for (const [id, full] of [['#pp-temps-a', false], ['#pp-temps-b', true]]) {
      const el = q(id);
      const sig = (p().heaters || []).map((h) => h.id).join() + (p().sensors || []).map((s) => s.id).join() + JSON.stringify(cfg.moonraker.presets);
      if (el.dataset.sig !== sig) { el.innerHTML = tempsHtml(full); el.dataset.sig = sig; wireTemps(el); continue; }
      (p().heaters || []).forEach((h, i) => {
        const row = el.querySelectorAll('.pp-heater')[i];
        if (!row) return;
        row.querySelector('.pp-htemp').textContent = h.temp.toFixed(0) + '°';
        const t = row.querySelector('.pp-target');
        t.textContent = h.target ? h.target + '°' : 'Off';
        t.classList.toggle('on', !!h.target);
        row.querySelector('.pp-power i').style.width = h.power + '%';
      });
      el.querySelectorAll('.pp-sensors b').forEach((b, i) => (b.textContent = (p().sensors[i]?.temp ?? 0).toFixed(0) + '°'));
    }
  }

  function renderJob() {
    const pp = p();
    const active = busy();
    const done = ['complete', 'cancelled', 'error'].includes(pp.state);
    q('#pp-file').textContent = pp.file ? baseName(pp.file) : 'No print running';
    q('#pp-pct').textContent = active || done ? pp.progress + '%' : '';
    q('#pp-bar').style.width = (active || done ? pp.progress : 0) + '%';
    q('#pp-stats').innerHTML = active ? `
      <span><small>Elapsed</small>${fmtDur(pp.elapsed_seconds)}</span>
      <span><small>Left</small>${fmtDur(pp.eta_seconds)}</span>
      <span><small>Layer</small>${pp.layer ? pp.layer + ' / ' + (pp.layers || '?') : '–'}</span>
      <span><small>Z</small>${pp.position ? pp.position[2].toFixed(2) : '–'}</span>
      <span><small>Speed</small>${pp.speed_factor}%</span>
      <span><small>Flow</small>${pp.flow_factor}%</span>` : '';
    // thumbnail
    if (pp.file !== S.thumbFile) {
      S.thumbFile = pp.file;
      const img = q('#pp-thumb');
      img.hidden = !pp.file;
      if (pp.file) img.src = '/api/printer/thumb?large=1&filename=' + encodeURIComponent(pp.file);
      img.onerror = () => (img.hidden = true);
    }
    // actions (rebuilt only when the state changes)
    const key = [pp.state, pp.klippy, !!pp.file].join();
    const box = q('#pp-actions');
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    box.innerHTML = '';
    if (pp.klippy && pp.klippy !== 'ready') {
      box.append(holdBtn('Firmware restart', 'warn', () => api('/api/printer/action/firmware_restart', {})));
    } else if (pp.state === 'printing') {
      box.append(holdBtn('Pause', '', () => api('/api/printer/action/pause', {})),
                 holdBtn('Cancel', 'danger', () => api('/api/printer/action/cancel', {})));
    } else if (pp.state === 'paused') {
      box.append(holdBtn('Resume', 'primary', () => api('/api/printer/action/resume', {})),
                 holdBtn('Cancel', 'danger', () => api('/api/printer/action/cancel', {})));
    } else {
      if (done && pp.file) box.append(holdBtn('Print again', 'primary', () => startFile(pp.file)));
      const b = document.createElement('button');
      b.className = 'pp-btn'; b.textContent = 'Choose a file';
      b.onclick = () => setTab('files');
      box.append(b);
    }
    wireHold(box);
  }

  function renderControl() {
    const pp = p();
    const pos = pp.position || [0, 0, 0];
    const hb = (a) => `<i class="${(pp.homed || '').includes(a) ? 'ok' : ''}">${a.toUpperCase()}</i>`;
    q('#pp-pos').innerHTML = `${hb('x')} ${pos[0].toFixed(1)} &nbsp; ${hb('y')} ${pos[1].toFixed(1)} &nbsp; ${hb('z')} ${pos[2].toFixed(2)}`;
    q('#pp-fan').textContent = (pp.fan || 0) + '%';
    q('#pp-speed').textContent = (pp.speed_factor || 100) + '%';
    q('#pp-flow').textContent = (pp.flow_factor || 100) + '%';
    const lock = printing() || !ready();
    document.querySelectorAll('#view-printer .jog, #view-printer [data-extrude]').forEach((b) => (b.disabled = lock));
    const key = (pp.has || []).join() + lock;
    const box = q('#pp-motion');
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    const btn = (label, fn, cls = '') => { const b = document.createElement('button'); b.className = 'pp-btn ' + cls; b.textContent = label; b.disabled = lock; b.onclick = fn; return b; };
    box.innerHTML = '';
    box.append(btn('⌂ Home all', () => gcode('G28', 'Homing'), 'primary'));
    if ((pp.has || []).includes('quad_gantry_level')) box.append(btn('QGL', () => gcode('QUAD_GANTRY_LEVEL', 'Quad gantry level')));
    if ((pp.has || []).includes('z_tilt')) box.append(btn('Z tilt', () => gcode('Z_TILT_ADJUST', 'Z tilt')));
    if ((pp.has || []).includes('bed_mesh')) box.append(btn('Bed mesh', () => confirmRun('Calibrate bed mesh?', 'The printer must be homed and leveled. This takes a few minutes.', 'Start', () => gcode('BED_MESH_CALIBRATE', 'Bed mesh'))));
    box.append(btn('Motors off', () => confirmRun('Turn motors off?', 'The printer will need to home again before moving.', 'Motors off', () => gcode('M84', 'Motors off'))));
  }

  function renderMacros() {
    const list = p().macros || [];
    const box = q('#pp-macros');
    const key = list.join() + printing();
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    box.innerHTML = list.length ? '' : '<p class="muted">No macros found.</p>';
    for (const m of list) {
      const b = document.createElement('button');
      b.className = 'pp-btn macro';
      b.textContent = m.replace(/_/g, ' ');
      b.onclick = () => confirmRun('Run ' + m + '?', printing() ? '<b style="color:var(--warn)">A print is running.</b> Make sure this macro is safe to run now.' : '', 'Run', () => gcode(m, m));
      box.append(b);
    }
  }

  function render(pp) {
    if (pp) S.last = pp;
    if (!S.built || !cfg) return;
    const x = p();
    const st = !x.online ? 'offline' : (x.klippy !== 'ready' ? (x.klippy || 'error') : x.state);
    q('#pp-pill').className = 'pill ' + st;
    q('#pp-pill').textContent = st || '–';
    q('#pp-msg').textContent = x.online && x.klippy !== 'ready' ? x.message : '';
    renderTemps();
    if (S.tab === 'print') renderJob();
    if (S.tab === 'control') renderControl();
    if (S.tab === 'macros') renderMacros();
  }

  // ---------------------------------------------------------------- files
  async function loadFiles(force) {
    if (S.files && !force) return paintFiles();
    q('#pp-files').innerHTML = '<p class="muted">Loading…</p>';
    const r = await api('/api/printer/files');
    S.files = r.files || [];
    if (!r.ok) { q('#pp-files').innerHTML = `<p class="muted">Couldn’t load files: ${esc(r.error)}</p>`; return; }
    paintFiles();
  }

  function paintFiles() {
    const box = q('#pp-files');
    q('#pp-files-title').textContent = `Files (${S.files.length})`;
    box.innerHTML = '';
    for (const f of S.files) {
      const row = document.createElement('button');
      row.className = 'pp-file-row';
      row.innerHTML = `<img loading="lazy" src="/api/printer/thumb?filename=${encodeURIComponent(f.path)}" onerror="this.style.visibility='hidden'">
        <span class="pp-fname">${esc(baseName(f.path))}</span>
        <span class="muted">${new Date(f.modified * 1000).toLocaleDateString()}</span>`;
      row.onclick = () => fileDetail(f);
      box.append(row);
    }
  }

  async function fileDetail(f) {
    const close = modal(`<div class="pp-fd"><img src="/api/printer/thumb?large=1&filename=${encodeURIComponent(f.path)}" onerror="this.style.display='none'">
      <div><h3>${esc(baseName(f.path))}</h3><div class="pp-meta muted">Loading details…</div></div></div>
      <div class="pp-row end"><button class="pp-btn" data-x>Close</button><span data-start></span></div>`,
    (el, closeFn) => { el.querySelector('[data-x]').onclick = closeFn; });
    const el = $('modal').firstElementChild;
    const slot = el.querySelector('[data-start]');
    if (busy()) slot.outerHTML = '<span class="muted">A print is already running</span>';
    else { const b = holdBtn('Start print', 'primary', () => { close(); startFile(f.path); }); slot.replaceWith(b); wireHold(el); }
    const m = await api('/api/printer/metadata?filename=' + encodeURIComponent(f.path));
    const meta = el.querySelector('.pp-meta');
    if (meta && m.ok) {
      meta.innerHTML = [
        m.estimated_time ? `Time <b>${fmtDur(m.estimated_time)}</b>` : '',
        m.filament_total ? `Filament <b>${(m.filament_total / 1000).toFixed(1)} m</b>` : '',
        m.filament_type ? `Material <b>${esc(m.filament_type)}</b>` : '',
        m.layer_height ? `Layer <b>${m.layer_height} mm</b>` : '',
        m.object_height ? `Height <b>${m.object_height} mm</b>` : '',
      ].filter(Boolean).join('<br>') || 'No details in this file';
    }
  }

  async function startFile(path) {
    const r = await api('/api/printer/start', { filename: path });
    if (!r.ok) showAlert({ title: 'Couldn’t start print', message: r.error || '', level: 'error' });
    else setTab('print');
  }

  // ---------------------------------------------------------------- camera
  function stopCam() {
    clearInterval(S.snapTimer);
    S.snapTimer = null;
    const img = q('#pp-cam');
    if (img) img.removeAttribute('src');
  }

  async function startCam() {
    stopCam();
    if (!S.built || S.tab !== 'print' || !document.getElementById('view-printer').classList.contains('active')) return;
    if (!S.cams) {
      const r = await api('/api/printer/webcams');
      S.cams = r.webcams || [];
    }
    const img = q('#pp-cam'), msg = q('#pp-cam-msg');
    q('#pp-cam-next').hidden = S.cams.length < 2;
    if (!S.cams.length) { msg.textContent = 'No camera configured in Moonraker'; q('#pp-cam-mode').hidden = true; return; }
    const c = S.cams[S.cam] || S.cams[0];
    q('#pp-cam-name').textContent = c.name;
    const canLive = c.stream && /mjpeg|ipstream/i.test(c.service || 'mjpeg');
    const live = S.live && canLive;
    q('#pp-cam-mode').textContent = live ? 'Live' : 'Snapshot';
    img.style.transform = `rotate(${c.rotation || 0}deg) scale(${c.flip_h ? -1 : 1}, ${c.flip_v ? -1 : 1})`;
    msg.textContent = '';
    img.onerror = () => { msg.textContent = 'Camera not reachable'; };
    img.onload = () => { msg.textContent = ''; };
    if (live) img.src = c.stream;
    else if (c.snapshot) {
      const snap = () => { img.src = c.snapshot + (c.snapshot.includes('?') ? '&' : '?') + 't=' + Date.now(); };
      snap();
      S.snapTimer = setInterval(snap, 1000);
    } else msg.textContent = 'This camera has no snapshot address';
  }

  // ---------------------------------------------------------------- public
  function onShow(app) {
    if (app) S.app = app;
    if (!S.built) { build(); setTab('print'); }
    else { if (S.tab === 'web') setTab('web'); startCam(); }
    render(S.last);
  }

  // Stop the camera when another page is shown (saves CPU on the Pi).
  new MutationObserver(() => {
    if (!document.getElementById('view-printer').classList.contains('active')) {
      stopCam();
      const web = q('[data-pp="web"]');
      if (web && web.firstChild) { web.innerHTML = ''; web.dataset.url = ''; }
    }
  }).observe(document.getElementById('view-printer'), { attributes: true, attributeFilter: ['class'] });

  return { onShow, render };
})();
window.PP = PP;
