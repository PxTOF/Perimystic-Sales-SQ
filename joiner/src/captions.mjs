// Turns the raw caption events of captions.js into finished lines, one per speaker and pause.
//
// Meet keeps one ever-growing caption block per speaker turn, rewrites its last few words
// while it listens (case, punctuation, "work" -> "works", "3" -> "3:00", whole tail dropped
// and regrown) and trims the start of long blocks. So nothing here diffs by prefix: every
// new text is aligned word by word (longest common subsequence, with loose word matching)
// against what was already settled and what was already reported.
//
//   const tr = createCaptionTracker({ selfNames: ['You'], settleMs: 700, onUpdate, onSettled, onStale });
//   page events -> tr.push({ type: 'caption', speaker, text, blockKey, t })
//   sound of the call heard -> tr.markAudioActive()
//
// onUpdate({ speaker, text, added, self, blockKey, t })  text = utterance so far, added = new words
// onSettled({ speaker, text, self, blockKey, t })        settleMs after the text stops changing
// onStale({ silentMs, audioAgoMs })                      no captions for staleMs while audio was heard
const MAX_ALIGN = 600;      // words per side kept for alignment (cost is n*m per event)
const MIN_TRIM_WORDS = 6;   // a block shorter than this is never treated as trimmed

export function tokenize(s) { return String(s || '').split(/\s+/).filter(Boolean); }
export function normWord(w) {
  return String(w || '').toLowerCase().replace(/[’`]/g, "'").replace(/[^\p{L}\p{N}']/gu, '').replace(/^'+|'+$/g, '');
}
// Loose equality for caption rewrites: case/punctuation (already normalised away),
// "work"/"works", "calend"/"calendar", "3"/"3:00".
export function sameWord(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  if (/^\d/.test(a) && /^\d/.test(b)) return a.replace(/0+$/, '') === b.replace(/0+$/, '') || a.startsWith(b) || b.startsWith(a);
  const [s, l] = a.length <= b.length ? [a, b] : [b, a];
  return s.length >= 3 && l.startsWith(s) && l.length - s.length <= 3;
}

// Longest common subsequence of two normalised word arrays. Returns m where m[i] = index in b
// matched to a[i], or -1. Ties prefer the earliest match, which keeps old words in place.
export function alignWords(a, b, strict = false) {
  const same = strict ? (x, y) => x === y : sameWord;
  const n = a.length, m = b.length, W = m + 1;
  const dp = new Uint16Array((n + 1) * (m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i * W + j] = same(a[i], b[j]) ? dp[(i + 1) * W + j + 1] + 1 : Math.max(dp[(i + 1) * W + j], dp[i * W + j + 1]);
    }
  }
  const out = new Array(n).fill(-1);
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (same(a[i], b[j]) && dp[i * W + j] === dp[(i + 1) * W + j + 1] + 1) { out[i] = j; i++; j++; }
    else if (dp[(i + 1) * W + j] >= dp[i * W + j + 1]) i++;
    else j++;
  }
  return out;
}
const lastMatch = (m) => { for (let i = m.length - 1; i >= 0; i--) if (m[i] >= 0) return i; return -1; };
const firstMatch = (m) => m.findIndex((j) => j >= 0);
const countMatches = (m) => m.reduce((n, j) => n + (j >= 0 ? 1 : 0), 0);

export function createCaptionTracker({
  selfNames = ['You'], settleMs = 700, staleMs = 60_000,
  onUpdate = () => {}, onSettled = () => {}, onStale = () => {},
  now = () => Date.now(),
} = {}) {
  const selfSet = new Set(selfNames.map((s) => String(s).trim().toLowerCase()));
  const isSelf = (sp) => selfSet.has(String(sp || '').trim().toLowerCase());
  const blocks = new Map(); // key -> state
  let lastCaptionAt = now(), lastAudioAt = 0, staleFired = false, staleTimer = null, closed = false;

  function newState(key, speaker) {
    return { key, speaker, raw: [], norm: [], settledLen: 0, dropped: [], vanished: false, utter: [], utterNorm: [], reported: [], text: '', t: 0, timer: null, updates: 0 };
  }
  // A re-rendered block (new element, same speaker, same text) keeps the old state.
  function stateFor(key, speaker, norm) {
    let st = blocks.get(key);
    if (st) return st;
    let best = null;
    for (const s of blocks.values()) {
      if (s.speaker !== speaker || !s.norm.length) continue;
      const m = countMatches(alignWords(s.norm.slice(-MAX_ALIGN), norm.slice(-MAX_ALIGN)));
      if (m >= Math.max(3, 0.6 * Math.min(s.norm.length, norm.length)) && (!best || m > best.m)) best = { s, m };
    }
    if (best) { blocks.delete(best.s.key); st = best.s; st.key = key; }
    else st = newState(key, speaker);
    blocks.set(key, st);
    return st;
  }

  // Where the not-yet-settled part starts in the new block text. The whole previous text is
  // aligned with the new one (so repeated phrases stay in place), then the settled boundary
  // is carried over to the new text.
  function boundaryOf(st, norm) {
    if (!st.settledLen || !st.norm.length) return { b: 0, anchored: false };
    const m = alignWords(st.norm, norm);
    let i = Math.min(st.settledLen, m.length) - 1;
    while (i >= 0 && m[i] < 0) i--;
    if (i < 0) return { b: 0, anchored: false }; // everything settled was trimmed away
    // Settled words after the last match were rewritten after settling ("three" -> "3"):
    // skip as many new words, but never past the first word of the open utterance.
    const unmatched = st.settledLen - 1 - i;
    let nextJ = norm.length;
    for (let k = st.settledLen; k < m.length; k++) if (m[k] >= 0) { nextJ = m[k]; break; }
    const gap = nextJ - (m[i] + 1);
    const skip = Math.max(0, Math.min(unmatched, gap));
    // Settled words Meet dropped from the end; if they come back they are not new.
    const dropped = unmatched > skip ? st.norm.slice(i + 1 + skip, st.settledLen) : [];
    return { b: m[i] + 1 + skip, anchored: true, dropped };
  }

  // Meet can trim through the middle of a word ("team." -> "am."). Give the first word back
  // its full form from the previous text, so it aligns and is not reported as new.
  function repairCutWord(st, rawW, norm) {
    const p = st.norm, w = norm[0];
    if (!p.length || !w || p.some((x) => sameWord(x, w) && x.length === w.length)) return { rawW, norm };
    for (let k = 0; k < p.length; k++) {
      if (p[k] === w || !p[k].endsWith(w)) continue;
      const nextOk = norm.length < 2 ? k === p.length - 1 : (k + 1 < p.length && sameWord(p[k + 1], norm[1]));
      if (nextOk) return { rawW: [st.raw[k], ...rawW.slice(1)], norm: [p[k], ...norm.slice(1)] };
    }
    return { rawW, norm };
  }

  function push(ev) {
    if (closed || !ev) return;
    lastCaptionAt = now(); staleFired = false; armStale();
    if (ev.type && ev.type !== 'caption') return;
    const speaker = String(ev.speaker || '').trim();
    const raw = tokenize(ev.text);
    if (!raw.length) return;
    const t = ev.t || now();
    let rawW = raw, norm = raw.map(normWord);
    // A block never starts with bare punctuation; that is what a trim in front of a comma leaves.
    while (norm.length > 1 && !norm[0]) { rawW = rawW.slice(1); norm = norm.slice(1); }
    if (norm.length > MAX_ALIGN) { rawW = rawW.slice(-MAX_ALIGN); norm = norm.slice(-MAX_ALIGN); }
    const key = ev.blockKey || 'speaker:' + speaker;
    const st = stateFor(key, speaker, norm);
    st.speaker = speaker || st.speaker;
    ({ rawW, norm } = repairCutWord(st, rawW, norm));

    let { b, anchored, dropped = [] } = boundaryOf(st, norm);
    if (dropped.length) st.dropped = dropped;
    else if (st.dropped.length) {
      let k = 0;
      while (k < st.dropped.length && b + k < norm.length && sameWord(st.dropped[k], norm[b + k])) k++;
      b += k;
      st.dropped = b < norm.length || k === st.dropped.length ? [] : st.dropped.slice(k);
    }
    let blockUtter = rawW.slice(b), blockNorm = norm.slice(b);
    // Meet trimmed the start of the block past the start of this utterance: keep the lost words.
    let carry = [];
    if (!anchored && st.utter.length && st.norm.length >= MIN_TRIM_WORDS && blockNorm.length) {
      const m = alignWords(st.utterNorm, blockNorm);
      const i0 = firstMatch(m);
      if (i0 >= 0) {
        const d = i0 - m[i0];
        const run = i0 + 1 < m.length && m[i0 + 1] === m[i0] + 1; // two words in a row agree
        if (d > 0 && (run || i0 === m.length - 1)) carry = st.utter.slice(0, d);
      }
    }
    st.raw = rawW; st.norm = norm; st.settledLen = b;
    const utter = carry.concat(blockUtter);
    const utterNorm = carry.map(normWord).concat(blockNorm);
    // The open utterance vanished from the block (Meet dropped its tail for a moment): keep it.
    // It usually comes back within half a second and is aligned with what was reported;
    // otherwise it settles as it was after twice the settle time.
    if (!utter.length) {
      if (st.utter.length && !st.vanished) {
        st.vanished = true;
        clearTimeout(st.timer);
        st.timer = setTimeout(() => settle(st), settleMs * 2);
      }
      return;
    }
    st.vanished = false;
    const text = utter.join(' ');
    st.utter = utter; st.utterNorm = utterNorm;
    if (text === st.text) return;
    st.text = text;

    // New words since the last report. A shrinking tail ("…on the left side." -> "…on the")
    // is not forgotten, so the words are not reported twice when they come back.
    let added;
    if (!st.reported.length) added = utter;
    else {
      const m = alignWords(st.reported, utterNorm, true);
      const li = lastMatch(m);
      // Words after the last one already reported. A rewritten word ("lamb" -> "lamp") counts as new.
      added = li < 0 ? utter : utter.slice(m[li] + 1);
    }
    if (added.length || utterNorm.length >= st.reported.length) st.reported = utterNorm.slice();
    st.t = t; st.updates++;
    safe(onUpdate, { speaker: st.speaker, text, added: added.join(' '), self: isSelf(st.speaker), blockKey: st.key, t });

    clearTimeout(st.timer);
    st.timer = setTimeout(() => settle(st), settleMs);
  }

  function settle(st) {
    if (st.timer) { clearTimeout(st.timer); st.timer = null; }
    if (!st.utter.length) return;
    const text = st.utter.join(' ');
    st.settledLen = st.norm.length;
    if (st.vanished) { st.dropped = st.utterNorm.slice(); st.vanished = false; } // if it comes back, it isn't new
    st.utter = []; st.utterNorm = []; st.reported = []; st.text = '';
    safe(onSettled, { speaker: st.speaker, text, self: isSelf(st.speaker), blockKey: st.key, t: st.t });
  }

  function safe(fn, arg) { try { fn(arg); } catch (e) { console.error('captions: a callback failed:', (e && e.name) || 'error'); } } // never the words

  // ---------------------------------------------------------------- stale watchdog
  function armStale() {
    if (staleTimer) clearTimeout(staleTimer);
    staleTimer = null;
    if (closed || staleFired || !lastAudioAt) return;
    const due = Math.max(0, lastCaptionAt + staleMs - now());
    staleTimer = setTimeout(checkStale, due + 5);
    if (staleTimer && staleTimer.unref) staleTimer.unref();
  }
  function checkStale() {
    staleTimer = null;
    if (closed || staleFired) return;
    const n = now(), silentMs = n - lastCaptionAt, audioAgoMs = n - lastAudioAt;
    if (silentMs >= staleMs && lastAudioAt > lastCaptionAt && audioAgoMs <= staleMs) {
      staleFired = true;
      safe(onStale, { silentMs, audioAgoMs });
      return;
    }
    if (silentMs < staleMs) armStale();
  }

  return {
    push,
    // Call whenever someone else is heard on the call audio (VAD), so silence from captions means trouble.
    markAudioActive() {
      if (closed) return;
      lastAudioAt = now();
      if (!staleFired && !staleTimer) armStale();
      if (!staleFired && lastAudioAt - lastCaptionAt >= staleMs) checkStale();
    },
    // Settle everything still pending (e.g. before leaving).
    flush() { for (const st of blocks.values()) settle(st); },
    get stale() { return staleFired; },
    pending() { return [...blocks.values()].filter((s) => s.utter.length).map((s) => ({ speaker: s.speaker, text: s.utter.join(' '), blockKey: s.key })); },
    close() {
      closed = true;
      if (staleTimer) clearTimeout(staleTimer);
      for (const st of blocks.values()) if (st.timer) clearTimeout(st.timer);
    },
  };
}
