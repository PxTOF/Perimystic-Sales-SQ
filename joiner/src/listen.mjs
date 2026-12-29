// The ear: sound of the call in (16 kHz mono Int16 chunks, about 100 ms each), events out. All on this Mac.
//
//   speech start / end    Silero VAD (sherpa-onnx), windows of 512 samples
//   wake and stop words   keyword spotter of sherpa-onnx (zipformer gigaspeech 3.3M, int8), pieces from bpe.mjs
//   end of a turn         Smart Turn v3.2 at each end of speech (more than 0.7 sure), else 1.3 s of quiet,
//                         else after 20 s
//
// Every model runs on one thread. All work except Smart Turn happens inside push(). Smart Turn runs on the
// thread of onnxruntime and answers later. The keyword spotter only runs around speech (see kwsOpen), so quiet costs little.
//
// `t` is seconds of sound that this listener got since it was made. `at` is Date.now() of the event.
//
//   const l = createListener({ modelsDir, onWake, onStop, onSpeechStart, onSpeechEnd, onTurnEnd });
//   await l.ready;                 // Smart Turn is loaded
//   l.push(int16Chunk);            // as the sound arrives
//   l.reset(); await l.close();
import path from 'node:path';
import os from 'node:os';
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import sherpa from 'sherpa-onnx-node';
import { SmartTurn } from '@micdrop/smart-turn';
import { NodeSmartTurnModel } from '@micdrop/smart-turn/node';
import { loadPieces, encode } from './bpe.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SR = 16000;
const WIN = 512;

// boost and thr: how much the spotter likes the words, and how sure it has to be.
// onlyWhileTalking: talk.mjs obeys it only while the assistant speaks or thinks.
export const PHRASES = {
  wake: [
    { phrase: 'hello wake up', boost: 2.0, thr: 0.12 },
    { phrase: 'hey wake up', boost: 1.5, thr: 0.20 },
    { phrase: 'hi wake up', boost: 1.5, thr: 0.20 },
  ],
  stop: [
    { phrase: 'go to sleep', boost: 1.5, thr: 0.20 },
    { phrase: 'stop talking', boost: 1.5, thr: 0.20 },
    // A low number on purpose: how sure the spotter is of so short a word depends on where it falls in its
    // 320 ms steps. talk.mjs looks at the whole sentence afterwards, so a wrong "stop" only costs a moment.
    { phrase: 'stop', boost: 2.0, thr: 0.015, onlyWhileTalking: true },
  ],
};

export function buildKeywords(pieces, phrases = PHRASES) {
  const lines = [], meta = new Map(), skipped = [];
  for (const [kind, list] of [['WAKE', phrases.wake], ['STOP', phrases.stop]])
    for (const p of list) {
      let toks;
      try { toks = encode(pieces, p.phrase); } catch { skipped.push(p.phrase); continue; }
      const tag = `K${meta.size}`;
      meta.set(tag, { kind, phrase: p.phrase, onlyWhileTalking: !!p.onlyWhileTalking });
      lines.push(`${toks.join(' ')} :${p.boost} #${p.thr} @${tag}`);
    }
  if (![...meta.values()].some((m) => m.kind === 'WAKE')) throw new Error('listen: no usable wake phrase');
  return { lines, meta, skipped };
}

export const LISTEN_DEFAULTS = {
  // A bare "stop" is only about 0.25 s long. With a longer minimum the speech detector drops it before the spotter hears it.
  vad: { threshold: 0.5, minSilenceDuration: 0.25, minSpeechDuration: 0.12, maxSpeechDuration: 25, windowSize: WIN },
  turnProb: 0.7,        // Smart Turn probability that ends a turn
  silenceSec: 1.3,      // silence (from the estimated end of speech) that ends a turn anyway
  maxTurnSec: 20,       // hard cap on one turn
  smartTurnSec: 8,      // Smart Turn looks at the last 8 s (its own window)
  prerollSec: 0.5,      // audio kept from before the VAD fires, so the turn starts with the first word
  kwsQuietSec: 0.6,     // the spotter stops this long after the VAD's speech end (its phrases land within ~0.7 s)
  kwsLeadSec: 0.8,      // audio a new spotter stream is primed with at a speech start
  kwsGraceSec: 0.8,     // how long the previous stream keeps running beside it, to finish its phrase
  kwsMaxStreamSec: 30,  // a new primed stream after this much unbroken speech
};

/**
 * onSpeechStart, onSpeechEnd   { t, at }
 * onWake, onStop               { phrase, onlyWhileTalking, t, at }
 * onTurnEnd                    { audio, prob, reason: 'smart-turn' | 'silence' | 'max', t, at, start, speechSec }
 * options                      other values than LISTEN_DEFAULTS
 */
export function createListener({
  modelsDir = path.resolve(HERE, '../models'), phrases = PHRASES,
  onSpeechStart, onSpeechEnd, onWake, onStop, onTurnEnd, log = () => {}, options = {},
} = {}) {
  const O = { ...LISTEN_DEFAULTS, ...options, vad: { ...LISTEN_DEFAULTS.vad, ...(options.vad || {}) } };
  const emit = (fn, name, e) => { if (!fn) return; try { fn(e); } catch (err) { log('listen: a handler failed', name, err?.name || 'error'); } };

  // ---------- keyword spotter ----------
  const KM = path.join(modelsDir, 'kws/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01');
  const pieces = loadPieces(path.join(KM, 'bpe.model'));
  const kw = buildKeywords(pieces, phrases);
  const tmp = mkdtempSync(path.join(os.tmpdir(), 'listen-kws-'));
  let kws;
  try {
    const kwFile = path.join(tmp, 'keywords.txt');
    writeFileSync(kwFile, kw.lines.join('\n') + '\n');
    kws = new sherpa.KeywordSpotter({
      featConfig: { sampleRate: SR, featureDim: 80 },
      modelConfig: {
        transducer: {
          encoder: path.join(KM, 'encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx'),
          decoder: path.join(KM, 'decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx'),
          joiner: path.join(KM, 'joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx'),
        },
        tokens: path.join(KM, 'tokens.txt'), numThreads: 1, provider: 'cpu', debug: 0,
      },
      maxActivePaths: 4, numTrailingBlanks: 1, keywordsScore: 1.0, keywordsThreshold: 0.25, keywordsFile: kwFile,
    });
  } finally { rmSync(tmp, { recursive: true, force: true }); }

  // ---------- VAD ----------
  const makeVad = () => new sherpa.Vad({
    sileroVad: { model: path.join(modelsDir, 'vad/silero_vad.onnx'), ...O.vad },
    sampleRate: SR, numThreads: 1, provider: 'cpu', debug: 0,
  }, 60);
  let vad = makeVad();

  // ---------- Smart Turn ----------
  const stModel = new NodeSmartTurnModel({ model: path.join(modelsDir, 'turn/smart-turn-v3.2-cpu.onnx'), threads: 1 });
  const st = new SmartTurn({ model: stModel, threshold: O.turnProb });
  const ready = st.load();
  ready.catch(err => log('listen: Smart Turn did not load', err?.name || 'error'));

  // ---------- state ----------
  let fed = 0;                      // samples fed since creation
  let rest = new Float32Array(0);   // samples waiting for a full VAD window
  let speaking = false;             // VAD state
  let closed = false;
  const preroll = [];               // recent windows while no turn is open
  const prerollMax = Math.ceil(O.prerollSec * SR / WIN);
  let turn = null;                  // { id, start, chunks[], n, speechEnd, inSilence, speechSamples, speechStartAt, prob }
  let turnSeq = 0, checkSeq = 0;
  const pending = new Set();        // in-flight Smart Turn checks
  const stats = { pushes: 0, pushMs: [], checks: 0, checkMs: [] };

  // The spotter finds far fewer words on a stream that runs for long. So it only runs around speech: each
  // speech start opens a fresh stream primed with the last 0.8 s of audio (the previous stream, if
  // any, finishes beside it for 0.8 s), and the spotter goes idle 0.6 s after speech ends and after
  // every detection. Silence costs nothing.
  let kstreams = [], lastSpeechEnd = 0;
  const kring = []; const kringMax = Math.ceil(O.kwsLeadSec * SR / WIN);
  function kwsOpen(prime) {
    for (const k of kstreams) if (k.until === null) k.until = fed + Math.round(O.kwsGraceSec * SR);
    const k = { s: kws.createStream(), fed: 0, until: null };
    if (prime) for (const x of kring) { k.s.acceptWaveform({ samples: x, sampleRate: SR }); k.fed += x.length; }
    kstreams.push(k);
  }

  const T = (n = fed) => n / SR;
  const ev = (o) => ({ ...o, at: Date.now() });

  // `before` = samples already counted in `fed` that the caller will add itself (the current window)
  function startTurn(withPreroll, before = 0) {
    turn = { id: ++turnSeq, start: fed - before, chunks: [], n: 0, speechEnd: null, inSilence: false, speechSamples: 0, speechStartAt: fed, prob: null };
    st.reset();
    if (withPreroll) { for (const w of preroll) addToTurn(w); turn.start -= turn.n; }
    preroll.length = 0;
  }
  function addToTurn(w) { turn.chunks.push(w); turn.n += w.length; st.push(w); }

  function endTurn(reason, prob) {
    const tr = turn; turn = null; checkSeq++; // stale checks are ignored
    // cut the audio a little after the last word (the VAD's own 0.25 s tail is kept)
    const keep = reason === 'max' || tr.speechEnd === null ? tr.n : Math.max(0, Math.min(tr.n, tr.speechEnd - tr.start));
    const audio = new Int16Array(keep); let o = 0;
    for (const c of tr.chunks) {
      for (let i = 0; i < c.length && o < keep; i++, o++) {
        const v = c[i] * 32768; audio[o] = v > 32767 ? 32767 : v < -32768 ? -32768 : v;
      }
      if (o >= keep) break;
    }
    const speechSec = (tr.speechSamples + (speaking ? fed - tr.speechStartAt : 0)) / SR;
    emit(onTurnEnd, 'onTurnEnd', ev({ audio, prob: prob ?? null, reason, t: T(), start: T(tr.start), speechSec: +speechSec.toFixed(2) }));
  }

  function checkTurn() {
    const tr = turn, id = ++checkSeq; const t0 = performance.now();
    stats.checks++;
    const p = st.predict().then(r => {
      stats.checkMs.push(performance.now() - t0);
      if (closed || turn !== tr) return;
      tr.prob = r.probability;
      if (id === checkSeq && tr.inSilence && r.probability > O.turnProb) endTurn('smart-turn', r.probability);
    }, err => log('listen: Smart Turn failed', err?.name || 'error')).finally(() => pending.delete(p));
    pending.add(p);
  }

  function onWindow(w) {
    vad.acceptWaveform(w);
    fed += w.length;
    const det = vad.isDetected();
    while (!vad.isEmpty()) vad.pop();   // segments are not needed; keep the queue empty

    if (det && !speaking) {
      speaking = true;
      kwsOpen(true);
      emit(onSpeechStart, 'onSpeechStart', ev({ t: T() }));
      if (!turn) startTurn(true, w.length);
      else { turn.inSilence = false; checkSeq++; }
      turn.speechStartAt = Math.max(turn.start, fed - Math.round(O.vad.minSpeechDuration * SR));
    }

    if (turn) addToTurn(w);
    else { preroll.push(w); if (preroll.length > prerollMax) preroll.shift(); }

    if (!det && speaking) {
      speaking = false; lastSpeechEnd = fed;
      emit(onSpeechEnd, 'onSpeechEnd', ev({ t: T() }));
      if (turn) {
        turn.speechSamples += fed - turn.speechStartAt;
        turn.speechEnd = fed; turn.inSilence = true;
        checkTurn();
      }
    }

    runKws(w);
    if (!speaking && kstreams.length && fed - lastSpeechEnd >= O.kwsQuietSec * SR) kstreams = [];
    else if (speaking && kstreams.length && kstreams[kstreams.length - 1].fed > O.kwsMaxStreamSec * SR) kwsOpen(true);

    if (turn) {
      if (fed - turn.start >= O.maxTurnSec * SR) {
        endTurn('max', turn.prob);
        if (speaking) startTurn(false);
      } else if (turn.inSilence && fed - (turn.speechEnd - O.vad.minSilenceDuration * SR) >= O.silenceSec * SR) {
        endTurn('silence', turn.prob);
      }
    }
  }

  function runKws(w) {
    kring.push(w); if (kring.length > kringMax) kring.shift();
    if (kstreams.length > 1) kstreams = kstreams.filter(k => k.until === null || fed < k.until);
    for (const k of kstreams) {
      k.s.acceptWaveform({ samples: w, sampleRate: SR }); k.fed += w.length;
      while (kws.isReady(k.s)) {
        kws.decode(k.s);
        const r = kws.getResult(k.s);
        if (r.keyword) {   // start clean: a fresh unprimed stream if speech goes on, else idle
          kstreams = []; if (speaking) kwsOpen(false);
          keyword(r.keyword); return;
        }
      }
    }
  }
  function keyword(tag) {
    const m = kw.meta.get(tag); if (!m) return;
    const e = ev({ phrase: m.phrase, onlyWhileTalking: m.onlyWhileTalking, t: T() });
    if (m.kind === 'WAKE') emit(onWake, 'onWake', e); else emit(onStop, 'onStop', e);
  }

  function toFloat(chunk) {
    if (chunk instanceof Float32Array) return chunk;
    let i16 = chunk;
    if (!(chunk instanceof Int16Array)) {
      const u8 = chunk instanceof ArrayBuffer ? new Uint8Array(chunk) : new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength);
      const n = u8.byteLength >> 1;
      i16 = (u8.byteOffset & 1) ? new Int16Array(u8.slice(0, n * 2).buffer) : new Int16Array(u8.buffer, u8.byteOffset, n);
    }
    const f = new Float32Array(i16.length);
    for (let i = 0; i < i16.length; i++) f[i] = i16[i] / 32768;
    return f;
  }

  /** Feeds call audio: Int16Array (or a Buffer of s16le, or Float32Array in -1..1), 16 kHz mono. */
  function push(chunk) {
    if (closed || !chunk || !chunk.length) return;
    const t0 = performance.now();
    const x = toFloat(chunk);
    let buf = x;
    if (rest.length) { buf = new Float32Array(rest.length + x.length); buf.set(rest); buf.set(x, rest.length); }
    let i = 0;
    for (; i + WIN <= buf.length; i += WIN) onWindow(buf.slice(i, i + WIN));
    rest = buf.slice(i);
    stats.pushes++; stats.pushMs.push(performance.now() - t0);
    if (stats.pushMs.length > 5000) stats.pushMs.splice(0, 2500);
  }

  /** Forgets any open turn and the detectors' state. The clock (t) keeps running. */
  function reset() {
    turn = null; checkSeq++; speaking = false; preroll.length = 0; kring.length = 0; rest = new Float32Array(0);
    vad.reset(); while (!vad.isEmpty()) vad.pop();
    kstreams = [];
    st.reset();
  }

  /** Stops the listener and frees the Smart Turn runtime. */
  async function close() {
    if (closed) return; closed = true; turn = null;
    await Promise.allSettled([...pending]);
    try { await ready; } catch {}
    try { await stModel.release(); } catch {}
    kstreams = []; vad = null; kws = null;
  }

  /** Resolves when no Smart Turn check is in flight (tests use it to replay audio faster than real time). */
  async function settled() { while (pending.size) await Promise.allSettled([...pending]); }

  return {
    push, reset, close, ready, settled, stats,
    get keywords() { return kw.lines.slice(); },
    /** seconds of audio fed so far (the clock events use) */
    get time() { return T(); },
    get speaking() { return speaking; },
    get inTurn() { return !!turn; },
  };
}
