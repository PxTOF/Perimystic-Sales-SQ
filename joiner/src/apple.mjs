// The voice of the assistant and a spare transcriber, both made by Apple, through the small Swift helper in
// native/meetspeech. joiner/setup.sh builds it to .tools/meetspeech. It writes down only English. Nothing here uses the internet.
//
//   const apple = createAppleSpeech({ binPath });         // binPath is optional
//   await apple.tts.warm();                               // the first sentence is slow (about 1 s) without this
//   const pcm = await apple.tts.synth('Hello.');          // Int16Array, 22050 Hz mono, about 0.1 s for a sentence
//   apple.tts.stop();                                     // ends the sentence being made and every waiting one
//   const why = await apple.whyNoTranscriber();           // null when it can work, else one plain sentence
//   const s = apple.stt(); s.on('final', ({ text, t }) => ...).on('missing', ({ msg }) => ...); s.write(int16At16k); await s.close();
//
// voice 'auto' is the best English voice on this Mac. Another voice is named by its identifier.
// The helpers are child processes. They are ended when this process ends, and they end by themselves when it dies.
// No error of this file holds the words that were said.
import { execFile, spawn } from 'node:child_process';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

export const DEFAULT_BIN = fileURLToPath(new URL('../../.tools/meetspeech', import.meta.url));

// ---- choosing a voice
const HINDI = /[\u0900-\u097f]/;
const QUALITY = { 1: 'compact', 2: 'enhanced', 3: 'premium' }; // AVSpeechSynthesisVoiceQuality
// Robot and joke voices, voices that Apple keeps for Siri, and copies of a real person's voice: never a choice.
const NOT_NATURAL = /\.eloquence\.|\.speech\.synthesis\.voice\.|siri|gryphon|personalvoice/i;

// Natural English voices, best first: [{ id, name, lang, quality }]. Between equal ones: the accent of this Mac, then en-US, en-GB.
// With lang 'hi' the Hindi ones.
export function rankVoices(voices, prefer = 'en-US', lang = 'en') {
  const small = (v) => /super-compact/.test(v.id);
  const accent = (v) => [prefer, 'en-US', 'en-GB'].indexOf(v.lang) + 1 || 9;
  const score = (v) => v.quality * 10 - (small(v) ? 5 : 0);
  return voices.filter((v) => v.lang.toLowerCase().split('-')[0] === lang && !NOT_NATURAL.test(v.id))
    .sort((a, b) => score(b) - score(a) || accent(a) - accent(b) || a.name.localeCompare(b.name))
    .map((v) => ({ id: v.id, name: v.name, lang: v.lang, quality: small(v) ? 'super-compact' : QUALITY[v.quality] || 'compact' }));
}

// What this Mac can do: { voices, prefer, transcriber, why }. Takes about 0.3 s.
export async function info({ binPath = DEFAULT_BIN } = {}) {
  const out = await new Promise((resolve, reject) => {
    const c = execFile(binPath, ['info'], { timeout: 15000, maxBuffer: 4 << 20 },
      (err, stdout) => (err ? reject(new Error(`speech helper gave no answer (${err.code || err.signal})`)) : resolve(stdout)));
    c.stdin?.on('error', () => {});
  });
  return JSON.parse(out.trim().split('\n').pop());
}

export async function listVoices({ lang, ...o } = {}) {
  const i = await info(o);
  return rankVoices(i.voices || [], i.prefer, lang);
}

// Identifier of the best English voice on this Mac, or null when there is none. A newly downloaded voice counts at once.
export async function bestVoice({ binPath = DEFAULT_BIN, voices, prefer, lang = 'en' } = {}) {
  const list = voices ? rankVoices(voices, prefer, lang) : await listVoices({ binPath, lang });
  return list[0]?.id || null;
}

// ---- child processes: end every helper when Node ends
const children = new Set();
let exitHooked = false;
function track(child) {
  children.add(child);
  child.once('exit', () => children.delete(child));
  if (!exitHooked) {
    exitHooked = true;
    process.once('exit', () => { for (const c of children) { try { c.kill('SIGKILL'); } catch (_) {} } });
  }
}

function lineReader(stream, onLine) {
  let buf = '';
  stream.setEncoding('utf8');
  stream.on('data', (d) => {
    buf += d;
    let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      if (!line) continue;
      let ev; try { ev = JSON.parse(line); } catch (_) { continue; }
      onLine(ev);
    }
  });
}

function startHelper(bin, args) {
  if (!fs.existsSync(bin)) throw new Error('the speech helper is missing, run ./sales-sq meet-setup');
  const child = spawn(bin, args, { stdio: ['pipe', 'pipe', 'ignore'] });
  track(child);
  child.on('error', () => {});       // it could not start; 'close' or the time limit tells the caller
  child.stdin.on('error', () => {}); // the helper is gone; 'exit' tells the caller
  return child;
}

// While nothing is waiting, the helper must not keep Node alive. While a sentence is being made, it must.
function setRef(child, on) {
  for (const h of [child, child.stdout, child.stdin]) {
    try { on ? h.ref?.() : h.unref?.(); } catch (_) {}
  }
}

const stopped = () => Object.assign(new Int16Array(0), { stopped: true });

export function createAppleSpeech({ binPath = DEFAULT_BIN } = {}) {
  // ---------------- voice ----------------
  let child = null, ready = null, seq = 0, stops = 0, auto = null, hindi = null;
  const jobs = new Map();      // id -> { chunks, resolve, reject }
  const warms = new Map();     // voice id -> [{ resolve, reject }]
  let closed = false;

  function updateRef() { if (child) setRef(child, jobs.size > 0 || warms.size > 0); }

  async function pick(voice, text = '') {
    // An English voice cannot read Hindi letters. Every Mac can have a Hindi voice, and without one the normal voice tries.
    if (HINDI.test(text)) {
      hindi ||= bestVoice({ binPath, lang: 'hi' }).catch(() => null);
      const id = await hindi;
      if (id) return id;
      hindi = null;
    }
    if (voice && voice !== 'auto') return voice;
    auto ||= bestVoice({ binPath }).then((id) => {
      if (!id) throw new Error('this Mac has no English voice');
      return id;
    }).catch((e) => { auto = null; throw e; });
    return auto;
  }

  function ensure() {
    if (closed) throw new Error('the voice is closed');
    if (child && child.exitCode === null && !child.killed) return ready;
    child = startHelper(binPath, ['tts']);
    const me = child;
    ready = new Promise((resolve, reject) => {
      const to = setTimeout(() => { reject(new Error('the voice did not start')); me.kill('SIGKILL'); }, 15000);
      lineReader(me.stdout, (ev) => {
        if (ev.type === 'ready') { clearTimeout(to); resolve(); } else if (child === me) onEvent(ev);
      });
      me.once('close', (code, sig) => {
        clearTimeout(to);
        const err = new Error(`the voice helper ended (${sig || code})`);
        reject(err);
        if (child !== me) return;
        child = null;
        for (const [, j] of jobs) j.reject(err);
        jobs.clear();
        for (const [, ws] of warms) ws.forEach((w) => w.reject(err));
        warms.clear();
      });
    });
    ready.catch(() => {});
    updateRef();
    return ready;
  }

  function onEvent(ev) {
    if (ev.type === 'warmed') {
      const ws = warms.get(ev.voice); warms.delete(ev.voice);
      (ws || []).forEach((w) => (ev.ok ? w.resolve() : w.reject(new Error('this voice is not on this Mac'))));
      updateRef();
      return;
    }
    const j = ev.id != null ? jobs.get(String(ev.id)) : null;
    if (!j) return;
    if (ev.type === 'audio') j.chunks.push(Buffer.from(ev.b64, 'base64'));
    else if (ev.type === 'error') j.error = `the voice failed (${ev.where})`;
    else if (ev.type === 'done' || ev.type === 'stopped') {
      jobs.delete(String(ev.id));
      updateRef();
      if (j.error && ev.type === 'done') return j.reject(new Error(j.error));
      const all = Buffer.concat(j.chunks);
      const out = new Int16Array(all.length >> 1); // a fresh, aligned copy
      new Uint8Array(out.buffer).set(all.subarray(0, out.length * 2));
      if (ev.type === 'stopped') out.stopped = true; // a stopped sentence comes back early, usually empty
      j.resolve(out);
    }
  }

  function send(o) { child?.stdin.write(JSON.stringify(o) + '\n'); }

  const tts = {
    sampleRate: 22050,
    async warm(voices = 'auto') {
      await Promise.all([].concat(voices).map(async (name) => {
        const id = await pick(name);
        await ensure();
        await new Promise((resolve, reject) => {
          if (!warms.has(id)) warms.set(id, []);
          warms.get(id).push({ resolve, reject });
          updateRef();
          send({ cmd: 'warm', voice: id });
        });
      }));
    },
    async synth(text, { voice = 'auto' } = {}) {
      const before = stops;
      const vid = await pick(voice, String(text || ''));
      await ensure();
      if (stops !== before) return stopped(); // stopped while the voice was still starting
      const id = 's' + (++seq), body = String(text || '');
      return new Promise((resolve, reject) => {
        const me = child;
        // A voice that hangs is ended, and the next sentence starts a new one.
        const to = setTimeout(() => { try { me.kill('SIGKILL'); } catch (_) {} }, 15000 + body.length * 60);
        const end = (f) => (x) => { clearTimeout(to); f(x); };
        jobs.set(id, { chunks: [], resolve: end(resolve), reject: end(reject) });
        updateRef();
        send({ cmd: 'say', id, text: body, voice: vid });
      });
    },
    stop() {
      stops += 1;
      if (child && jobs.size) send({ cmd: 'stop' });
    },
    async close() {
      closed = true; stops += 1;
      const c = child; child = null;
      if (!c) return;
      for (const [, j] of jobs) j.resolve(stopped());
      jobs.clear();
      for (const [, ws] of warms) ws.forEach((w) => w.resolve());
      warms.clear();
      if (c.exitCode !== null || c.signalCode !== null) return;
      await new Promise((r) => {
        const to = setTimeout(() => { try { c.kill('SIGKILL'); } catch (_) {} r(); }, 1000);
        c.once('exit', () => { clearTimeout(to); r(); });
        try { c.stdin.end(JSON.stringify({ cmd: 'quit' }) + '\n'); } catch (_) { c.kill('SIGKILL'); }
      });
    },
    get pid() { return child?.pid; },
  };

  // ---------------- transcriber (only on macOS 26 and newer) ----------------
  const sessions = new Set();
  function stt({ locale = 'en-US', context = null, fast = false, partials = true } = {}) {
    const args = ['stt', '--locale', locale];
    if (context && context.length) args.push('--context', [].concat(context).join(','));
    if (fast) args.push('--fast');
    if (!partials) args.push('--no-volatile');
    const c = startHelper(binPath, args);
    const handlers = { partial: [], final: [], ready: [], error: [], missing: [] };
    const call = (name, ev) => handlers[name].forEach((f) => { try { f(ev); } catch (_) {} });
    let isReady = false, ended = false;
    const done = new Promise((r) => { c.once('close', r); c.once('error', r); });
    lineReader(c.stdout, (ev) => {
      if (ev.type === 'ready') { isReady = true; call('ready', ev); }
      else if (ev.type === 'partial' || ev.type === 'final') call(ev.type, { text: ev.text, t: Date.now(), audioStartMs: ev.a0, audioEndMs: ev.a1, fedMs: ev.fed });
      else if (ev.type === 'error') call(ev.where === 'missing' ? 'missing' : 'error', ev);
    });
    const s = {
      pid: c.pid,
      get ready() { return isReady; },
      // 16 kHz mono 16-bit samples. They may come before the helper is ready, the pipe keeps them.
      write(int16) {
        if (ended || c.exitCode !== null) return;
        c.stdin.write(Buffer.from(int16.buffer, int16.byteOffset, int16.byteLength));
      },
      on(event, cb) { (handlers[event] ||= []).push(cb); return s; },
      // Finishes the text of what was written, then ends the helper (after 3 s at most).
      async close({ timeoutMs = 3000 } = {}) {
        if (!ended) { ended = true; try { c.stdin.end(); } catch (_) {} }
        const to = setTimeout(() => { try { c.kill('SIGKILL'); } catch (_) {} }, timeoutMs);
        await done;
        clearTimeout(to);
        sessions.delete(s);
      },
    };
    sessions.add(s);
    done.then(() => sessions.delete(s));
    return s;
  }

  return {
    tts,
    stt,
    async whyNoTranscriber() {
      try { const i = await info({ binPath }); return i.transcriber ? null : i.why || 'The transcriber cannot work on this Mac.'; }
      catch (_) { return 'The speech helper does not work. Set up the call assistant again.'; }
    },
    async close() { await Promise.all([tts.close(), ...[...sessions].map((s) => s.close({ timeoutMs: 500 }))]); },
  };
}
