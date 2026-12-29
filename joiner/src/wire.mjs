// The line to Python: one JSON object per line. Python -> stdin, stdout -> Python. The log goes to stderr.
//
//   const wire = createWire({ input: process.stdin, output: process.stdout, onMessage, onClose });
//   onMessage(msg)   a checked and frozen message. The first one is always "go", and there is only one "go"
//   onClose()        Python is gone (stdin ended, or nobody reads stdout any more). Called once
//   wire.send({ t: 'state', ... })   -> false when the message is not one of the contract
//
// Bad, unknown and too long lines are dropped without a word, because the log may hold no words of a call.
//
// The words that can be spoken come only through here. parse() marks every message it makes, and the voice
// (call.mjs) speaks only a field of a marked message. So no other part can make it say something.

export const MAX_LINE = 8000;   // letters of one line, without its end
const MAX_WAITING = 5000;       // messages kept when Python does not read

export const TALKS = ['asked', 'wake', 'never'];
export const HEARS = ['en-US', 'en-IN', 'hi-IN']; // the language that the others speak
export const WHY = ['signin', 'guest', 'denied', 'timeout', 'ended', 'alone', 'too_long', 'asked', 'closed', 'chrome', 'voice', 'link', 'error'];

const fromPython = new WeakSet();
/** True only for a message that parse() made out of a line. */
export const isFromWire = (m) => !!m && typeof m === 'object' && fromPython.has(m);

// ---------- what a value may look like. undefined = not allowed ----------
const ID = /^[A-Za-z0-9_.:-]{1,64}$/;
const id = (v) => (typeof v === 'string' && ID.test(v) ? v : undefined);
const idOrNull = (v) => (v === null || v === undefined ? null : id(v));
const bool = (v) => (typeof v === 'boolean' ? v : undefined);
const oneOf = (list) => (v) => (list.includes(v) ? v : undefined);
const clean = (v) => v.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g, ' ').trim();
const text = (max, { empty = false } = {}) => (v) => {
  if (typeof v !== 'string') return undefined;
  const s = clean(v);
  return s.length > max || (!s && !empty) ? undefined : s;
};
const number = (min, max, plain) => (v) => {
  if (v === undefined) return plain;
  return typeof v === 'number' && Number.isFinite(v) && v >= min && v <= max ? v : undefined;
};
const place = (v) => (typeof v === 'string' && v.startsWith('/') && v.length <= 1024 && !v.includes('\0') ? v : undefined);
const tile = (v) => {
  if (!v || typeof v !== 'object') return undefined;
  const title = text(120, { empty: true })(v.title ?? ''), line = text(200, { empty: true })(v.line ?? '');
  return title === undefined || line === undefined ? undefined : Object.freeze({ title, line });
};
const or = (check, plain) => (v) => (v === undefined || v === null ? plain : check(v));

const SPOKEN = 4000;
const IN = {
  go: {
    link: text(300), test: or(bool, false), intro: text(SPOKEN), ack: or(text(200, { empty: true }), ''), tile: or(tile, Object.freeze({ title: '', line: '' })),
    talks: oneOf(TALKS), voice: or(text(200), 'auto'), hears: or(oneOf(HEARS), 'en-US'), max_minutes: number(0.01, 600, 120), alone_minutes: number(0.01, 600, 3),
    profile: place, models: place, helper: place,
  },
  say: { id, text: text(SPOKEN), turn: idOrNull },
  silent: { turn: id },
  quiet: {},
  mute: { on: bool },
  talks: { talks: oneOf(TALKS) },
  tile: { line: text(200, { empty: true }) },
  leave: { why: (v) => (WHY.includes(v) ? v : 'asked') },
};

/** One line -> a frozen message with only the known fields, or null. */
export function parse(line) {
  if (typeof line !== 'string' || line.length > MAX_LINE) return null;
  let o;
  try { o = JSON.parse(line); } catch { return null; }
  if (!o || typeof o !== 'object' || Array.isArray(o) || typeof o.t !== 'string' || !Object.hasOwn(IN, o.t)) return null;
  const m = { t: o.t };
  for (const [k, check] of Object.entries(IN[o.t])) {
    const v = check(Object.hasOwn(o, k) ? o[k] : undefined);
    if (v === undefined) return null;
    m[k] = v;
  }
  fromPython.add(m);
  return Object.freeze(m);
}

// ---------- what goes to Python ----------
const cut = (max) => (v) => clean(String(v ?? '')).slice(0, max);
const count = (v) => (Number.isInteger(v) && v >= 0 ? v : undefined);
const OUT = {
  state: { state: oneOf(['starting', 'joining', 'waiting', 'in_call', 'left', 'failed']), why: (v) => (v === undefined ? null : WHY.includes(v) ? v : 'error') },
  line: { id, who: cut(80), text: cut(4000) },
  turn: { id, who: cut(80), text: cut(4000), lines: (v) => (Array.isArray(v) ? v.filter((x) => id(x)).slice(-60) : undefined), woken: bool, people: count },
  spoken: { id, whole: bool, again: (v) => (v === undefined ? null : bool(v)) }, // again: it goes on by itself in a quiet moment
  talk: { state: oneOf(['sleeping', 'listening', 'thinking', 'speaking']) },
  people: { n: count },
  problem: { code: oneOf(['captions_off', 'mic_off', 'voice']) },
};
/** A message -> its line, or null when it is not one of the contract. */
export function format(o) {
  if (!o || !Object.hasOwn(OUT, o.t)) return null;
  const m = { t: o.t };
  for (const [k, check] of Object.entries(OUT[o.t])) {
    const v = check(o[k]);
    if (v === undefined) return null;
    if (v !== null) m[k] = v;
  }
  let s = JSON.stringify(m);
  // Signs like a quote mark count double in JSON. Then the text is made shorter until the line fits.
  while (s.length > MAX_LINE && m.text) { m.text = m.text.slice(0, Math.floor(m.text.length * 0.7)); s = JSON.stringify(m); }
  return s.length > MAX_LINE ? null : s;
}

export function createWire({ input, output, onMessage = () => {}, onClose = () => {} }) {
  let buf = '', skipping = false, started = false, closed = false;
  // Messages wait here while Python does not read. Nothing in this program ever waits for Python.
  let waiting = [], full = false, dropped = 0;

  function close() {
    if (closed) return;
    closed = true; buf = ''; waiting = [];
    onClose();
  }
  function take(line) {
    const m = parse(line);
    if (!m || (m.t === 'go') === started) return; // first "go", then everything else
    started = true;
    onMessage(m);
  }
  function onData(d) {
    if (closed) return;
    let rest = String(d);
    for (;;) {
      const i = rest.indexOf('\n');
      if (i < 0) break;
      const line = buf + rest.slice(0, i);
      rest = rest.slice(i + 1); buf = '';
      if (skipping) { skipping = false; continue; }
      if (line.length <= MAX_LINE + 1 && line.trim()) take(line.replace(/\r$/, ''));
      if (closed) return;
    }
    // A line without an end must not fill the memory.
    if (skipping) return;
    buf += rest;
    if (buf.length > MAX_LINE + 1) { buf = ''; skipping = true; }
  }

  function flush() {
    while (!closed && !full && waiting.length) full = !output.write(waiting.shift().s + '\n');
  }
  function send(o) {
    const s = format(o);
    if (!s) return false;
    if (closed) return true;
    // Of these only the newest counts.
    if (full && (o.t === 'talk' || o.t === 'people')) waiting = waiting.filter((w) => w.t !== o.t);
    if (waiting.length >= MAX_WAITING) { waiting.shift(); dropped++; }
    waiting.push({ t: o.t, s });
    flush();
    return true;
  }

  input.setEncoding('utf8'); // also puts letters together that arrive in two pieces
  input.on('data', onData);
  for (const e of ['end', 'close', 'error']) input.on(e, close);
  output.on('drain', () => { full = false; flush(); });
  output.on('error', close);

  return {
    send, close,
    get closed() { return closed; },
    get waiting() { return waiting.length; },
    get dropped() { return dropped; },
  };
}
