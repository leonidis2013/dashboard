// Pop-up on-screen keyboard. Shows itself when a text field anywhere on the panel gets focus
// (reported by the service), picks a number pad or a full keyboard, and sends keys back so
// they are typed into that field. Tapping the keyboard never takes focus away from the field.
'use strict';

const KB = (() => {
  const S = { kind: 'text', layer: 'abc', shift: false, caps: false, low: false, open: false };
  const LAYOUTS = {
    abc: [
      ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'],
      ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l'],
      ['{shift}', 'z', 'x', 'c', 'v', 'b', 'n', 'm', '{bksp}'],
      ['{123}', '{extra1}', '{space}', '{extra2}', '{enter}', '{hide}'],
    ],
    sym: [
      ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'],
      ['-', '/', ':', ';', '(', ')', '$', '&', '@', '"'],
      ['{more}', '.', ',', '?', '!', "'", '_', '#', '{bksp}'],
      ['{abc}', '{left}', '{space}', '{right}', '{enter}', '{hide}'],
    ],
    more: [
      ['[', ']', '{', '}', '#', '%', '^', '*', '+', '='],
      ['_', '\\', '|', '~', '<', '>', '€', '£', '¥', '•'],
      ['{123}', '.', ',', '?', '!', "'", '`', '°', '{bksp}'],
      ['{abc}', '{left}', '{space}', '{right}', '{enter}', '{hide}'],
    ],
    num: [
      ['1', '2', '3', '{bksp}'],
      ['4', '5', '6', '-'],
      ['7', '8', '9', '{enter}'],
      ['{abc}', '0', '.', '{hide}'],
    ],
  };
  const EXTRA = { text: [',', '.'], email: ['@', '.'], url: ['/', '.com'] };
  const LABEL = { '{shift}': '⇧', '{bksp}': '⌫', '{enter}': 'Enter', '{hide}': '⌄', '{space}': ' ',
                  '{123}': '?123', '{abc}': 'ABC', '{more}': '=\\<', '{left}': '←', '{right}': '→' };

  let el;
  function build() {
    el = document.createElement('div');
    el.id = 'kb';
    el.hidden = true;
    document.body.appendChild(el);
    // Keep focus in the field being typed into: never let the keyboard take it.
    el.addEventListener('pointerdown', onPress);
    el.addEventListener('mousedown', (e) => e.preventDefault());
    el.addEventListener('contextmenu', (e) => e.preventDefault());
    ['pointerup', 'pointercancel', 'pointerleave'].forEach((ev) => el.addEventListener(ev, stopRepeat));
  }

  function keyLabel(k) {
    if (k === '{extra1}') return EXTRA[S.kind]?.[0] ?? ',';
    if (k === '{extra2}') return EXTRA[S.kind]?.[1] ?? '.';
    if (LABEL[k] !== undefined) return LABEL[k];
    return (S.shift || S.caps) && S.layer === 'abc' ? k.toUpperCase() : k;
  }

  function render() {
    const rows = LAYOUTS[S.layer];
    el.className = `kb-${S.layer === 'num' ? 'num' : 'full'} ${S.low ? 'top' : ''}`;
    el.innerHTML = `<div class="kb-inner">${rows.map((r) => `<div class="kb-row">${r.map((k) => {
      const cls = k.replace(/[{}]/g, '');
      const on = k === '{shift}' && (S.shift || S.caps) ? ' on' : '';
      const caps = k === '{shift}' && S.caps ? ' caps' : '';
      return `<button tabindex="-1" class="kb-key k-${/^\{/.test(k) ? cls : 'char'}${on}${caps}" data-k="${k.replace(/"/g, '&quot;')}">${esc(keyLabel(k))}</button>`;
    }).join('')}</div>`).join('')}</div>`;
  }

  // ---------------------------------------------------------------- input
  let repeatT = null, repeatI = null, lastShift = 0;
  function stopRepeat() { clearTimeout(repeatT); clearInterval(repeatI); repeatT = repeatI = null; }

  function onPress(e) {
    e.preventDefault();
    const b = e.target.closest('.kb-key');
    if (!b) return;
    b.classList.add('down');
    setTimeout(() => b.classList.remove('down'), 120);
    const k = b.dataset.k;
    press(k);
    if (k === '{bksp}' || k === '{left}' || k === '{right}') {
      repeatT = setTimeout(() => { repeatI = setInterval(() => press(k), 70); }, 450);
    }
  }

  function sendText(t) { sendWs({ type: 'kb_text', text: t }); }
  function sendKey(k) { sendWs({ type: 'kb_key', key: k }); }

  function press(k) {
    switch (k) {
      case '{bksp}': return sendKey('Backspace');
      case '{enter}': return sendKey('Enter');
      case '{left}': return sendKey('ArrowLeft');
      case '{right}': return sendKey('ArrowRight');
      case '{space}': return sendText(' ');
      case '{hide}': return hide(true);
      case '{123}': S.layer = 'sym'; return render();
      case '{more}': S.layer = 'more'; return render();
      case '{abc}': S.layer = S.kind === 'numeric' && S.layer !== 'num' ? 'num' : 'abc'; return render();
      case '{shift}': {
        const now = Date.now();
        if (S.caps) { S.caps = false; S.shift = false; }
        else if (S.shift && now - lastShift < 400) { S.caps = true; }   // double tap = caps lock
        else S.shift = !S.shift;
        lastShift = now;
        return render();
      }
      case '{extra1}': case '{extra2}': return sendText(keyLabel(k));
      default: {
        sendText(keyLabel(k));
        if (S.shift && !S.caps) { S.shift = false; render(); }
      }
    }
  }

  // ---------------------------------------------------------------- show / hide
  function show(info) {
    if (!el) build();
    const kind = info.kind || 'text';
    if (!S.open || kind !== S.kind) {
      S.kind = kind;
      S.layer = kind === 'numeric' ? 'num' : 'abc';
      S.shift = false; S.caps = false;
    }
    S.low = !!info.low;
    S.open = true;
    render();
    el.hidden = false;
    document.body.classList.add('kb-open');
  }

  function hide(userClosed) {
    stopRepeat();
    S.open = false;
    if (el) el.hidden = true;
    document.body.classList.remove('kb-open');
    // Closing by hand also takes focus out of the field, so it doesn't pop right back.
    if (userClosed) sendWs({ type: 'kb_blur' });
  }

  // A field losing focus is often followed at once by another field gaining it:
  // wait a moment before hiding so the keyboard doesn't flicker.
  let hideT = null;
  function onMessage(m) {
    clearTimeout(hideT);
    if (m.show) show(m); else hideT = setTimeout(() => hide(false), 150);
  }

  return { onMessage, hide };
})();
window.KB = KB;
