// Admin portal: CDs tab. Fix names, choose covers, and see what's been copied.
'use strict';

const CDS = (() => {
  let entries = [], st = {}, timer = null, rev = -1;
  let edit = null; // { id, meta, results, keep }: the album being edited, kept apart from refreshes
  const open = () => $('tab-cds').classList.contains('active');
  const cover = (e) => (e.cover ? `<img class="cover" src="/api/cds/entry/${e.id}/cover?r=${rev}" alt="">` : '<span class="cover"></span>');

  async function act(path, body = {}, done = '') {
    try {
      const r = await post('/api/cds/' + path, body);
      if (!r.ok) { toast(r.error || 'Failed', true); return null; }
      if (done) toast(done);
      await refresh();
      return r;
    } catch (e) { toast(e.message, true); return null; }
  }

  function badText(e) {
    return Object.entries(e.bad || {}).map(([n, why]) => `Track ${n}: ${why}`).join(' · ');
  }

  function driveText(d) {
    if (!st.drive?.connected) return 'No CD drive connected';
    const name = d.album ? `<b>${esc(d.album)}</b> · ${esc(d.artist)}` : '';
    return {
      reading: 'Reading the disc…',
      ripping: `${name || 'Importing'} <span class="muted">· track ${d.track} of ${d.tracks} · ${d.percent || 0}%</span>`,
      finishing: `${name || 'Importing'} <span class="muted">· finishing…</span>`,
      done: `${name} · imported`, review: `${name || 'Imported'} · ${esc(d.message || '')}`,
      known: `${name} · already imported`, ready: `Music CD, ${d.tracks} tracks`,
      cancelled: 'Import cancelled', notaudio: esc(d.message || ''), error: `<span class="warn">${esc(d.message || '')}</span>`,
    }[d.state] || `Ready. Insert a CD. <span class="muted">${esc(st.drive.model || '')}</span>`;
  }

  const size = (mb) => (mb >= 1000 ? `${(mb / 1000).toFixed(2)} GB` : `${Math.round(mb)} MB`);
  const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
  function statText(e) {
    const t = e.stats, c = e.smb.stats, out = [];
    if (t) out.push(`imported in ${clock(t.seconds)} at ${t.speed}×`, size(t.size_mb), t.checked == null ? 'read once' : `${t.checked} of ${t.tracks} tracks matched on a second read`, t.fixes && `${t.fixes} read errors fixed`);
    if (c) out.push(`copied at ${c.mbps} MB/s`);
    return out.filter(Boolean).join(' · ');
  }

  const seriesOf = (m) => (m.series ? `${m.series}${m.number ? ` ${m.number}` : ''}` : '');
  const sel = new Set(); // albums ticked in the Imported list

  function row(e) {
    const s = st.smb || {};
    const v = e.verified, m0 = e.meta;
    const proof = v ? (v.ok ? '<span class="good">✓ checked</span>' : `<span class="warn">check: ${esc(v.error)}</span>`) : e.todo ? 'waiting to be checked' : '';
    const copy = !s.enabled ? '' : !e.local ? 'only on the shared folder' : { done: 'on the shared folder', pending: 'waiting to copy', error: `<span class="warn">not copied: ${esc(e.smb.error)}</span>`,
      conflict: `<span class="warn">${esc(e.smb.error)}</span>` }[e.smb.state] || '';
    const bad = badText(e);
    const parts = [esc(e.meta.artist), m0.series ? `<b>${esc(seriesOf(m0))}</b>` : '', e.meta.year, `${e.count} tracks`, e.status === 'review' ? `<span class="${e.check ? '' : 'warn'}">${esc(e.reason)}</span>` : copy, e.status === 'review' ? '' : proof,
      bad && `<span class="warn">${esc(bad)}</span>`].filter(Boolean).join(' · ');
    return `<div class="cd-row" data-id="${e.id}">${e.status === 'library' ? `<input type="checkbox" class="pick" ${sel.has(e.id) ? 'checked' : ''} aria-label="Select ${esc(e.meta.album)}">` : ''}${cover(e)}<div class="t"><b>${esc(e.meta.album)}</b>${e.meta.discs > 1 ? ` <span class="muted">disc ${e.meta.disc} of ${e.meta.discs}</span>` : ''}<div>${parts}</div>${e.stats ? `<div>${esc(statText(e))}</div>` : ''}</div>
      ${e.smb.state === 'conflict' ? '<button class="btn small" data-a="replace">Replace it</button>' : ''}
      ${e.check ? `<button class="btn small primary" data-a="send">${s.enabled ? 'Send' : 'Save'}</button>` : ''}
      ${e.local ? `<button class="btn small ${e.status === 'review' && !e.check ? 'primary' : ''}" data-a="edit">${e.status === 'review' && !e.check ? 'Fix' : 'Edit'}</button>` : ''}
      <button class="btn small danger" data-a="delete">✕</button></div><div class="slot" data-slot="${e.id}"></div>`;
  }

  function render() {
    const d = st.disc || {};
    $('cd-now').innerHTML = driveText(d);
    const busy = d.state === 'ripping';
    const b = [];
    if (busy) b.push(['cancel', 'Cancel']);
    if (['ready', 'known', 'cancelled', 'error'].includes(d.state)) b.push(['start', d.state === 'known' ? 'Import again' : 'Import']);
    if (st.drive?.connected && !busy && d.state !== 'finishing' && d.state !== 'reading') b.push(['eject', 'Eject']);
    $('cd-btns').innerHTML = b.map(([a, l]) => `<button class="btn small" data-drive="${a}">${l}</button>`).join('');
    $('cd-bar').hidden = !busy;
    $('cd-bar').firstElementChild.style.width = (d.percent || 0) + '%';

    $('cd-speed').textContent = busy && d.speed != null ? `${d.speed}× · ${d.mbps} MB/s · ${size(d.read_mb)} read · ${clock(d.elapsed)} elapsed${d.eta != null ? ` · ${clock(d.eta)} left` : ''} · ${d.fixes} read errors fixed` : '';

    const s = st.smb || {};
    $('smb-msg').innerHTML = !s.enabled ? (s.ready ? '<b style="color:var(--warn)">Copying is turned off.</b>' : '') : s.copying ? `Copying “${esc(s.copying.album)}”, file ${s.copying.file} of ${s.copying.files}${s.copying.mbps != null ? ` · ${s.copying.mbps} MB/s · ${size(s.copying.mb)} of ${size(s.copying.total_mb)}` : ''}`
      : s.failed ? `<b style="color:var(--warn)">${esc(s.error)}</b>` : s.waiting ? `${s.waiting} waiting to copy` : st.albums ? 'Everything is copied ✓' : '';
    drawCheck();
    if (rev === st.rev) return;
    rev = st.rev;
    const find = $('cd-filter').value.trim().toLowerCase();
    const review = entries.filter((e) => e.status === 'review');
    const lib = entries.filter((e) => e.status === 'library' && (!find || `${e.meta.artist} ${seriesOf(e.meta)} ${e.meta.album}`.toLowerCase().includes(find)));
    // Rows are rebuilt around the open editor, so nothing being typed is lost.
    const panel = document.getElementById('cd-editor');
    const focus = panel && panel.contains(document.activeElement) ? document.activeElement : null;
    const pos = focus?.selectionStart;
    if (panel) panel.remove();
    $('cd-review-card').hidden = !review.length;
    $('cd-review').innerHTML = review.map(row).join('');
    $('cd-lib').innerHTML = lib.map(row).join('') || `<p class="muted">${find ? 'No match' : 'Nothing imported yet'}</p>`;
    drawTools();
    $('cd-count').textContent = `${st.albums} discs · ${((st.free_mb || 0) / 1000).toFixed(1)} GB free on the panel`;
    if (edit) {
      const slot = document.querySelector(`[data-slot="${edit.id}"]`);
      if (slot && panel) { slot.appendChild(panel); if (focus) { focus.focus(); try { focus.setSelectionRange(pos, pos); } catch { /* not a text field */ } } }
      else if (!entries.some((e) => e.id === edit.id)) edit = null;
    }
  }

  // ------------------------------------------------------------ editor
  function readForm() {
    const p = document.getElementById('cd-editor'), m = edit.meta;
    const was = m.artist;
    p.querySelectorAll('[data-m]').forEach((i) => (m[i.dataset.m] = i.type === 'checkbox' ? i.checked : i.value));
    p.querySelectorAll('[data-t]').forEach((i) => (m.tracks[+i.dataset.t][i.dataset.f] = i.value));
    // Tracks by the album's artist follow when that name is changed.
    if (m.artist !== was) m.tracks.forEach((t) => { if (t.artist === was) t.artist = m.artist; });
  }

  function drawEditor() {
    const e = entries.find((x) => x.id === edit.id), m = edit.meta;
    let p = document.getElementById('cd-editor');
    if (!p) { p = document.createElement('div'); p.id = 'cd-editor'; p.className = 'cd-edit'; }
    p.classList.toggle('solo', !m.compilation && m.tracks.every((t) => t.artist === m.artist));
    const field = (k, label, extra = '', wide = false) => `<label class="${wide ? 'wide' : ''}">${label} <input data-m="${k}" value="${esc(m[k])}" ${extra}></label>`;
    const u = edit.unsure;
    const list = (id, key) => `<datalist id="${id}">${[...new Set(entries.map((x) => x.meta[key]))].filter((v) => v && !/^Unknown/.test(v)).sort().map((v) => `<option value="${esc(v)}">`).join('')}</datalist>`;
    p.innerHTML = `${list('cd-series', 'series')}${list('cd-artists', 'artist')}${list('cd-albums', 'album')}
      <div class="cd-shots">
        <label class="btn">📷 Photo of the cover <input type="file" id="cd-cover" accept="image/*" capture="environment" hidden></label>
        <label class="btn">📷 Scan the back of the case <input type="file" id="cd-back" accept="image/*" capture="environment" hidden></label>
        <label class="btn">Choose a cover picture… <input type="file" id="cd-pick-cover" accept="image/*" hidden></label></div>
      <div class="cd-prog" id="cd-prog" hidden></div>
      <div class="cd-note" id="cd-note" ${edit.note ? '' : 'hidden'}>${esc(edit.note || '')}</div>
      ${e?.suggest?.length ? `<div class="cd-chips">Is it one of these? ${e.suggest.map((s) => `<button class="btn small" data-a="suggest" data-k="${esc(s.key)}">${esc(s.label)}</button>`).join('')}</div>` : ''}
      ${edit.heads.length ? `<div class="cd-chips">Album name? ${edit.heads.map((h, i) => `<button class="btn small" data-a="head" data-i="${i}">${esc(h)}</button>`).join('')}</div>` : ''}
      <div><div class="row"><input id="cd-q" style="flex:1" placeholder="Search: artist and album, or the barcode number" value="${esc(edit.q || '')}"><button class="btn" data-a="search">Search</button></div>
        <div class="row" style="margin-top:8px">${edit.results.map((c, i) => `<button class="cd-pick ${c.mbid && c.mbid === m.mbid ? 'on' : ''}" data-a="use" data-i="${i}">${esc(c.album)}
          <small>${esc([c.artist, c.year, c.country, c.discs > 1 ? `disc ${c.disc} of ${c.discs}` : ''].filter(Boolean).join(' · '))}</small></button>`).join('')}${edit.msg ? `<span class="muted">${esc(edit.msg)}</span>` : ''}</div></div>
      <div class="grid">${field('artist', 'Album artist', `list="cd-artists" autocomplete="off" ${edit.guessed ? 'class="check"' : ''}`, true)}${field('album', 'Album or story', 'list="cd-albums" autocomplete="off"', true)}${field('series', 'Series', 'list="cd-series" autocomplete="off" placeholder="if it belongs to one"', true)}${field('number', 'Number in series', 'inputmode="decimal" maxlength="5"')}${field('year', 'Year', 'inputmode="numeric" maxlength="4"')}
        ${field('disc', 'Disc', 'type="number" min="1"')}${field('discs', 'Discs in set', 'type="number" min="1"')}</div>
      <label class="check"><input type="checkbox" data-m="compilation" ${m.compilation ? 'checked' : ''}> Compilation (various artists)</label>
      <div>${m.tracks.map((t, i) => `<div class="track"><span class="muted">${i + 1}</span><input data-t="${i}" data-f="title" class="${u[i] ? 'check' : ''}" value="${esc(t.title)}" aria-label="Track ${i + 1} title"><input data-t="${i}" data-f="artist" value="${esc(t.artist)}" aria-label="Track ${i + 1} artist"></div>`).join('')}</div>
      <div class="row"><button class="btn primary" data-a="save">${e?.status === 'review' && st.smb?.enabled ? 'Save and send' : 'Save'}</button>
        <button class="btn" data-a="close">Close</button></div>`;
    document.querySelector(`[data-slot="${edit.id}"]`)?.appendChild(p);
    drawProgress();
  }

  function openEditor(e) {
    document.getElementById('cd-editor')?.remove();
    const guess = /^Unknown/.test(e.meta.album) ? '' : `${e.meta.artist} ${e.meta.album}`;
    edit = { id: e.id, meta: structuredClone(e.meta), results: structuredClone(e.candidates || []), q: guess, msg: '', unsure: [], heads: [], note: '' };
    drawEditor();
  }
  function closeEditor() { document.getElementById('cd-editor')?.remove(); edit = null; }

  // ------------------------------------------------------------ check the shared folder, free the Pi
  const shown = () => { const f = $('cd-filter').value.trim().toLowerCase(); return entries.filter((e) => e.status === 'library' && (!f || `${e.meta.artist} ${seriesOf(e.meta)} ${e.meta.album}`.toLowerCase().includes(f))); };
  const sizeOf = (list) => list.reduce((n, e) => n + (e.stats?.size_mb || 0), 0);

  function drawTools() {
    const all = shown(), ids = new Set(entries.map((e) => e.id));
    [...sel].forEach((id) => { if (!ids.has(id)) sel.delete(id); });
    const picked = entries.filter((e) => sel.has(e.id)), here = picked.filter((e) => e.local);
    $('cd-tools').hidden = !all.length;
    const n = all.filter((e) => sel.has(e.id)).length;
    $('cd-all').checked = !!all.length && n === all.length;
    $('cd-all').indeterminate = n > 0 && n < all.length;
    $('cd-all-text').textContent = picked.length ? `${picked.length} selected` : `Select all ${all.length}`;
    $('cd-check').disabled = !picked.length;
    $('cd-free').disabled = !here.length;
    const away = picked.length - here.length;
    $('cd-fetch').hidden = !away;
    $('cd-fetch').textContent = `Bring ${away} back to the Pi`;
    $('cd-free').textContent = here.length ? `Check, then delete from the Pi (${size(sizeOf(here))})` : 'Check, then delete from the Pi';
  }

  function drawCheck() {
    const c = st.check, el = $('cd-check-prog');
    el.hidden = !c;
    if (!c) return;
    el.querySelector('b').textContent = c.error ? `${c.error}. Trying again in a minute` : c.album ? `${c.fetch ? 'Bringing back' : 'Checking'} “${c.album}”` : 'Waiting for copies to finish';
    const part = (c.done + (c.percent || 0) / 100) / c.total * 100;
    el.querySelector('i').style.width = part + '%';
    el.querySelector('small').textContent = `Album ${Math.min(c.done + 1, c.total)} of ${c.total}${c.file ? ` · song ${c.file} of ${c.files}` : ''}${c.mbps ? ` · ${c.mbps} MB/s` : ''}${c.free ? ' · each one is deleted from the Pi only if every song matches' : ''}`;
  }

  $('cd-lib').addEventListener('change', (ev) => {
    if (!ev.target.classList.contains('pick')) return;
    const id = ev.target.closest('[data-id]').dataset.id;
    if (ev.target.checked) sel.add(id); else sel.delete(id);
    drawTools();
  });
  $('cd-all').addEventListener('change', (ev) => {
    shown().forEach((e) => (ev.target.checked ? sel.add(e.id) : sel.delete(e.id)));
    document.querySelectorAll('#cd-lib .pick').forEach((p) => (p.checked = sel.has(p.closest('[data-id]').dataset.id)));
    drawTools();
  });
  async function startCheck(free) {
    const picked = entries.filter((e) => sel.has(e.id) && (!free || e.local));
    if (free && !confirm(`Check ${picked.length} album${picked.length > 1 ? 's' : ''} against the shared folder, then delete the Pi’s copy?\n\nEvery song is read back and compared first. Anything that doesn’t match stays on the Pi.\n\nAlbums deleted from the Pi can’t be renamed or grouped here until you bring them back.`)) return;
    const r = await act('check', { ids: picked.map((e) => e.id), free }, 'Checking');
    if (r) { sel.clear(); rev = -1; render(); }
  }
  $('cd-fetch').onclick = async () => {
    const r = await act('check', { ids: entries.filter((e) => sel.has(e.id) && !e.local).map((e) => e.id), fetch: true }, 'Bringing back');
    if (r) { sel.clear(); rev = -1; render(); }
  };
  $('cd-check').onclick = () => startCheck(false);
  $('cd-free').onclick = () => startCheck(true);
  $('cd-check-stop').onclick = () => act('check/stop', {}, 'Stopped');

  // ------------------------------------------------------------ several discs, one story
  // Names that say nothing (same rule as in cds.py), so they can be numbered.
  const PLACEHOLDER = /^(?:(?:(?:cd|dis[ck])\s*\d+\W*)?(?:audio\s*)?(?:track|title)\W*\d+|\W*(?:untitled|unknown|no title)(?:\s+track)?\W*\d*|\d{1,3})$/i;
  const ownName = (e, t) => !PLACEHOLDER.test(t.title) && !(e.word && t.title.startsWith(e.word + ' ') && /^\d+$/.test(t.title.slice(e.word.length + 1)));
  let grp = null; // { ids: [in order], artist, album, year, word, typed }

  function drawGroup() {
    const box = $('cd-group');
    $('cd-group-btn').textContent = grp ? 'Cancel' : 'Group discs…';
    box.hidden = !grp;
    if (!grp) { box.innerHTML = ''; return; }
    const usable = entries.filter((e) => e.local);
    grp.ids = grp.ids.filter((id) => usable.some((e) => e.id === id));
    const picked = grp.ids.map((id) => usable.find((e) => e.id === id));
    if (!grp.typed && picked.length) { // start from the best name among them, without its disc number
      const named = picked.find((e) => !/^Unknown/.test(e.meta.album)) || picked[0];
      const bare = named.meta.album.replace(/[\s,:(\[-]*\b(disc|disk|cd|part|volume|vol\.?)\s*(\d+|one|two|three|four|five|six|seven|eight|nine|ten)[)\]]?\s*$/i, '');
      Object.assign(grp, { album: /^Unknown/.test(bare) ? '' : bare || named.meta.album, artist: /^Unknown/.test(named.meta.artist) ? '' : named.meta.artist, year: named.meta.year, series: named.meta.series || '', number: named.meta.number || '' });
      const used = picked.find((e) => e.word);
      if (used && !grp.wordTyped) grp.word = used.word;
    }
    // Chosen discs first, in their order; then the rest, oldest import first.
    const rest = usable.filter((e) => !grp.ids.includes(e.id)).sort((a, b) => a.added - b.added);
    const line = (e, i) => `<div class="cd-row ${i >= 0 ? 'on' : ''}" data-g="${e.id}"><span class="n">${i >= 0 ? i + 1 : ''}</span>${cover(e)}
      <div class="t"><b>${esc(e.meta.album)}</b>${e.meta.discs > 1 ? ` <span class="muted">disc ${e.meta.disc} of ${e.meta.discs}</span>` : ''}<div>${esc(e.meta.artist)} · ${e.count} tracks · ${esc(e.meta.tracks[0].title)}…${e.status === 'review' ? ' · waiting' : ''}</div></div>
      ${i >= 0 ? `<button class="btn small" data-gm="-1" ${i ? '' : 'disabled'} aria-label="Earlier">↑</button><button class="btn small" data-gm="1" ${i < picked.length - 1 ? '' : 'disabled'} aria-label="Later">↓</button>` : ''}</div>`;
    const f = (k, label, extra = '', wide = false) => `<label class="${wide ? 'wide' : ''}">${label} <input data-gf="${k}" value="${esc(grp[k])}" ${extra}></label>`;
    const own = picked.flatMap((e) => e.meta.tracks.filter((t) => ownName(e, t)).map((t) => t.title));
    const total = picked.reduce((n, e) => n + e.meta.tracks.length, 0);
    const scroll = box.querySelector('.cd-group-list')?.scrollTop || 0;
    const known = (id, key) => `<datalist id="${id}">${[...new Set(entries.map((x) => x.meta[key]))].filter((v) => v && !/^Unknown/.test(v)).sort().map((v) => `<option value="${esc(v)}">`).join('')}</datalist>`;
    box.innerHTML = `${known('cg-artists', 'artist')}${known('cg-series', 'series')}<p class="hint">Tap the discs in playing order. The arrows change the order.</p>
      <div class="cd-group-list">${picked.map(line).join('')}${rest.map((e) => line(e, -1)).join('') || (picked.length ? '' : '<p class="muted">Import the discs first.</p>')}</div>
      <div class="cd-edit"><div class="grid">${f('album', 'Name of the story or album', '', true)}${f('artist', 'Author or artist', 'list="cg-artists"', true)}${f('series', 'Series', 'list="cg-series" placeholder="if it belongs to one"', true)}${f('number', 'Number in series', 'inputmode="decimal" maxlength="5"')}${f('year', 'Year', 'inputmode="numeric" maxlength="4"')}
        ${f('word', 'Name unnamed tracks', 'placeholder="leave as they are"')}</div>
      ${own.length ? `<label class="check"><input type="checkbox" id="cd-group-all" ${grp.all ? 'checked' : ''}> Number every track, and drop the ${own.length} name${own.length > 1 ? 's' : ''} some already have</label>` : ''}
      <p class="hint" style="margin:0">${!total ? 'Unnamed tracks are numbered straight through all the discs.'
        : !own.length || grp.all ? `All ${total} tracks become “<span data-w>${esc(grp.word || 'Part')}</span> 1” to “<span data-w>${esc(grp.word || 'Part')}</span> ${total}”, straight through all the discs.`
          : own.length === total ? `All ${total} tracks have a name of their own and keep it, such as “${esc(own[0])}”. Tick the box to number them instead.`
            : `${own.length} of ${total} tracks have a name of their own and keep it, such as “${esc(own[0])}”. The other ${total - own.length} are numbered.`} All discs get the first cover found.</p>
      <div class="row"><button class="btn primary" id="cd-group-save" ${picked.length > 1 ? '' : 'disabled'}>${picked.length > 1 ? `Group ${picked.length} discs` : 'Pick at least two'}${picked.length > 1 && st.smb?.enabled ? ' and send' : ''}</button></div></div>`;
    box.querySelector('.cd-group-list').scrollTop = scroll;
  }

  $('cd-group-btn').onclick = () => { grp = grp ? null : { ids: [], artist: '', album: '', year: '', series: '', number: '', word: 'Part', all: false, typed: false }; drawGroup(); };
  $('cd-group').addEventListener('input', (ev) => { const k = ev.target.dataset.gf; if (k) { grp[k] = ev.target.value; if (k !== 'word') { grp.typed = true; return; } grp.wordTyped = true; $('cd-group').querySelectorAll('[data-w]').forEach((s) => (s.textContent = grp.word || 'Part')); } });
  $('cd-group').addEventListener('change', (ev) => { if (ev.target.id === 'cd-group-all') { grp.all = ev.target.checked; drawGroup(); } });
  $('cd-group').addEventListener('click', async (ev) => {
    if (ev.target.closest('#cd-group-save')) {
      if (edit && grp.ids.includes(edit.id)) closeEditor();
      ev.target.disabled = true;
      const r = await act('group', { ids: grp.ids, artist: grp.artist, album: grp.album, year: grp.year, series: grp.series, number: grp.number, word: grp.all ? grp.word.trim() || 'Part' : grp.word, all: grp.all }, 'Grouped');
      if (r) grp = null;
      drawGroup();
      return;
    }
    const id = ev.target.closest('[data-g]')?.dataset.g, move = ev.target.closest('[data-gm]')?.dataset.gm;
    if (!id) return;
    const i = grp.ids.indexOf(id);
    if (move) { const j = i + +move; if (j >= 0 && j < grp.ids.length) [grp.ids[i], grp.ids[j]] = [grp.ids[j], grp.ids[i]]; }
    else if (i >= 0) grp.ids.splice(i, 1);
    else {
      // Tapping one disc of a finished group brings in the rest of it, in order.
      const e = entries.find((x) => x.id === id);
      const mates = e.meta.discs > 1 && e.folder ? entries.filter((x) => x.local && x.folder === e.folder && !grp.ids.includes(x.id)).sort((a, b) => a.meta.disc - b.meta.disc) : [e];
      grp.ids.push(...mates.map((x) => x.id));
    }
    drawGroup();
  });

  $('tab-cds').addEventListener('click', async (ev) => {
    const dr = ev.target.closest('[data-drive]');
    if (dr) { act('drive/' + dr.dataset.drive); return; }
    const b = ev.target.closest('[data-a]');
    if (!b) return;
    const a = b.dataset.a, id = b.closest('[data-id]')?.dataset.id, e = entries.find((x) => x.id === id);
    if (a === 'send') { b.disabled = true; if (edit?.id === id) closeEditor(); act(`entry/${id}/save`, {}, st.smb?.enabled ? 'Sending' : 'Saved'); return; }
    if (a === 'edit') { if (edit?.id === id) closeEditor(); else openEditor(e); return; }
    if (a === 'delete') {
      const where = st.smb?.enabled && e.smb.state === 'done' ? ' The copy on the shared folder stays.' : ' This is the only copy.';
      if (confirm(`Remove “${e.meta.album}” from the panel?${where}`)) act(`entry/${id}/delete`, {}, 'Removed');
      return;
    }
    if (a === 'replace') { if (confirm('Replace the files that are already in the shared folder?')) act('copy', { replace: id }); return; }
    if (!edit) return;
    if (a === 'close') { closeEditor(); return; }
    readForm();
    if (a === 'suggest') {
      // Album details come from the suggestion; track names already typed or scanned stay.
      const cur = edit, r = await act(`entry/${edit.id}/suggest`, { key: b.dataset.k });
      if (!r || edit !== cur) return;
      readForm();
      const was = edit.meta.artist, tracks = edit.meta.tracks;
      edit.meta = { ...r.result, tracks: tracks.map((t) => ({ ...t, artist: t.artist === was ? r.result.artist : t.artist })) };
      edit.guessed = false; rev = -1; drawEditor(); return;
    }
    if (a === 'head') { edit.meta.album = edit.heads[+b.dataset.i]; drawEditor(); return; }
    if (a === 'use') { edit.meta = { ...structuredClone(edit.results[+b.dataset.i]), series: edit.meta.series || '', number: edit.meta.number || '' }; edit.unsure = []; drawEditor(); return; }
    b.disabled = true;
    if (a === 'search') {
      edit.q = $('cd-q').value;
      const cur = edit, r = await act(`entry/${edit.id}/search`, { text: edit.q });
      if (edit !== cur || !document.getElementById('cd-editor')) return;
      readForm();
      if (r) { edit.results = r.result; edit.msg = r.result.length ? '' : 'Nothing found with this number of tracks'; }
      drawEditor();
    } else if (a === 'save') {
      const cur = edit;
      const r = await act(`entry/${edit.id}/save`, { meta: edit.meta }, 'Saved');
      if (r && edit === cur) closeEditor();
    }
    b.disabled = false;
  });
  $('tab-cds').addEventListener('keydown', (ev) => { if (ev.target.id === 'cd-q' && ev.key === 'Enter') ev.target.nextElementSibling.click(); });
  function note(text) { if (edit) edit.note = text; const n = $('cd-note'); if (n) { n.textContent = text; n.hidden = !text; } }

  async function setCover(id, file) {
    const pic = await PHOTO.straighten(file, { title: 'CD cover', square: true, size: 1200 });
    if (!pic) return;
    note('Saving the cover…');
    const r = await api(`/api/cds/entry/${id}/cover`, { method: 'PUT', body: pic });
    note(r.ok ? 'Cover saved ✓' : r.error);
    rev = -1; // the picture's address stays the same, so draw it again
  }

  // Put what was read into the form. A second photo only fills in what the first left unsure.
  function propose(res) {
    readForm();
    const first = !edit.scanned, m = edit.meta;
    edit.scanned = true;
    res.tracks.forEach((t, i) => {
      if (!t.title) { if (first) edit.unsure[i] = true; return; }
      if (first || (edit.unsure[i] && (t.sure || /^Track \d+$/.test(m.tracks[i].title)))) { m.tracks[i].title = t.title; edit.unsure[i] = !t.sure; }
    });
    if (res.artist && /^Unknown/.test(m.artist)) {
      m.artist = res.artist; edit.guessed = true;
      m.tracks.forEach((t) => { if (!t.artist || /^Unknown/.test(t.artist)) t.artist = res.artist; });
    }
    edit.heads = [...new Set([...edit.heads, ...res.headings])].slice(0, 4);
    const left = edit.unsure.filter(Boolean).length;
    edit.note = !res.found ? 'No numbered track list found. Get closer, keep the case flat, and avoid glare.'
      : `Read ${res.found} of ${res.tracks.length} tracks. ` + (left ? `Check the ones outlined in yellow, or take another photo from a different angle to fill them in.` : 'Check them, then save.');
    drawEditor();
  }

  // What the photo reader is doing, so a long wait never looks like nothing is happening.
  function drawProgress() {
    const el = $('cd-prog'), s = edit?.scan;
    if (!el) return;
    el.hidden = !s;
    if ($('cd-back')) $('cd-back').disabled = !!s;
    if (!s) return;
    const secs = Math.round((Date.now() - s.t0) / 1000);
    if (!el.firstChild) el.innerHTML = '<div class="row"><b></b><span></span></div><div class="cd-bar"><i></i></div><small></small>';
    el.querySelector('b').textContent = s.text + '…';
    el.querySelector('span').textContent = `${s.percent}%`;
    el.querySelector('i').style.width = s.percent + '%';
    el.querySelector('small').textContent = `${s.count ? `Found ${s.found} of ${s.count} tracks so far · ` : ''}${secs} s. You can keep this open; it usually takes under a minute.`;
  }

  // Send the photo with its own upload progress, then follow the reader until it answers.
  function sendScan(id, pic, mine) {
    return new Promise((done, fail) => {
      const x = new XMLHttpRequest();
      let timer = 0;
      const step = (percent, text, more = {}) => { if (edit === mine && mine.scan) { Object.assign(mine.scan, { percent: Math.max(mine.scan.percent, percent), text, ...more }); drawProgress(); } };
      const follow = async () => {
        try { const s = await api(`/api/cds/entry/${id}/scan`); if (s.text) step(10 + Math.round(s.percent * 0.9), s.text, { found: s.found, count: s.count }); else drawProgress(); } catch { drawProgress(); }
        if (x.readyState !== 4) timer = setTimeout(follow, 500);
      };
      x.upload.onprogress = (e) => step(Math.round(10 * e.loaded / e.total), 'Sending the photo');
      x.upload.onload = () => { step(10, 'Photo sent'); follow(); };
      x.onload = () => { clearTimeout(timer); try { const j = JSON.parse(x.responseText); if (x.status === 200) done(j); else fail(new Error(j.detail || `HTTP ${x.status}`)); } catch { fail(new Error(`HTTP ${x.status}`)); } };
      x.onerror = () => { clearTimeout(timer); fail(new Error('Lost the connection to the panel. Try again.')); };
      x.open('POST', `/api/cds/entry/${id}/scan`); x.send(pic);
    });
  }

  async function scanBack(id, file) {
    const pic = await PHOTO.straighten(file, { title: 'Back of the case', square: false, size: 2200 });
    if (!pic) return;
    const mine = edit;
    if (mine?.id !== id) return;
    note('');
    mine.scan = { percent: 0, text: 'Sending the photo', t0: Date.now() };
    drawProgress();
    $('cd-prog')?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    let r;
    try { r = await sendScan(id, pic, mine); } finally { mine.scan = null; if (edit === mine) drawProgress(); }
    if (edit !== mine) return;
    if (r.ok) propose(r.result); else note(r.error);
  }

  $('tab-cds').addEventListener('change', async (ev) => {
    if (edit && ['compilation', 'artist'].includes(ev.target.dataset.m)) {
      // Update in place: redrawing here would swallow a tap on Save that ends the typing.
      readForm();
      const p = document.getElementById('cd-editor'), m = edit.meta;
      p.classList.toggle('solo', !m.compilation && m.tracks.every((t) => t.artist === m.artist));
      p.querySelectorAll('[data-f=artist]').forEach((i) => (i.value = m.tracks[+i.dataset.t].artist));
      return;
    }
    const how = { 'cd-cover': setCover, 'cd-pick-cover': setCover, 'cd-back': scanBack }[ev.target.id];
    const file = ev.target.files?.[0];
    if (!how || !file || !edit) return;
    ev.target.value = '';
    try { await how(edit.id, file); } catch (e) { note(e.message); }
    refresh();
  });
  $('cd-filter').addEventListener('input', () => { rev = -1; render(); });

  // Only ask for a login when the shared folder needs one.
  function showLogin() {
    const on = cfg?.smb.login !== false;
    $('smb-login-yes').hidden = $('smb-login').hidden = !on;
    $('smb-login-no').hidden = $('smb-no-login').hidden = on;
  }
  document.querySelector('[data-k="smb.login"]').addEventListener('input', showLogin);

  // The test result stays right under the button until something here changes.
  function result(text, kind = '') {
    const el = $('smb-result');
    el.hidden = !text; el.className = 'result ' + kind; el.textContent = text;
  }
  document.querySelectorAll('[data-k^="smb."]').forEach((el) => el.addEventListener('input', () => result('')));
  // Typing a folder in means you want it used.
  document.querySelectorAll('[data-k="smb.server"], [data-k="smb.folder"]').forEach((el) => el.addEventListener('input', () => {
    if (cfg.smb.enabled || !cfg.smb.server || !cfg.smb.folder) return;
    cfg.smb.enabled = document.querySelector('[data-k="smb.enabled"]').checked = true;
  }));
  $('smb-test').onclick = async () => {
    if (dirty) { result('Save your changes first, then test.'); return; }
    result('Testing…');
    $('smb-test').disabled = true;
    try {
      const r = await post('/api/test/smb');
      if (!r.ok) result('✕ ' + r.error + (r.denied ? '. On the server, give this user full control of the shared folder and everything already inside it.' : ''), 'bad');
      else result('✓ Connected. Creating, renaming, replacing, reading and deleting files all work.' + (cfg.smb.enabled ? '' : ' Tick “Copy finished albums to a shared folder” to start copying.'), 'ok');
    } catch (e) { result('✕ ' + e.message, 'bad'); }
    $('smb-test').disabled = false;
  };
  $('smb-retry').onclick = () => act('copy', {}, 'Trying again');
  $('smb-all').onclick = () => confirm('Copy every album that is on the panel to the shared folder again?') && act('copy', { everything: true }, 'Copying');

  // Opened from the QR code on the panel: go straight to that disc.
  let wanted = null;
  function openWhenReady(id) { wanted = id; }

  async function refresh() {
    clearTimeout(timer);
    if (!open()) return;
    try { const r = await api('/api/cds'); st = r.state; entries = r.entries; render();
      const e = wanted && entries.find((x) => x.id === wanted);
      wanted = null;
      if (e && e.local) { openEditor(e); document.getElementById('cd-editor')?.scrollIntoView({ block: 'center' }); } } catch { /* restarting */ }
    clearTimeout(timer);
    timer = setTimeout(refresh, 2000);
  }
  $('tabs').addEventListener('click', (e) => { if (e.target.closest('button')?.dataset.tab === 'cds') refresh(); });
  return { refresh, showLogin, openWhenReady };
})();
window.CDS = CDS;
