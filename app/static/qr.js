// Small QR code maker (byte mode, error level M, up to 106 characters). No outside service.
'use strict';

const QR = (() => {
  // [data codewords, error-correction codewords per block, blocks] for versions 1-6, level M
  const SPEC = [null, [16, 10, 1], [28, 16, 1], [44, 26, 1], [64, 18, 2], [86, 24, 2], [108, 16, 4]];
  const EXP = [], LOG = [];
  for (let i = 0, x = 1; i < 255; i++) { EXP[i] = x; LOG[x] = i; x <<= 1; if (x & 256) x ^= 0x11d; }
  const mul = (a, b) => (a && b ? EXP[(LOG[a] + LOG[b]) % 255] : 0);

  function ecc(data, n) {
    let gen = [1];
    for (let i = 0; i < n; i++) {
      const next = new Array(gen.length + 1).fill(0);
      gen.forEach((g, j) => { next[j] ^= g; next[j + 1] ^= mul(g, EXP[i]); });
      gen = next;
    }
    const rem = [...data, ...new Array(n).fill(0)];
    for (let i = 0; i < data.length; i++) {
      const f = rem[i];
      if (f) gen.forEach((g, j) => { rem[i + j] ^= mul(g, f); });
    }
    return rem.slice(data.length);
  }

  function codewords(bytes, v) {
    const [cap, ecn, blocks] = SPEC[v];
    const bits = [];
    const put = (val, n) => { for (let i = n - 1; i >= 0; i--) bits.push((val >> i) & 1); };
    put(4, 4); put(bytes.length, 8); bytes.forEach((b) => put(b, 8));
    put(0, Math.min(4, cap * 8 - bits.length));
    while (bits.length % 8) bits.push(0);
    const data = [];
    for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(''), 2));
    for (let pad = 0xec; data.length < cap; pad ^= 0xec ^ 0x11) data.push(pad);
    const size = cap / blocks, parts = [];
    for (let b = 0; b < blocks; b++) { const d = data.slice(b * size, (b + 1) * size); parts.push([d, ecc(d, ecn)]); }
    const out = [];
    for (let i = 0; i < size; i++) parts.forEach(([d]) => out.push(d[i]));
    for (let i = 0; i < ecn; i++) parts.forEach(([, e]) => out.push(e[i]));
    return out;
  }

  const MASKS = [(r, c) => (r + c) % 2 === 0, (r) => r % 2 === 0, (r, c) => c % 3 === 0, (r, c) => (r + c) % 3 === 0,
    (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0, (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
    (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0, (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0];

  function build(cw, v, mask) {
    const n = 17 + 4 * v, m = Array.from({ length: n }, () => new Array(n).fill(null));
    const finder = (r, c) => {
      for (let i = -1; i < 8; i++) for (let j = -1; j < 8; j++) {
        if (r + i < 0 || c + j < 0 || r + i >= n || c + j >= n) continue;
        const ring = Math.max(Math.abs(i - 3), Math.abs(j - 3));
        m[r + i][c + j] = ring !== 2 && ring !== 4;
      }
    };
    finder(0, 0); finder(0, n - 7); finder(n - 7, 0);
    if (v > 1) for (let i = -2; i < 3; i++) for (let j = -2; j < 3; j++) m[n - 7 + i][n - 7 + j] = Math.max(Math.abs(i), Math.abs(j)) !== 1;
    for (let i = 8; i < n - 8; i++) m[6][i] = m[i][6] = i % 2 === 0;
    // Format: level M (00) + mask, with its own error correction.
    let f = mask << 10;
    for (let i = 14; i >= 10; i--) if ((f >> i) & 1) f ^= 0x537 << (i - 10);
    f = ((mask << 10) | f) ^ 0x5412;
    for (let i = 0; i < 15; i++) {
      const b = !!((f >> i) & 1);
      m[i < 6 ? i : i < 8 ? i + 1 : n - 15 + i][8] = b;
      m[8][i < 8 ? n - 1 - i : i === 8 ? 7 : 14 - i] = b;
    }
    m[n - 8][8] = true;
    let k = 0, up = true;
    for (let c = n - 1; c > 0; c -= 2) {
      if (c === 6) c--;
      for (let i = 0; i < n; i++) {
        const r = up ? n - 1 - i : i;
        for (const x of [c, c - 1]) {
          if (m[r][x] !== null) continue;
          const bit = k < cw.length * 8 && (cw[k >> 3] >> (7 - (k & 7))) & 1;
          k++;
          m[r][x] = !!bit !== MASKS[mask](r, x);
        }
      }
      up = !up;
    }
    return m;
  }

  function penalty(m) {
    const n = m.length; let p = 0, dark = 0;
    for (const at of [(a, b) => m[a][b], (a, b) => m[b][a]]) for (let a = 0; a < n; a++) {
      let run = 1;
      for (let b = 1; b <= n; b++) { if (b < n && at(a, b) === at(a, b - 1)) run++; else { if (run > 4) p += run - 2; run = 1; } }
      const line = Array.from({ length: n }, (_, b) => (at(a, b) ? 1 : 0)).join('');
      p += 40 * (line.split('10111010000').length + line.split('00001011101').length - 2);
    }
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) {
      dark += m[r][c];
      if (r && c && m[r][c] === m[r - 1][c] && m[r][c] === m[r][c - 1] && m[r][c] === m[r - 1][c - 1]) p += 3;
    }
    return p + 10 * Math.floor(Math.abs(dark / (n * n) - 0.5) * 20);
  }

  function svg(text) {
    const bytes = [...new TextEncoder().encode(text)];
    const v = SPEC.findIndex((s) => s && s[0] * 8 >= bytes.length * 8 + 12);
    if (v < 0) return '';
    const cw = codewords(bytes, v);
    const m = MASKS.map((_, i) => build(cw, v, i)).sort((a, b) => penalty(a) - penalty(b))[0];
    const n = m.length;
    let d = '';
    m.forEach((row, r) => row.forEach((on, c) => { if (on) d += `M${c + 4} ${r + 4}h1v1h-1z`; }));
    return `<svg viewBox="0 0 ${n + 8} ${n + 8}" class="qr" shape-rendering="crispEdges" role="img"><path fill="#fff" d="M0 0h${n + 8}v${n + 8}H0z"/><path fill="#000" d="${d}"/></svg>`;
  }

  return { svg };
})();
