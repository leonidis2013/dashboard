// Straighten a photo of a CD cover or case: drag the four corners, get a flat picture.
'use strict';

const PHOTO = (() => {
  const MAX = 2600; // enough detail for small print, and safe for phone memory

  async function load(file) {
    const url = URL.createObjectURL(file);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      const k = Math.min(1, MAX / Math.max(img.naturalWidth, img.naturalHeight));
      const c = document.createElement('canvas');
      c.width = Math.round(img.naturalWidth * k); c.height = Math.round(img.naturalHeight * k);
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
      return c;
    } catch { throw new Error('That picture can’t be opened'); } finally { URL.revokeObjectURL(url); }
  }

  function turn(src) {
    const c = document.createElement('canvas');
    c.width = src.height; c.height = src.width;
    const x = c.getContext('2d');
    x.translate(c.width, 0); x.rotate(Math.PI / 2); x.drawImage(src, 0, 0);
    return c;
  }

  // Map the unit square onto the four corners (perspective), for reading source pixels.
  function mapping([a, b, c, d]) {
    const sx = a.x - b.x + c.x - d.x, sy = a.y - b.y + c.y - d.y;
    const d1x = b.x - c.x, d1y = b.y - c.y, d2x = d.x - c.x, d2y = d.y - c.y;
    const det = d1x * d2y - d2x * d1y;
    const g = (sx * d2y - d2x * sy) / det, h = (d1x * sy - sx * d1y) / det;
    return [b.x - a.x + g * b.x, d.x - a.x + h * d.x, a.x, b.y - a.y + g * b.y, d.y - a.y + h * d.y, a.y, g, h];
  }

  function flatten(src, q, w, h) {
    const s = src.getContext('2d').getImageData(0, 0, src.width, src.height), S = s.data, sw = src.width, sh = src.height;
    const c = document.createElement('canvas'); c.width = w; c.height = h;
    const x2 = c.getContext('2d'), o = x2.createImageData(w, h), O = o.data, m = mapping(q);
    for (let y = 0, i = 0; y < h; y++) {
      const v = (y + 0.5) / h;
      for (let x = 0; x < w; x++, i += 4) {
        const u = (x + 0.5) / w, z = m[6] * u + m[7] * v + 1;
        const fx = Math.min(sw - 1.001, Math.max(0, (m[0] * u + m[1] * v + m[2]) / z)), fy = Math.min(sh - 1.001, Math.max(0, (m[3] * u + m[4] * v + m[5]) / z));
        const ix = fx | 0, iy = fy | 0, ax = fx - ix, ay = fy - iy, p = (iy * sw + ix) * 4, r = p + sw * 4;
        for (let k = 0; k < 3; k++)
          O[i + k] = (S[p + k] * (1 - ax) + S[p + 4 + k] * ax) * (1 - ay) + (S[r + k] * (1 - ax) + S[r + 4 + k] * ax) * ay;
        O[i + 3] = 255;
      }
    }
    x2.putImageData(o, 0, 0);
    return c;
  }

  // Shows the photo full screen; resolves to a JPEG blob, or null if cancelled.
  async function straighten(file, { title, square, size }) {
    let src = await load(file);
    const el = document.createElement('div');
    el.className = 'photo';
    el.innerHTML = `<div class="photo-top"><b>${title}</b><span>Drag the dots onto its corners</span></div>
      <div class="photo-box"><canvas></canvas></div>
      <div class="photo-bar"><button class="btn" data-p="cancel">Cancel</button><button class="btn" data-p="turn">Turn ⟳</button><button class="btn primary" data-p="ok">Use photo</button></div>`;
    document.body.appendChild(el);
    const box = el.querySelector('.photo-box'), cv = el.querySelector('canvas');
    const start = () => [[0.06, 0.06], [0.94, 0.06], [0.94, 0.94], [0.06, 0.94]].map(([x, y]) => ({ x: x * src.width, y: y * src.height }));
    let q = start(), k = 1, drag = -1;
    const PAD = 22; // room around the photo, so corners at its very edge can still be grabbed

    function draw() {
      const w = box.clientWidth, h = box.clientHeight, dpr = devicePixelRatio || 1;
      k = Math.min((w - 2 * PAD) / src.width, (h - 2 * PAD) / src.height);
      const cw = src.width * k + 2 * PAD, ch = src.height * k + 2 * PAD;
      cv.width = cw * dpr; cv.height = ch * dpr; cv.style.width = cw + 'px'; cv.style.height = ch + 'px';
      const x = cv.getContext('2d');
      x.scale(dpr, dpr); x.translate(PAD, PAD);
      x.drawImage(src, 0, 0, src.width * k, src.height * k);
      x.beginPath(); q.forEach((p, i) => x[i ? 'lineTo' : 'moveTo'](p.x * k, p.y * k)); x.closePath();
      x.strokeStyle = '#2bb3c0'; x.lineWidth = 2; x.stroke();
      q.forEach((p, i) => {
        x.beginPath(); x.arc(p.x * k, p.y * k, i === drag ? 20 : 13, 0, 7);
        x.fillStyle = 'rgba(43,179,192,.35)'; x.fill(); x.strokeStyle = '#fff'; x.stroke();
      });
      if (drag >= 0) { // a magnifier, because the finger covers the corner
        const p = q[drag], R = 58, left = p.x * k > cw / 2, cx = left ? R : cw - 2 * PAD - R;
        x.save(); x.beginPath(); x.arc(cx, R, R, 0, 7); x.clip(); x.fillStyle = '#000'; x.fill();
        const z = Math.max(1.2, k * 3);
        x.drawImage(src, cx - p.x * z, R - p.y * z, src.width * z, src.height * z);
        x.restore(); x.beginPath(); x.arc(cx, R, R, 0, 7); x.moveTo(cx - 10, R); x.lineTo(cx + 10, R); x.moveTo(cx, R - 10); x.lineTo(cx, R + 10); x.strokeStyle = '#fff'; x.stroke();
      }
    }
    const at = (e) => { const r = cv.getBoundingClientRect(); return { x: (e.clientX - r.left - PAD) / k, y: (e.clientY - r.top - PAD) / k }; };
    let off = { x: 0, y: 0 };
    cv.addEventListener('pointerdown', (e) => {
      const p = at(e), dist = q.map((c) => Math.hypot(c.x - p.x, c.y - p.y)), i = dist.indexOf(Math.min(...dist));
      if (dist[i] * k > 60) return;
      drag = i; off = { x: q[i].x - p.x, y: q[i].y - p.y };
      cv.setPointerCapture(e.pointerId); e.preventDefault(); draw();
    });
    cv.addEventListener('pointermove', (e) => {
      if (drag < 0) return;
      const p = at(e);
      q[drag] = { x: Math.min(src.width, Math.max(0, p.x + off.x)), y: Math.min(src.height, Math.max(0, p.y + off.y)) };
      draw();
    });
    const end = () => { if (drag >= 0) { drag = -1; draw(); } };
    cv.addEventListener('pointerup', end); cv.addEventListener('pointercancel', end);
    addEventListener('resize', draw);
    draw();

    return new Promise((done) => {
      const close = (v) => { removeEventListener('resize', draw); el.remove(); done(v); };
      el.querySelector('.photo-bar').addEventListener('click', (e) => {
        const a = e.target.closest('[data-p]')?.dataset.p;
        if (a === 'cancel') close(null);
        if (a === 'turn') { src = turn(src); q = start(); draw(); }
        if (a !== 'ok') return;
        const turnOf = (i) => { const [o, m, n] = [q[i], q[(i + 1) % 4], q[(i + 2) % 4]]; return (m.x - o.x) * (n.y - m.y) - (m.y - o.y) * (n.x - m.x); };
        if (![0, 1, 2, 3].every((i) => turnOf(i) > 0)) { toast('Put one dot on each corner, in order', true); return; }
        const side = (i, j) => Math.hypot(q[i].x - q[j].x, q[i].y - q[j].y);
        let w = Math.max(side(0, 1), side(3, 2)), h = Math.max(side(0, 3), side(1, 2));
        if (square) w = h = Math.max(w, h);
        const f = Math.min(1, size / Math.max(w, h));
        flatten(src, q, Math.max(8, Math.round(w * f)), Math.max(8, Math.round(h * f))).toBlob((b) => close(b), 'image/jpeg', 0.92);
      });
    });
  }

  return { straighten };
})();
