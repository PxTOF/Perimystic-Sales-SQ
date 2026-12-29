// The ear, with sentences that a voice of this Mac reads into files. Nothing leaves the Mac.
// Without the models or the voices these tests are skipped and say so.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { readWav } from '../src/audio.mjs';

const MODELS = process.env.JOINER_MODELS || fileURLToPath(new URL('../models', import.meta.url));
const BPE = path.join(MODELS, 'kws/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01/bpe.model');
const SR = 16000;
const skip = !fs.existsSync(BPE) ? 'the models are not here, run joiner/setup.sh' : !fs.existsSync('/usr/bin/say') ? 'this is no Mac' : false;
const { createListener, buildKeywords } = skip ? {} : await import('../src/listen.mjs');
const { loadPieces, encode } = await import('../src/bpe.mjs');

const VOICES = ['Samantha', 'Daniel', 'Karen'];
let dir, l, events = [], logs = [];
const cache = new Map();
function clip(text, voice = 'Samantha') {
  const k = `${voice}:${text}`;
  if (!cache.has(k)) {
    const f = path.join(dir, `${cache.size}.wav`);
    execFileSync('/usr/bin/say', ['-v', voice, '-o', f, '--data-format=LEI16@16000', '--', text]);
    cache.set(k, readWav(fs.readFileSync(f)).samples);
  }
  return cache.get(k);
}
const silence = (sec) => new Float32Array(Math.round(sec * SR));
const join = (...parts) => { const o = new Float32Array(parts.reduce((a, p) => a + p.length, 0)); let i = 0; for (const p of parts) { o.set(p, i); i += p.length; } return o; };
async function hear(x) {
  l.reset(); events = [];
  const pcm = Int16Array.from(x, (v) => Math.max(-32768, Math.min(32767, Math.round(v * 32767))));
  for (let i = 0; i < pcm.length; i += 1600) { l.push(pcm.subarray(i, i + 1600)); await l.settled(); }
  return events;
}
const kinds = (type) => events.filter((e) => e.type === type);

before(async () => {
  if (skip) return;
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'joiner-listen-'));
  const on = (type) => (e) => events.push({ type, ...e });
  l = createListener({ modelsDir: MODELS, onSpeechStart: on('start'), onSpeechEnd: on('end'), onWake: on('wake'), onStop: on('stop'), onTurnEnd: on('turn'), log: (...a) => logs.push(a.join(' ')) });
  await l.ready;
});
after(async () => { if (l) await l.close(); if (dir) fs.rmSync(dir, { recursive: true, force: true }); });

test('the wake words are "Hello, wake up", and no name', { skip }, () => {
  const p = loadPieces(BPE), k = buildKeywords(p);
  assert.equal(encode(p, 'hey wake up').join(''), '▁HEY▁WAKE▁UP');
  assert.throws(() => encode(p, '9'));
  assert.deepEqual([...k.meta.values()].map((m) => m.phrase), ['hello wake up', 'hey wake up', 'hi wake up', 'go to sleep', 'stop talking', 'stop']);
  assert.deepEqual(k.skipped, []);
  assert.deepEqual([...k.meta.values()].filter((m) => m.onlyWhileTalking).map((m) => m.phrase), ['stop']);
  assert.throws(() => buildKeywords(p, { wake: [], stop: [] }));
});
test('it hears "Hello, wake up" and "stop" from several voices', { skip }, async () => {
  let wakes = 0, stops = 0;
  for (const v of VOICES) {
    await hear(join(silence(0.8), clip('Hello, wake up.', v), silence(1.5))); wakes += kinds('wake').length > 0;
    await hear(join(silence(0.8), clip('Stop.', v), silence(1.5))); stops += kinds('stop').length > 0;
  }
  assert.ok(wakes >= 2, `wake ${wakes}/3`); assert.ok(stops >= 2, `stop ${stops}/3`);
});
test('wake words and the question in one breath: both in one turn', { skip }, async () => {
  await hear(join(silence(0.8), clip('Hello, wake up. What kind of candles do you make?'), silence(2)));
  assert.equal(kinds('wake').length, 1); assert.ok(kinds('turn').length >= 1);
  const t = kinds('turn').at(-1); assert.ok(t.speechSec > 0.8 && t.audio instanceof Int16Array); assert.ok(['smart-turn', 'silence'].includes(t.reason));
});
test('normal talk does not wake it', { skip }, async () => {
  const talk = ['We have to wake up early for the shoot tomorrow.', 'Hello everyone, how are you today?', 'I think the blue one looks better on the shelf.', 'Could you send me the pictures next week?', 'The week up to Friday is full.'];
  for (const [i, s] of talk.entries()) { await hear(join(silence(0.6), clip(s, VOICES[i % 3]), silence(2))); assert.equal(kinds('wake').length, 0, s); assert.equal(kinds('stop').filter((e) => !e.onlyWhileTalking).length, 0, s); assert.ok(kinds('turn').length >= 1, s); }
});
test('quiet and noise are no turn and no word', { skip }, async () => {
  let r = 7; const noise = Float32Array.from({ length: SR * 4 }, () => { r = (r * 16807) % 2147483647; return (r / 2147483647 - 0.5) * 0.02; });
  await hear(silence(4)); assert.deepEqual(events, []);
  await hear(noise); assert.equal(kinds('wake').length + kinds('stop').length, 0);
});
test('a turn ends after 20 s at the latest', { skip }, async () => {
  const s = clip('I am telling a very long story about candles and shelves and boxes and paper and'); const many = [];
  for (let n = 0; n < 24 * SR; n += s.length) many.push(s.subarray(0, s.length - 2000));
  await hear(join(silence(0.3), ...many, silence(2)));
  for (const t of kinds('turn')) assert.ok(t.audio.length <= 20.1 * SR); assert.ok(kinds('turn').length >= 1);
});
test('sound in other forms, a broken handler and closing do no harm; the log holds no words', { skip }, async () => {
  l.push(Buffer.alloc(3200)); l.push(new Float32Array(1600)); l.push(null); l.push(new Int16Array(0));
  const seen = [];
  const b = createListener({ modelsDir: MODELS, onSpeechStart: () => { throw new Error('candles'); }, log: (...a) => seen.push(a.join(' ')) });
  await b.ready; const c = clip('What kind of candles do you make?'); b.push(join(silence(0.5), c, silence(1))); await b.settled(); await b.close(); await b.close(); b.push(new Int16Array(1600));
  assert.ok(seen.length); assert.doesNotMatch([...seen, ...logs].join('\n'), /candle|wake up|shelf/i);
});
