// Tests for captions.mjs: raw captions of Meet -> finished lines. All captions here are invented. They have the
// habits of real ones: a block grows word by word, the last words are written again, the tail goes away and comes
// back, and the start of a long block is cut off.
import { test, mock, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { createCaptionTracker, tokenize, normWord, sameWord, alignWords } from '../src/captions.mjs';

const T0 = 1_800_000_000_000;
const ALEX = 'Alex Morgan', SAM = 'Sam Rivera';
afterEach(() => mock.timers.reset());

const SENTENCES = [
  'Good morning, can you hear me well?',
  'We make candles in a small workshop near the river.',
  'Last year we sold about 300 boxes to hotels.',
  'What kind of videos do you film for shops?',
  'Okay, that sounds good to me.',
  'I will ask my colleague and write to you after the holidays.',
];
// Types the sentences the way Meet does. The word that was typed last gets a full stop or a question mark too early,
// and the next change takes it away again. Between two sentences there is a pause.
function typed(sentences, { trimTo = 0, blockKey = 'b1', speaker = ALEX, pause = 2000, step = 300 } = {}) {
  const caps = [];
  let t = T0, before = '';
  for (const s of sentences) {
    const w = s.split(' ');
    for (let i = 1; i <= w.length; i++) {
      let now = w.slice(0, i).join(' ');
      if (i < w.length && i % 3 === 0) now = now.replace(/[,.?]?$/, '.');
      let text = (before + ' ' + now).trim();
      if (trimTo && text.length > trimTo) text = text.slice(-trimTo);
      caps.push({ type: 'caption', speaker, text, blockKey, t });
      t += step;
    }
    before = (before + ' ' + s).trim();
    t += pause;
  }
  return { caps, finalText: before };
}
// Plays the events on a pretend clock, 10 ms at a time.
function replay(caps, opts = {}) {
  mock.timers.enable({ apis: ['setTimeout', 'Date'], now: caps[0].t - 1000 });
  const out = { updates: [], settled: [], stale: [] };
  let seq = 0;
  const tr = createCaptionTracker({
    ...opts,
    onUpdate: (u) => out.updates.push({ ...u, at: Date.now(), seq: seq++ }),
    onSettled: (s) => out.settled.push({ ...s, at: Date.now(), seq: seq++ }),
    onStale: (s) => out.stale.push({ ...s, at: Date.now(), seq: seq++ }),
  });
  const adv = (to) => { while (Date.now() < to) mock.timers.tick(Math.min(10, to - Date.now())); };
  for (const e of caps) { adv(e.t); tr.push(e); }
  adv(Date.now() + 3000);
  tr.close();
  mock.timers.reset();
  return out;
}
const words = (s) => tokenize(s).map(normWord).filter(Boolean);
const said = (r) => r.settled.map((s) => s.text);

test('word helpers: same words, loosely', () => {
  assert.deepEqual(tokenize('  Hey  Alex,\nare? '), ['Hey', 'Alex,', 'are?']);
  assert.equal(normWord('Alex!'), 'alex');
  assert.equal(normWord("I\u2019ll"), "i'll");
  assert.equal(normWord('3:00.'), '300');
  assert.ok(sameWord('work', 'works'));
  assert.ok(sameWord('3', '300'));
  assert.ok(!sameWord('he', 'are'));
  assert.ok(!sameWord('i', "i'll"));
  assert.ok(!sameWord('for', 'forecast'));
  assert.deepEqual(alignWords(['a', 'b', 'c'], ['a', 'c'], true), [0, -1, 1]);
});

test('each sentence comes out once, whole and in order', () => {
  const r = replay(typed(SENTENCES).caps);
  assert.deepEqual(said(r), SENTENCES);
  assert.ok(r.settled.every((s) => s.speaker === ALEX && s.self === false));
  const added = new Set(r.updates.flatMap((u) => words(u.added)));
  for (const w of words(SENTENCES.join(' '))) assert.ok(added.has(w), `"${w}" was never reported as new`);
});

test('Meet cuts off the start of the block, even inside a word: nothing changes', () => {
  for (const trimTo of [65, 80, 120, 200]) assert.deepEqual(said(replay(typed(SENTENCES, { trimTo }).caps)), SENTENCES, `cut to ${trimTo}`);
});

test('words that are written again while somebody talks are reported as new only once', () => {
  const ev = (dt, text) => ({ type: 'caption', speaker: ALEX, text, blockKey: 'b1', t: T0 + dt });
  const r = replay([ev(0, 'The blue one'), ev(300, 'The blue one work.'), ev(600, 'The blue one works, but'), ev(900, 'The blue one works, but not today.')]);
  assert.deepEqual(r.updates.map((u) => u.added), ['The blue one', 'work.', 'works, but', 'not today.']);
  assert.deepEqual(said(r), ['The blue one works, but not today.']);
});

test('a settled word that goes away and comes back is not said twice', () => {
  const ev = (dt, text) => ({ type: 'caption', speaker: ALEX, text, blockKey: 'b1', t: T0 + dt });
  const r = replay([
    ev(0, 'Let me look at the list, okay.'),
    ev(2000, 'Let me look at the list'),
    ev(2300, 'Let me look at the list. Okay the green box is better.'),
  ]);
  assert.deepEqual(said(r), ['Let me look at the list, okay.', 'the green box is better.']);
});

test('a line settles settleMs after its last change. A longer wait joins lines', () => {
  const { caps } = typed(SENTENCES, { pause: 700 });
  for (const settleMs of [700, 1200]) {
    const { settled, updates } = replay(caps, { settleMs });
    for (const s of settled) {
      const last = updates.filter((u) => u.seq < s.seq).pop();
      assert.equal(s.at - last.at, settleMs, s.text);
      assert.equal(last.text, s.text);
      assert.equal(s.t, last.t);
    }
  }
  assert.ok(replay(caps, { settleMs: 1200 }).settled.length < replay(caps, { settleMs: 700 }).settled.length);
});

test('two people at once, and the assistant itself', () => {
  const ev = (dt, speaker, text, blockKey) => ({ type: 'caption', speaker, text, blockKey, t: T0 + dt });
  const { settled, updates } = replay([
    ev(0, 'You', 'Hello, I am', 'b1'),
    ev(300, ALEX, 'Hey', 'b2'),
    ev(600, 'You', 'Hello, I am an AI assistant.', 'b1'),
    ev(700, ALEX, 'Hey Sam, are you', 'b2'),
    ev(1000, ALEX, 'Hey Sam, are you there?', 'b2'),
    ev(2500, SAM, 'Yes, I am here.', 'b3'),
  ]);
  assert.deepEqual(settled.map((s) => [s.speaker, s.self, s.text]), [
    ['You', true, 'Hello, I am an AI assistant.'],
    [ALEX, false, 'Hey Sam, are you there?'],
    [SAM, false, 'Yes, I am here.'],
  ]);
  assert.deepEqual(updates.filter((u) => u.speaker === ALEX).map((u) => u.added), ['Hey', 'Sam, are you', 'there?']);
});

test('a block that is drawn again with the same words is not reported again', () => {
  const r = replay([
    { type: 'caption', speaker: ALEX, text: 'Can we look at the second film', blockKey: 'b1', t: T0 },
    { type: 'caption', speaker: ALEX, text: 'Can we look at the second film', blockKey: 'b7', t: T0 + 2000 },
    { type: 'caption', speaker: ALEX, text: 'Can we look at the second film please', blockKey: 'b7', t: T0 + 2300 },
  ]);
  assert.deepEqual(said(r), ['Can we look at the second film', 'please']);
});

test('a line that Meet drops still settles once', () => {
  const ev = (dt, text) => ({ type: 'caption', speaker: ALEX, text, blockKey: 'b1', t: T0 + dt });
  const { settled } = replay([
    ev(0, 'Good morning everyone.'),
    ev(2000, 'Good morning everyone. Shall we start'),
    ev(2300, 'Good morning everyone.'),
    ev(5000, 'Good morning everyone. Shall we start with the colours?'),
  ]);
  assert.deepEqual(settled.map((s) => s.text), ['Good morning everyone.', 'Shall we start', 'with the colours?']);
  assert.equal(settled[1].at - (T0 + 2300), 1400);
});

test('no captions for 60 s counts as trouble only while the call has sound', () => {
  mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 0 });
  let stale = 0;
  const tr = createCaptionTracker({ onStale: () => stale++ });
  tr.push({ type: 'caption', speaker: ALEX, text: 'hello', blockKey: 'b1', t: 0 });
  mock.timers.tick(120_000);
  assert.equal(stale, 0, 'silence is only silence');
  tr.push({ type: 'caption', speaker: ALEX, text: 'hello there', blockKey: 'b1', t: 120_000 });
  for (let i = 0; i < 11; i++) { mock.timers.tick(5000); tr.markAudioActive(); }
  assert.equal(stale, 0, 'not yet after 55 s');
  mock.timers.tick(5100);
  assert.equal(stale, 1, 'after 60 s');
  mock.timers.tick(60_000); tr.markAudioActive(); mock.timers.tick(60_000);
  assert.equal(stale, 1, 'only once');
  tr.push({ type: 'caption', speaker: ALEX, text: 'are you there', blockKey: 'b2', t: Date.now() });
  tr.markAudioActive();
  mock.timers.tick(30_000); tr.markAudioActive();
  mock.timers.tick(30_100);
  assert.equal(stale, 2, 'again after the captions came back');
  tr.close();
});

test('flush settles what is still open. close stops everything', () => {
  const got = [];
  const tr = createCaptionTracker({ onSettled: (s) => got.push(s.text) });
  tr.push({ type: 'caption', speaker: SAM, text: 'one more thing', blockKey: 'b1' });
  assert.deepEqual(tr.pending().map((p) => p.text), ['one more thing']);
  tr.flush();
  assert.deepEqual(got, ['one more thing']);
  tr.close();
  tr.push({ type: 'caption', speaker: SAM, text: 'too late', blockKey: 'b9' });
  assert.deepEqual(tr.pending(), []);
});

test('broken events change nothing', () => {
  const tr = createCaptionTracker({ onSettled: () => assert.fail('nothing to settle') });
  for (const e of [null, undefined, {}, { type: 'caption' }, { type: 'caption', speaker: SAM, text: '   ' }, { type: 'captions_on' }]) tr.push(e);
  tr.flush(); tr.close();
});

test('a callback that fails does not stop the others, and the log has no words of the call', () => {
  const lines = [], orig = console.error;
  console.error = (...a) => lines.push(a.join(' '));
  try {
    const tr = createCaptionTracker({ onSettled: (s) => { throw new Error('bad: ' + s.text); } });
    tr.push({ type: 'caption', speaker: SAM, text: 'a secret sentence', blockKey: 'b1' });
    tr.flush(); tr.close();
  } finally { console.error = orig; }
  assert.equal(lines.length, 1);
  assert.ok(!/secret/.test(lines[0]));
});
