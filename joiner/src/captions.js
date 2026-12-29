// Runs inside the meeting page (second Playwright init script, next to bridge.js).
// Reads the live captions of Meet and sends every change to Node:
//   window.__meetbotEvent({ type: 'caption', speaker, text, blockKey, t })
// Nothing happens until Node calls window.__meetbotCaptions.start().
//
// Shape of the page:
//   div[role=region][aria-label=Captions]
//     div.nMcdL                      one block per speaker turn; the text grows, the start is trimmed
//       div  > img (avatar) + div.KcIKyf > span.NWpY1d  "Speaker name"
//       div.ygicle                    "caption text"
//     div > div.GvZY2                 (empty)
//     div.IMKgW > button "Jump to most recent captions"
// Role, aria and structure come first; the obfuscated class names are only a fallback.
// The meeting's caption language is never touched (default English works best).
(() => {
  if (window.__meetbotCaptions) return;
  try { if (window.top !== window) return; } catch (_) { return; }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const emit = (ev) => { try { window.__meetbotEvent && window.__meetbotEvent(ev); } catch (_) {} };
  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();

  const REGION_SEL = [
    'div[role="region"][aria-label="Captions"]',
    '[role="region"][aria-label*="caption" i]',
    '.vNKgIf[role="region"]', 'div[jsname="dsyhDe"]', '.a4cQT', '.iOzk7',
  ];
  const CLASS_BLOCK = '.nMcdL, .TBMuR';
  const CLASS_SPEAKER = '.NWpY1d, .KcIKyf, .zs7s8d';
  const CLASS_TEXT = '.ygicle, .bh44bd, .iTTPOb';

  // ---------------------------------------------------------------- the captions toggle
  function toggleButton() {
    const btns = [...document.querySelectorAll('button[aria-label], [role="button"][aria-label]')];
    const label = (b) => b.getAttribute('aria-label') || '';
    return (
      btns.find((b) => /^captions and translation$/i.test(label(b)) && b.hasAttribute('aria-pressed')) ||
      btns.find((b) => /^(turn (on|off) captions|captions)\b/i.test(label(b)) && !/setting/i.test(label(b))) ||
      btns.find((b) => /caption/i.test(label(b)) && b.hasAttribute('aria-pressed') && !/setting|jump/i.test(label(b))) ||
      null
    );
  }
  function captionsOn() {
    const b = toggleButton();
    if (b) {
      const p = b.getAttribute('aria-pressed');
      if (p === 'true') return true;
      if (p === 'false') return false;
      if (/turn off captions/i.test(b.getAttribute('aria-label') || '')) return true;
      if (/turn on captions/i.test(b.getAttribute('aria-label') || '')) return false;
    }
    return !!findRegion(); // no readable toggle: trust the captions region itself
  }
  function pressC() {
    // Meet's shortcut. Synthetic events are not trusted, so Meet may ignore them; Node then
    // retries with a real key press (meet.mjs enableCaptions).
    const target = document.activeElement && document.activeElement !== document.body ? document.activeElement : document;
    for (const type of ['keydown', 'keypress', 'keyup']) {
      try { target.dispatchEvent(new KeyboardEvent(type, { key: 'c', code: 'KeyC', keyCode: 67, which: 67, bubbles: true, cancelable: true })); } catch (_) {}
    }
  }
  function blurTextInput() {
    // The 'c' shortcut does nothing while a text box (chat, name) has focus.
    const a = document.activeElement;
    if (a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA' || a.isContentEditable)) { try { a.blur(); } catch (_) {} }
  }

  // ---------------------------------------------------------------- reading the region
  function findRegion() {
    for (const s of REGION_SEL) {
      let r = null;
      try { r = document.querySelector(s); } catch (_) {}
      if (r) return r;
    }
    return null;
  }
  // Structure: a block is a child of the region (below single-child wrappers) that holds the
  // speaker's avatar image and no buttons. Speaker = text of the image's parent row,
  // caption = text of the block's other children.
  function structuralBlocks(region) {
    let c = region;
    while (c.children.length === 1 && !c.querySelector(':scope > img')) c = c.children[0];
    const out = [];
    for (const el of c.children) {
      const img = el.querySelector('img');
      if (!img || el.querySelector('button')) continue;
      let head = img.parentElement;
      while (head && head.parentElement !== el && head !== el) head = head.parentElement;
      if (!head || head === el) continue;
      const speaker = clean(head.textContent);
      const text = clean([...el.children].filter((k) => k !== head).map((k) => k.textContent).join(' '));
      if (speaker || text) out.push({ el, speaker, text });
    }
    return out;
  }
  function classBlocks(region) {
    const out = [];
    for (const el of region.querySelectorAll(CLASS_BLOCK)) {
      if (el.parentElement && el.parentElement.closest(CLASS_BLOCK)) continue;
      const s = el.querySelector(CLASS_SPEAKER), t = el.querySelector(CLASS_TEXT);
      if (!s && !t) continue;
      out.push({ el, speaker: clean(s && s.textContent), text: clean(t && t.textContent) });
    }
    return out;
  }
  function readBlocks(region) {
    let list = [];
    try { list = structuralBlocks(region); } catch (_) {}
    // Structure must give a text for every block it found, otherwise use the class names.
    if (!list.length || list.some((b) => !b.text && !b.speaker)) {
      try { const cl = classBlocks(region); if (cl.length) list = cl; } catch (_) {}
    }
    return list;
  }

  // ---------------------------------------------------------------- observer
  const keys = new WeakMap();
  let nextKey = 1;
  const keyOf = (el) => { let k = keys.get(el); if (!k) { k = 'b' + nextKey++; keys.set(el, k); } return k; };
  let lastSent = new Map(); // blockKey -> "speaker\ntext"
  let observer = null, pending = 0, regionSeen = null, running = false;

  function scan() {
    pending = 0;
    if (!running) return;
    let region = null;
    try { region = findRegion(); } catch (_) {}
    if (!!region !== regionSeen) { regionSeen = !!region; emit({ type: 'captions_region', present: regionSeen, t: Date.now() }); }
    if (!region) return;
    let blocks = [];
    try { blocks = readBlocks(region); } catch (_) { return; }
    const seen = new Map();
    for (const b of blocks) {
      const blockKey = keyOf(b.el);
      const sig = b.speaker + '\n' + b.text;
      seen.set(blockKey, sig);
      if (lastSent.get(blockKey) === sig || !b.text) continue;
      emit({ type: 'caption', speaker: b.speaker, text: b.text, blockKey, t: Date.now() });
    }
    lastSent = seen;
  }
  function schedule() { if (!pending && running) pending = setTimeout(scan, 40); }

  function observe() {
    if (observer) return;
    running = true;
    observer = new MutationObserver(schedule);
    observer.observe(document.documentElement || document.body, { childList: true, subtree: true, characterData: true });
    scan();
  }

  window.__meetbotCaptions = {
    // Turns captions on (verified by aria-pressed) and starts reporting. Resolves true when on.
    async start({ tries = 10 } = {}) {
      observe();
      for (let i = 0; i < tries; i++) {
        if (captionsOn()) { emit({ type: 'captions_on', t: Date.now(), tries: i }); return true; }
        blurTextInput();
        const b = toggleButton();
        if (b && i % 2 === 0) { try { b.click(); } catch (_) {} } else pressC();
        await sleep(800 + i * 150);
      }
      const on = captionsOn();
      emit({ type: on ? 'captions_on' : 'captions_failed', t: Date.now(), tries });
      return on;
    },
    stop() {
      running = false;
      if (observer) { try { observer.disconnect(); } catch (_) {} observer = null; }
      if (pending) { clearTimeout(pending); pending = 0; }
      lastSent = new Map(); regionSeen = null;
    },
    isOn: () => captionsOn(),
    // For debugging and for meet.mjs: the toggle's state without changing anything.
    status: () => {
      const b = toggleButton();
      return { button: b ? b.getAttribute('aria-label') : null, pressed: b ? b.getAttribute('aria-pressed') : null, region: !!findRegion(), observing: running };
    },
    _scan: () => { const r = findRegion(); return r ? readBlocks(r).map((b) => ({ speaker: b.speaker, text: b.text, blockKey: keyOf(b.el) })) : null; },
  };
})();
