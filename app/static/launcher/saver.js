// Screen saver: EngBook-style engineering sketch of the panel's host name on a moving
// blueprint background. The sketch redraws every few seconds at a new spot (burn-in safe).
// The first touch only dismisses it.
'use strict';

const SAVER = (() => {
  const S = { on: false, host: '', ip: '', version: '', cycleT: null, tickT: null };
  let el;

  function build() {
    el = document.createElement('div');
    el.id = 'saver';
    el.hidden = true;
    el.innerHTML = `
      <div class="sv-grid"></div>
      <svg class="sv-deco" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
        <g class="sv-target" transform="translate(240 190)"><circle r="46"/><circle r="70" class="dash spin"/><path d="M-90 0 H90 M0 -90 V90"/></g>
        <g class="sv-target" transform="translate(1330 680)"><circle r="34"/><circle r="56" class="dash spin rev"/><path d="M-74 0 H74 M0 -74 V74"/></g>
        <g class="sv-dimv" transform="translate(1480 120)"><path d="M0 0 H22 M0 300 H22 M11 0 V300"/><path class="ah" d="M11 0 l-4 11 h8 z M11 300 l-4 -11 h8 z"/></g>
        <g class="sv-dimh" transform="translate(140 790)"><path d="M0 0 V22 M420 0 V22 M0 11 H420"/><path class="ah" d="M0 11 l11 -4 v8 z M420 11 l-11 -4 v8 z"/></g>
        <path class="sv-arc" d="M1050 120 A160 160 0 0 1 1210 280"/>
      </svg>
      <div class="sv-coord tl" id="sv-c1"></div>
      <div class="sv-coord br" id="sv-c2"></div>
      <div class="sv-title" id="sv-title"></div>
      <div class="sv-sketch" id="sv-sketch"></div>`;
    document.body.appendChild(el);
    // The first touch only wakes the panel: it never reaches the page underneath.
    // Hide only when the finger lifts, then swallow the click that follows, so the
    // tap can't land on a button that was underneath.
    el.addEventListener('pointerdown', (e) => { e.preventDefault(); e.stopPropagation(); });
    el.addEventListener('pointerup', (e) => {
      e.preventDefault(); e.stopPropagation();
      const swallow = (ev) => { ev.preventDefault(); ev.stopPropagation(); };
      document.addEventListener('click', swallow, true);
      setTimeout(() => document.removeEventListener('click', swallow, true), 500);
      hide();
      sendWs({ type: 'saver_off' });
    });
  }

  function sketchSvg() {
    const esc2 = (s) => esc(s);
    return `<svg viewBox="0 0 640 260" aria-hidden="true">
      <path class="guide" d="M10 176 H630 M10 112 H630 M160 30 V230"/>
      <g transform="translate(20 52)">
        <path class="ln l1" pathLength="1" d="M10 6 H112 Q122 6 122 16 V110 Q122 120 112 120 H10 Q2 120 2 112 V14 Q2 6 10 6 Z"/>
        <path class="ln l2" pathLength="1" d="M30 6 V120"/>
        <path class="ln l3" pathLength="1" d="M44 34 H104"/>
        <path class="ln l4" pathLength="1" d="M44 56 H104"/>
        <path class="ln l5" pathLength="1" d="M48 120 L40 150 M82 120 L90 150 M30 150 H100"/>
        <path class="ln zig" pathLength="1" d="M44 96 L56 84 L68 96 L80 84 L92 96 L104 84"/>
      </g>
      <text class="word" id="sv-word" x="176" y="176">${esc2(S.host || 'PANEL')}</text>
      <path class="dim" id="sv-dim" d="M178 196 V214 M590 196 V214 M178 206 H590"/>
      <path class="arw" id="sv-arw" d="M178 206 l11 -4 v8 z M590 206 l-11 -4 v8 z"/>
      <text class="tag" id="sv-tag" x="384" y="234" text-anchor="middle">TOUCH PANEL${S.ip ? ' · ' + esc2(S.ip) : ''}</text>
      <text class="ver" id="sv-ver" x="590" y="98" text-anchor="end">v${esc2(S.version)}</text>
      <text class="status" id="sv-status" x="320" y="258" text-anchor="middle"></text>
    </svg>`;
  }

  // Fit the host name into the wordmark space and stretch the dimension line under it.
  function fitWord() {
    const w = document.getElementById('sv-word');
    if (!w) return;
    let size = 92;
    w.style.fontSize = size + 'px';
    let len = w.getComputedTextLength();
    if (len > 440) { size = Math.max(24, Math.floor(size * 440 / len)); w.style.fontSize = size + 'px'; len = w.getComputedTextLength(); }
    const x1 = 178, x2 = Math.round(178 + len);
    document.getElementById('sv-dim').setAttribute('d', `M${x1} 196 V214 M${x2} 196 V214 M${x1} 206 H${x2}`);
    document.getElementById('sv-arw').setAttribute('d', `M${x1} 206 l11 -4 v8 z M${x2} 206 l-11 -4 v8 z`);
    document.getElementById('sv-tag').setAttribute('x', Math.round((x1 + x2) / 2));
    document.getElementById('sv-status').setAttribute('x', Math.round((x1 + x2) / 2));
    document.getElementById('sv-ver').setAttribute('x', Math.max(x2, 400));
  }

  // One loop: draw the sketch at a random spot, hold it, fade it, repeat.
  function cycle() {
    const box = document.getElementById('sv-sketch');
    box.classList.remove('out');
    const W = innerWidth, H = innerHeight;
    const sw = Math.min(680, W * 0.62), sh = sw * 260 / 640;
    box.style.width = sw + 'px';
    box.style.left = Math.round(W * 0.04 + Math.random() * Math.max(0, W * 0.92 - sw)) + 'px';
    box.style.top = Math.round(H * 0.06 + Math.random() * Math.max(0, H * 0.78 - sh)) + 'px';
    box.innerHTML = sketchSvg();
    fitWord();
    // Shift the grid too, so no line stays on the same pixels (burn-in).
    const grid = el.querySelector('.sv-grid');
    if (grid) grid.style.transform = `translate(${Math.round(Math.random() * 120)}px, ${Math.round(Math.random() * 96)}px)`;
    tick();
    S.cycleT = setTimeout(() => {
      box.classList.add('out');
      S.cycleT = setTimeout(cycle, 900);
    }, 11000);
  }

  function pad(n, w) { return String(Math.abs(n).toFixed(1)).padStart(w, '0'); }
  let cx = 412, cy = 218;
  function tick() {
    const now = new Date();
    const t = now.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: !(cfg && cfg.display.clock_24h) });
    const d = now.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' }).toUpperCase();
    const st = document.getElementById('sv-status');
    if (st) st.textContent = `${t} · ${d}`;
    cx += (Math.random() - 0.5) * 6; cy += (Math.random() - 0.5) * 6;
    document.getElementById('sv-c1').textContent = `X ${pad(cx, 6)}  Y ${pad(cy, 6)}  Z 000.0`;
    document.getElementById('sv-c2').textContent = `GRID 24 mm · SCALE 1:1 · ${now.toTimeString().slice(0, 8)}`;
  }

  async function show() {
    if (!el) build();
    if (S.on) return;
    S.on = true;
    try {
      const i = await (await fetch('/api/panel/info')).json();
      S.host = (i.host && i.host.hostname) || cfg?.panel?.name || 'PANEL';
      S.ip = (i.host && i.host.ips && i.host.ips[0]) || '';
      S.version = i.version || '';
    } catch { S.host = S.host || cfg?.panel?.name || 'PANEL'; }
    if (!S.on) return;
    document.getElementById('sv-title').innerHTML =
      `<span>DWG</span><b>${esc(S.host)}</b><span>REV</span><b>v${esc(S.version)}</b><span>SHEET</span><b>1 / 1</b>`;
    el.hidden = false;
    el.classList.add('on');
    cycle();
    S.tickT = setInterval(tick, 1000);
  }

  function hide() {
    S.on = false;
    clearTimeout(S.cycleT); clearInterval(S.tickT);
    if (!el) return;
    el.classList.remove('on');
    el.hidden = true;
    document.getElementById('sv-sketch').innerHTML = '';
  }

  return { show, hide, set: (on) => (on ? show() : hide()) };
})();
window.SAVER = SAVER;
