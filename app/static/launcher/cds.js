// CD import page: what the drive is doing, discs that need a name, and what's been imported.
'use strict';

const CDS = (() => {
  let entries = [], rev = -1, built = false, portal = '';
  const q = (s) => document.querySelector('#view-cds ' + s);
  const active = () => $('view-cds').classList.contains('active');

  async function post(path, body = {}) {
    try {
      const r = await fetch('/api/cds/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const j = await r.json();
      if (!j.ok) showAlert({ title: 'That didn’t work', message: j.error || j.detail || '', level: 'error', timeout: 10 });
      return j;
    } catch (e) { showAlert({ title: 'That didn’t work', message: String(e), level: 'error', timeout: 10 }); return { ok: false }; }
  }

  // Covers sit on top of the disc icon, so a missing picture simply shows the icon.
  const art = (src) => `<div class="cd-art">${icon('disc')}${src ? `<img src="${esc(src)}" alt="" loading="lazy" onerror="this.remove()">` : ''}</div>`;
  const coverOf = (e) => (e.cover ? `/api/cds/entry/${e.id}/cover?r=${e.edit || 0}` : '');
  const caa = (mbid) => (mbid ? `https://coverartarchive.org/release/${mbid}/front-250` : '');
  const mins = (s) => (s == null ? '' : s < 60 ? 'under a minute left' : `about ${Math.round(s / 60)} min left`);
  const clock = (s) => (s == null ? '–' : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`);
  const size = (mb) => (mb == null ? '–' : mb >= 1000 ? `${(mb / 1000).toFixed(2)} GB` : `${Math.round(mb)} MB`);
  const tiles = (list) => `<div class="cd-stats">${list.map(([k, v]) => `<div><small>${k}</small><b>${esc(v)}</b></div>`).join('')}</div>`;
  const GO = { 1: 'reading', 2: 'checking', 3: 'reading once more' };
  const importTiles = (t) => [['Time', clock(t.seconds)], ['Average speed', `${t.speed}×`], ['Size', size(t.size_mb)],
    ['Errors fixed', t.fixes], ['Read twice, same', t.checked == null ? 'off' : `${t.checked} of ${t.tracks}`]];
  const btn = (act, label, cls = '') => `<button class="pp-btn small ${cls}" data-act="${act}">${label}</button>`;

  // Parts are written separately: progress changes every second, and rewriting the buttons or
  // the picture along with it would swallow taps and make the cover flicker.
  function now() {
    const s = state.cds || {}, d = s.disc || {};
    const length = d.tracks ? `${d.tracks} tracks · ${d.minutes} min` : '';
    const name = d.album ? [d.album, d.artist] : null;
    if (!s.drive?.connected) return { art: art(''), text: '<div class="cd-title">No CD drive</div><div class="cd-sub">Plug a USB CD drive into the panel.</div>', bar: '', btns: '' };
    const out = (title, sub, btns = '', bar = '', pic = '') => ({ art: art(pic), bar, btns,
      text: `<div class="cd-title">${esc(title)}</div><div class="cd-sub">${esc(sub)}</div>` });
    switch (d.state) {
      case 'reading': return out('Reading the disc…', '');
      case 'ripping': case 'finishing': {
        const bar = `<div class="bar"><div class="bar-fill" style="width:${d.percent || 0}%"></div></div>
          <div class="cd-meta"><span>${d.state === 'finishing' ? 'Finishing…' : `Track ${d.track} of ${d.tracks}${d.go ? ` · ${GO[d.go]}` : ''}`}${d.skips ? ` · <span class="warn">${d.skips} with read errors</span>` : ''}</span><span>${esc(mins(d.eta))}</span></div>` + (d.speed == null ? '' :
          tiles([['Speed', `${d.speed}×`], ['Data rate', `${d.mbps} MB/s`], ['Read', size(d.read_mb)], ['Elapsed', clock(d.elapsed)], ['Errors fixed', d.fixes]]));
        return out(name ? name[0] : 'Importing CD', name ? name[1] : 'Looking up the name…', d.state === 'ripping' ? btn('cancel', 'Cancel', 'danger') : '', bar, caa(d.mbid));
      }
      case 'done': return out(d.album, `${d.artist} · imported`, btn('eject', 'Eject'), d.stats ? tiles(importTiles(d.stats)) : '', d.cover && `/api/cds/entry/${d.cover}/cover`);
      case 'review': return out(d.album, `${d.message}. See below.`, btn('eject', 'Eject'), '', d.cover && `/api/cds/entry/${d.cover}/cover`);
      case 'known': return out(d.album, d.review ? 'Already imported, waiting for a name below' : `${d.artist} · already in your library`,
        btn('eject', 'Eject', 'primary') + btn('start', 'Import again'), '', d.cover && `/api/cds/entry/${d.cover}/cover`);
      case 'ready': return out('Music CD', length, btn('start', 'Import', 'primary') + btn('eject', 'Eject'));
      case 'cancelled': return out('Import cancelled', length, btn('start', 'Start again', 'primary') + btn('eject', 'Eject'));
      case 'notaudio': return out(d.message, 'Only music CDs can be imported.', btn('eject', 'Eject', 'primary'));
      case 'error': return out('Couldn’t import this CD', d.message || '', btn('start', 'Try again', 'primary') + btn('eject', 'Eject'));
      default: return out('Insert a CD', 'It imports by itself.', btn('eject', 'Open tray'));
    }
  }

  function badText(e) {
    const why = Object.values(e.bad || {});
    const missing = why.filter((w) => w.startsWith('missing')).length;
    const click = why.length - missing;
    return [missing && `${missing} track${missing > 1 ? 's' : ''} missing`, click && `${click} may have a click`].filter(Boolean).join(' · ');
  }

  function reviewHtml(e) {
    const picks = (e.check ? [] : e.candidates || []).map((c, i) => `<button class="cd-pick" data-act="pick" data-i="${i}">${art(caa(c.mbid))}
      <div><b>${esc(c.album)}</b><span>${esc(c.artist)}</span><br><span>${esc([c.year, c.country, c.discs > 1 ? `disc ${c.disc} of ${c.discs}` : '', c.disambiguation].filter(Boolean).join(' · '))}</span></div></button>`).join('');
    return `<div class="card cd-rev ${e.check ? 'check' : ''}" data-id="${e.id}">${art(coverOf(e))}<div class="cd-info">
      <div><b style="font-size:20px">${esc(e.meta.album)}</b> <span class="muted">${esc([e.meta.artist, e.meta.series && `${e.meta.series} ${e.meta.number || ''}`.trim(), e.meta.year, `${e.count} tracks`].filter(Boolean).join(' · '))}</span></div>
      <div class="why">${esc([e.reason, badText(e)].filter(Boolean).join(' · '))}</div>
      ${picks ? `<div class="cd-picks">${picks}</div>` : ''}
      ${e.suggest?.length ? `<div class="cd-guess"><span class="muted">Is it one of these?</span>${e.suggest.map((s) => `<button class="pp-btn small" data-act="suggest" data-k="${esc(s.key)}">${esc(s.label)}</button>`).join('')}</div>` : ''}
      <div class="muted">Scan the code with your phone to edit the names, or to photograph the cover and the back of the case.</div>
      <div class="pp-row wrap">${e.check ? btn('keep', state.cds.smb?.enabled ? 'Looks good, send it' : 'Looks good', 'primary') : btn('lookup', 'Look up again') + btn('keep', 'Keep as shown')}
        <button class="pp-btn small danger hold" data-hold="delete">Delete<small>hold</small></button></div></div>
      ${portal ? `<div class="cd-qr">${QR.svg(`${portal}#cds=${e.id}`)}</div>` : ''}</div>`;
  }

  // Discs of the same set share a folder, so they show as one album.
  function albums(lib) {
    const by = new Map();
    for (const e of lib) { if (!by.has(e.folder)) by.set(e.folder, []); by.get(e.folder).push(e); }
    return [...by.values()];
  }
  function discText(list) {
    const total = Math.max(...list.map((e) => e.meta.discs));
    if (total < 2) return '';
    const have = new Set(list.map((e) => e.meta.disc));
    const left = Array.from({ length: total }, (_, i) => i + 1).filter((n) => !have.has(n));
    return left.length ? `<span class="warn">still needs disc ${left.join(', ')}</span>` : `<span>${total} discs</span>`;
  }

  function copyHtml() {
    const m = (state.cds || {}).smb || {}, last = (state.cds || {}).last || {};
    const c = m.copying;
    if (c) return `<h4>Copying to the shared folder</h4><div class="cd-line"><b>${esc(c.album)}</b><span class="muted">file ${c.file} of ${c.files}${c.eta != null ? ` · ${clock(c.eta)} left` : ''}</span></div>
      <div class="bar"><div class="bar-fill" style="width:${c.percent || 0}%"></div></div>${c.mbps == null ? '' : tiles([['Speed', `${c.mbps} MB/s`], ['Copied', `${size(c.mb)} of ${size(c.total_mb)}`], ['Elapsed', clock(c.elapsed)], ['Albums waiting', m.waiting]])}`;
    const k = (state.cds || {}).check;
    if (k) return `<h4>${k.fetch ? 'Bringing albums back' : 'Checking the shared folder'}</h4><div class="cd-line"><b>${esc(k.error || k.album || 'Waiting for copies to finish')}</b><span class="muted">album ${Math.min(k.done + 1, k.total)} of ${k.total}</span></div>
      <div class="bar"><div class="bar-fill" style="width:${(k.done + (k.percent || 0) / 100) / k.total * 100}%"></div></div>`;
    if (!m.enabled) return `<div class="cd-line"><span>${m.ready ? 'Copying to the shared folder is turned off.' : 'No shared folder yet. Enter it in the admin portal’s CDs tab.'}</span>${m.ready ? btn('copyon', 'Turn on', 'primary') : ''}</div>`;
    if (last.copy) return `<h4>Last copy</h4><div class="cd-line"><b>${esc(last.copy.album)}</b></div>` + tiles([['Speed', `${last.copy.mbps} MB/s`], ['Size', size(last.copy.mb)], ['Time', clock(last.copy.seconds)], ['Albums waiting', m.waiting]]);
    return '';
  }

  function itemHtml(list) {
    const e = list[0];
    const s = state.cds.smb || {};
    const st = list.map((x) => x.smb.state);
    const copy = !s.enabled || st.every((x) => x === 'done') ? '' : st.some((x) => x === 'error' || x === 'conflict') ? 'not copied' : 'waiting to copy';
    const note = list.map(badText).filter(Boolean).join(' · ') || copy;
    return `<div class="cd-item">${art(coverOf(e))}<b>${esc(e.meta.album)}</b><span>${esc(e.meta.series ? `${e.meta.series} ${e.meta.number || ''}` : e.meta.artist)}</span>${discText(list)}${note ? `<span class="warn">${esc(note)}</span>` : ''}</div>`;
  }

  function footHtml() {
    const s = state.cds || {}, m = s.smb || {};
    const copy = !m.enabled ? 'not copying' : m.copying ? 'copying'
        : m.failed ? `<span class="warn">Shared folder: ${esc(m.error)}</span>` : m.waiting ? `${m.waiting} waiting to copy` : 'Everything is on the shared folder';
    return `${s.albums || 0} discs · ${s.free_mb != null ? `${(s.free_mb / 1000).toFixed(1)} GB free on the panel` : ''} · ${copy}`;
  }

  function wire() {
    $('view-cds').addEventListener('click', async (ev) => {
      const b = ev.target.closest('[data-act]');
      if (!b || b.disabled) return;
      const act = b.dataset.act, id = b.closest('[data-id]')?.dataset.id;
      b.disabled = true;
      if (act === 'copyon') await post('copy/on');
      else if (!id) await post('drive/' + act);
      else if (act === 'pick') await post(`entry/${id}/save`, { candidate: +b.dataset.i });
      else if (act === 'keep') await post(`entry/${id}/save`);
      else if (act === 'suggest') await post(`entry/${id}/suggest`, { key: b.dataset.k });
      else if (act === 'lookup') await post(`entry/${id}/lookup`);
      b.disabled = false;
    });
    // Press-and-hold to delete.
    let timer = 0, raf = 0, held = null;
    const end = () => { clearTimeout(timer); cancelAnimationFrame(raf); if (held) held.style.setProperty('--p', 0); held = null; };
    $('view-cds').addEventListener('pointerdown', (ev) => {
      const b = ev.target.closest('[data-hold]');
      if (!b) return;
      held = b;
      const need = cfg?.moonraker.hold_to_confirm_ms ?? 1000, t0 = performance.now(), id = b.closest('[data-id]').dataset.id;
      const tick = (t) => { b.style.setProperty('--p', Math.min(1, (t - t0) / need)); raf = requestAnimationFrame(tick); };
      raf = requestAnimationFrame(tick);
      timer = setTimeout(() => { end(); post(`entry/${id}/delete`); }, need);
    });
    ['pointerup', 'pointercancel', 'pointerleave'].forEach((e) => $('view-cds').addEventListener(e, end));
  }

  function render() {
    if (!built || !active()) return;
    for (const [part, html] of Object.entries(now())) setHTML(q('#cd-now-' + part), html);
    const rev = entries.filter((e) => e.status === 'review'), lib = entries.filter((e) => e.status === 'library');
    setHTML(q('#cd-review'), rev.length ? `<h4>Waiting for you</h4>` + rev.map(reviewHtml).join('') : '');
    setHTML(q('#cd-lib'), lib.length ? albums(lib).slice(0, 60).map(itemHtml).join('') : '');
    q('#cd-lib-h').hidden = !lib.length;
    setHTML(q('#cd-foot'), footHtml());
    const copy = copyHtml();
    q('#cd-copy').hidden = !copy;
    setHTML(q('#cd-copy'), copy);
  }

  async function update() {
    if (!active()) return;
    if ((state.cds.rev ?? 0) !== rev) {
      const want = state.cds.rev ?? 0;
      try { const j = await (await fetch('/api/cds')).json(); entries = j.entries; rev = want; } catch { /* next update tries again */ }
    }
    render();
  }

  function onShow() {
    if (!built) {
      $('view-cds').innerHTML = `<div class="pp-top"><h2>CD import</h2></div><div class="pp-body">
        <div class="card cd-now" id="cd-now"><div id="cd-now-art"></div><div class="cd-info"><div id="cd-now-text"></div>
          <div id="cd-now-bar"></div><div id="cd-now-btns" class="pp-row"></div></div></div><div class="card cd-copy" id="cd-copy" hidden></div><div id="cd-review" class="pp-col"></div>
        <h4 id="cd-lib-h" hidden>Imported</h4><div class="cd-grid" id="cd-lib"></div><div class="cd-foot" id="cd-foot"></div></div>`;
      wire();
      fetch('/api/panel/info').then((r) => r.json()).then((i) => { portal = i.portal || ''; render(); }).catch(() => {});
      built = true;
    }
    render();
    update();
  }

  // A mistake on this page must never take the rest of the panel down with it.
  const guard = (fn) => () => { try { const r = fn(); if (r?.catch) r.catch((e) => console.error('CDs page:', e)); } catch (e) { console.error('CDs page:', e); } };
  return { onShow: guard(onShow), update: guard(update) };
})();
window.CDS = CDS;
