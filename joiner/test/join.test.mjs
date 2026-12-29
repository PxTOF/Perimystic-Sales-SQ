// The whole program against the pretend Meet page: real Chrome without a window and with a throwaway profile,
// real voice and real ear of this Mac. Never the real Meet, never the owner's Chrome. The test plays Python.
//   node --test test/join.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { startFakeMeet, makeClip } from './fake-meet-server.mjs';

const here = (p) => fileURLToPath(new URL(p, import.meta.url));
const JOIN = here('../bin/join.mjs'), MODELS = here('../models'), HELPER = here('../../.tools/meetspeech');
const missing = [MODELS + '/vad/silero_vad.onnx', HELPER, '/Applications/Google Chrome.app'].find((f) => !fs.existsSync(f));
const skip = missing ? 'a part is missing, run joiner/setup.sh' : false;
const INTRO = 'Hello, I am an AI assistant of Robin from Blue Kite. I am not a person. I write down what is said.';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function start(link, { go = {}, onMessage = () => {}, env = {} } = {}) {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'joiner-profile-'));
  const child = spawn(process.execPath, [JOIN], { stdio: ['pipe', 'pipe', 'pipe'], env: { ...process.env, BRAIN_NO_SEND: '1', ...env } });
  const p = { child, got: [], err: '', raw: '', t0: Date.now() };
  p.send = (o) => child.stdin.write(JSON.stringify(o) + '\n');
  let buf = '';
  child.stdout.setEncoding('utf8').on('data', (d) => { p.raw += d; buf += d; let i; while ((i = buf.indexOf('\n')) >= 0) { const m = JSON.parse(buf.slice(0, i)); buf = buf.slice(i + 1); m.at = Date.now(); p.got.push(m); onMessage(m, p); } });
  child.stderr.setEncoding('utf8').on('data', (d) => { p.err += d; });
  child.stdin.on('error', () => {});
  p.exit = new Promise((r) => child.once('exit', (code, sig) => { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); r({ code, sig, at: Date.now() }); }));
  p.until = async (f, ms, what) => { const end = Date.now() + ms; for (;;) { const m = p.got.find(f); if (m) return m; if (Date.now() > end) throw new Error(`waited for ${what || f}: ${JSON.stringify(p.got.slice(-12))}\n${p.err}`); await sleep(30); } };
  p.states = () => p.got.filter((m) => m.t === 'state').map((m) => (m.why ? `${m.state} ${m.why}` : m.state));
  p.send({ t: 'go', link, test: true, intro: INTRO, ack: 'Yes?', tile: { title: 'AI assistant of Robin', line: 'Blue Kite' }, talks: 'asked', voice: 'auto', max_minutes: 5, alone_minutes: 3, profile, models: MODELS, helper: HELPER, ...go });
  return p;
}
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };

test('a link that is not Meet, a real link in a test run, and a broken start: nothing is opened', { skip }, async () => {
  for (const [link, go, why] of [['https://example.com/', { test: false }, 'link'], ['https://meet.google.com/abc-defg-hij', { test: false }, 'link'], ['https://meet.google.com/abc-defg-hij', {}, 'link'], ['http://127.0.0.1:9/', { helper: '/nowhere/meetspeech' }, 'voice']]) {
    const p = start(link, { go }); const e = await p.exit;
    assert.deepEqual(p.states(), ['starting', `failed ${why}`]); assert.equal(e.code, 1); assert.doesNotMatch(p.err, /meet\.google|example\.com|nowhere/);
  }
});

test('a whole call: introduces itself, hears a question, says the exact words, is muted, stops, leaves', { skip, timeout: 120_000 }, async (t) => {
  const clips = fs.mkdtempSync(path.join(os.tmpdir(), 'joiner-clips-'));
  makeClip(clips, 'ask', 'What kind of candles do you make?'); makeClip(clips, 'stop', 'Stop.'); makeClip(clips, 'wake', 'Hello, wake up. What kind of candles do you make?'); makeClip(clips, 'over', 'Sorry, let me say something about the delivery of the boxes to our shop next week.');
  const meet = await startFakeMeet({ clipsDir: clips, options: { admit: 2500, people: 1 } });
  const p = start(meet.url, { onMessage(m) { if (m.t === 'turn') setTimeout(() => p.send(answer ? { t: 'say', id: `a${m.id}`, text: answer, turn: m.id } : { t: 'silent', turn: m.id }), 50); } });
  let answer = 'We make candles out of bees wax. They burn for a long time. You can choose between four colours and three sizes, and every one is made by hand.';
  t.after(async () => { p.child.kill('SIGKILL'); await meet.close(); fs.rmSync(clips, { recursive: true, force: true }); });

  await p.until((m) => m.state === 'in_call', 40_000, 'the call'); assert.deepEqual(p.states(), ['starting', 'joining', 'waiting', 'in_call']);
  const intro = await p.until((m) => m.t === 'spoken', 30_000, 'the opening words'); assert.deepEqual([intro.id, intro.whole], ['intro', true]);
  const bot = await meet.do('bot'); assert.ok(bot.heardPeak > -40, 'the other side heard it'); assert.ok(bot.log.length >= 1);
  const tile = await meet.do('tile'); assert.match(tile.lines.join(' '), /AI assistant of Robin.*not a person.*Blue Kite/);

  // A question by voice, with captions.
  await sleep(800); await meet.do('say', { clip: 'ask' });
  const turn = await p.until((m) => m.t === 'turn', 12_000, 'the question'); assert.match(turn.text, /candles do you make/); assert.equal(turn.who, 'Alex Morgan'); assert.equal(turn.people, 2);
  const line = p.got.find((m) => m.t === 'line'); assert.ok(turn.lines.includes(line.id));
  await p.until((m) => m.t === 'talk' && m.state === 'speaking' && m.at > turn.at, 4000, 'speaking'); await sleep(900);
  assert.equal((await meet.do('bot')).on, true);

  // Mute in the middle of it.
  p.send({ t: 'mute', on: true }); const cut = await p.until((m) => m.t === 'spoken' && m.id === `a${turn.id}`, 1500, 'cut'); assert.equal(cut.whole, false);
  await sleep(250); assert.ok((await meet.do('bot')).db < -60, 'no sound at all'); assert.match((await meet.do('tile')).lines.join(' '), /sound is off/);
  p.send({ t: 'say', id: 'm1', text: 'This is not heard.', turn: null }); assert.equal((await p.until((m) => m.id === 'm1', 1500)).whole, false);
  p.send({ t: 'mute', on: false }); await sleep(200);

  // "Stop" by voice, without any captions.
  p.send({ t: 'say', id: 's1', text: answer, turn: null }); await sleep(1800); const st = await meet.do('say', { clip: 'stop', captions: false });
  const s1 = await p.until((m) => m.t === 'spoken' && m.id === 's1', 5000, 'stopped'); assert.equal(s1.whole, false); assert.ok(s1.at - st.end < 1000, `quiet ${s1.at - st.end} ms after the word`);
  await sleep(1500);

  // The owner lets it say something. A cough does nothing. Somebody who talks over it makes it silent.
  p.send({ t: 'say', id: 'o1', text: answer, turn: null }); await sleep(1500); await meet.do('noise', 200); await sleep(700); assert.equal((await meet.do('bot')).on, true, 'a cough');
  answer = '';
  const over = await meet.do('say', { clip: 'over' }); const o1 = await p.until((m) => m.t === 'spoken' && m.id === 'o1', 6000, 'talked over');
  assert.equal(o1.whole, false); assert.ok(o1.at - over.start < 2500, `silent after ${o1.at - over.start} ms`);
  await p.until((m) => m.t === 'turn' && /delivery/.test(m.text), 15_000, 'what they said');

  // A second person comes in: now only with the wake words. Then the owner sends it away.
  await meet.do('comeIn', 'Sam Rivera'); await p.until((m) => m.t === 'people' && m.n === 3, 4000, 'people'); await p.until((m) => m.t === 'talk' && m.state === 'sleeping', 4000, 'sleeping');
  const before = p.got.filter((m) => m.t === 'turn').length; await sleep(2000); await meet.do('say', { clip: 'ask', speaker: 'Sam Rivera' }); await sleep(5000); assert.equal(p.got.filter((m) => m.t === 'turn').length, before, 'not asked');
  await meet.do('say', { clip: 'wake', speaker: 'Sam Rivera' }); const w = await p.until((m) => m.t === 'turn' && m.woken, 12_000, 'woken'); assert.match(w.text, /^What kind of candles/); assert.equal(w.who, 'Sam Rivera');
  p.send({ t: 'leave', why: 'asked' }); const e = await p.exit;
  assert.deepEqual([e.code, e.sig], [0, null]); assert.equal(p.states().at(-1), 'left asked');
  assert.doesNotMatch(p.err, /candle|delivery|Alex|Robin|Kite|127\.0\.0\.1|burn/i, 'the log holds no words, no names and no link'); assert.doesNotMatch(p.err, /unexpected|failed/);
});

test('the app dies: quiet at once, out of the call within 5 s, and nothing stays behind', { skip, timeout: 60_000 }, async (t) => {
  for (const how of ['stdin', 'SIGTERM']) {
    const meet = await startFakeMeet({ options: { admit: 200, join: 'now' } }); const p = start(meet.url);
    t.after(async () => { p.child.kill('SIGKILL'); await meet.close(); });
    await p.until((m) => m.t === 'talk' && m.state === 'speaking', 40_000, 'speaking'); await sleep(700); assert.equal((await meet.do('bot')).on, true);
    const kids = String((await import('node:child_process')).execFileSync('/bin/ps', ['-axo', 'pid=,ppid='])).split('\n').map((l) => l.trim().split(/\s+/).map(Number)).filter(([, pp]) => pp === p.child.pid).map(([pid]) => pid); assert.ok(kids.length >= 2);
    const t0 = Date.now(); if (how === 'stdin') p.child.stdin.end(); else p.child.kill('SIGTERM');
    await sleep(350); const b = await meet.do('bot').catch(() => null); if (b) assert.ok(b.db < -60, `${how}: silent`);
    const st = await meet.do('state').catch(() => null); if (st) assert.ok(['call', 'left'].includes(st.screen));
    const e = await p.exit; assert.ok(e.at - t0 < 5000, `${how}: ${e.at - t0} ms`); assert.equal(e.sig, null);
    await sleep(300); assert.deepEqual(kids.filter(alive), [], how);
    if (how === 'SIGTERM') assert.equal(p.states().at(-1), 'left asked');
  }
});

test('nobody lets it in and the owner takes it back; Meet says no; it is alone', { skip, timeout: 90_000 }, async (t) => {
  const run = async (options, go, act, want) => {
    const meet = await startFakeMeet({ options }); const p = start(meet.url, { go }); t.after(async () => { p.child.kill('SIGKILL'); await meet.close(); });
    await act(p); const e = await p.exit; assert.equal(p.states().at(-1), want); return e;
  };
  await run({ admit: 'never' }, {}, async (p) => { await p.until((m) => m.state === 'waiting', 40_000); p.send({ t: 'leave', why: 'asked' }); }, 'left asked');
  await run({ screen: 'guest' }, {}, async () => {}, 'failed guest');
  await run({ join: 'now', people: 0 }, { alone_minutes: 0.05 }, async (p) => { await p.until((m) => m.state === 'left', 40_000); assert.ok(!p.got.some((m) => m.t === 'spoken'), 'nobody there, nothing said'); }, 'left alone');
});
