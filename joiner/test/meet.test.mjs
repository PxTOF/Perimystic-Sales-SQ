// Joining, captions, people and the end of the call, on the pretend Meet page in a hidden Chrome with a throwaway
// profile. No real Meet address is opened and nothing leaves this Mac.
import { test, before, after, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { launchBrowser } from '../src/browser.mjs';
import { joinMeet, watchCall, leaveMeet, enableCaptions, waitForOthers, ensureMicOn, micIsOff, peopleCount, checkLink, _RX as RX } from '../src/meet.mjs';
import { createCaptionTracker } from '../src/captions.mjs';
import { b64ToInt16, wavBytes } from '../src/audio.mjs';
import { startFakeMeet } from './fake-meet-server.mjs';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms, step = 50) { const end = Date.now() + ms; while (Date.now() < end) { const v = await fn(); if (v) return v; await sleep(step); } return null; }
const code = (c) => (e) => { assert.equal(e.code, c, e.stack); return true; };
const TILE = { title: 'Assistant of Jamie Stone', line: 'Example Studio' };

let dir, context, meet, page;
let events = [], sound = [];
const outside = [];

before(async () => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'joiner-meet-'));
  const clips = path.join(dir, 'clips'); fs.mkdirSync(clips);
  const tone = new Float32Array(16000); for (let i = 0; i < tone.length; i++) tone[i] = 0.4 * Math.sin(2 * Math.PI * 440 * i / 16000);
  fs.writeFileSync(path.join(clips, 'tone.wav'), wavBytes(tone, 16000));
  fs.writeFileSync(path.join(clips, 'tone.txt'), 'This stands for a tone.');
  meet = await startFakeMeet({ clipsDir: clips });
  ({ context } = await launchBrowser({
    profileDir: path.join(dir, 'profile'), headless: true, test: true, botConfig: { tile: TILE },
    onAudio: (b) => sound.push(b64ToInt16(b)), onEvent: (e) => events.push({ ...e, at: Date.now() }),
  }));
  context.on('request', (r) => { if (!/^(http:\/\/127\.0\.0\.1:|data:|blob:|about:)/.test(r.url())) outside.push(r.url()); });
});
after(async () => {
  await context?.close().catch(() => {});
  await meet?.close();
  if (dir) fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5 });
});
afterEach(async () => { await page?.close().catch(() => {}); page = null; });

// Opens a fresh page with these options and joins.
async function join(options = {}, more = {}) {
  events = []; sound = [];
  meet.setOptions(options);
  page = await context.newPage();
  const seen = [];
  const result = await joinMeet(page, meet.url, { test: true, timeoutMs: 20_000, onStatus: (s) => seen.push(s), ...more });
  return { result, seen };
}
const never = async () => { for (const c of await meet.do('clicks')) assert.ok(!RX.never.test(c) && !/\bphone|other ways/i.test(c), `it pressed "${c}"`); };

test('only a real Meet code or the test page may be opened', () => {
  assert.equal(checkLink('https://meet.google.com/abc-defg-hij'), 'https://meet.google.com/abc-defg-hij');
  assert.equal(checkLink(' https://meet.google.com/ABC-defg-hij?authuser=2&pli=1#x '), 'https://meet.google.com/abc-defg-hij');
  assert.equal(checkLink('http://127.0.0.1:4711/', { test: true }), 'http://127.0.0.1:4711/');
  for (const l of ['', null, 'https://meet.google.com/new', 'https://meet.google.com/', 'http://meet.google.com/abc-defg-hij', 'https://meet.google.com.example.com/abc-defg-hij',
    'https://example.com/https://meet.google.com/abc-defg-hij', 'https://meet.google.com@example.com/abc-defg-hij', 'https://meet.google.com/abc-defg-hij/../new', 'javascript:alert(1)', 'http://127.0.0.1:4711/'])
    assert.throws(() => checkLink(l), code('link'), String(l));
  for (const l of ['https://meet.google.com/abc-defg-hij', 'http://127.0.0.1:4711/other', 'http://127.0.0.1@example.com/', 'http://localhost:4711/', 'https://127.0.0.1:4711/'])
    assert.throws(() => checkLink(l, { test: true }), code('link'), l);
});

test('the join button is found by its first words, never the guest, switch or phone buttons', () => {
  for (const n of ['Join now', 'Join now without camera', 'Ask to join', 'Ask to join anyway', 'Join anyway', 'Join here too', 'Join the call now']) assert.ok(RX.join.test(n), n);
  for (const n of ['Continue as guest', 'Switch here', 'Present', 'Join and use a phone for audio', 'Join now with phone audio', 'Other ways to join', 'Use Companion mode']) assert.ok(!RX.join.test(n), n);
  assert.ok(RX.never.test('Continue as guest') && RX.never.test('Switch here'));
});

test('a wrong link opens nothing', async () => {
  page = await context.newPage();
  await assert.rejects(joinMeet(page, meet.url), code('link'));
  await assert.rejects(joinMeet(page, 'https://example.com/', { test: true }), code('link'));
  assert.equal(page.url(), 'about:blank');
});

test('asks to join, waits, and comes in with microphone, card and people', async () => {
  const { result, seen } = await join({ admit: 1500, name: 1, mic: 'off', cam: 'off' }, { name: 'AI assistant of Jamie Stone' });
  assert.equal(result, 'in_call');
  assert.deepEqual(seen, ['joining', 'waiting', 'in_call']);
  const st = await meet.do('state');
  assert.equal(st.screen, 'call');
  assert.equal(st.name, 'AI assistant of Jamie Stone');
  assert.ok(st.mic && st.cam, 'microphone and camera were turned on');
  assert.equal(await peopleCount(page), 2);
  assert.deepEqual((await meet.do('tile')).lines.slice(0, 2), ['Assistant of Jamie Stone', 'AI assistant \u00b7 not a person']);
  await never();
});

test('joins at once when Meet lets it, and closes the note over the call', async () => {
  const { seen } = await join({ join: 'now', popup: 1, people: 2 });
  assert.deepEqual(seen, ['joining', 'in_call']);
  assert.equal(await page.getByRole('button', { name: 'Got it' }).count(), 0);
  assert.equal(await peopleCount(page), 3);
});

test('a lost click is done again', async () => {
  await join({ join: 'now', lostclick: 1 });
  assert.equal((await meet.do('clicks')).filter((c) => c === 'Join now').length, 2);
});

test('a "Leave call" button on the waiting screen is not the call', async () => {
  await assert.rejects(join({ admit: 'never', lobbyleave: 1 }, { timeoutMs: 5000 }), code('timeout'));
});

test('nobody lets it in: timeout. Somebody says no: denied', async () => {
  const p = join({ admit: 'never' });
  p.catch(() => {});
  await until(async () => page && (await meet.do('state')).screen === 'waiting', 10_000);
  await meet.do('deny');
  await assert.rejects(p, code('denied'));
});

for (const [screen, want] of [['guest', 'guest'], ['signin', 'signin'], ['denied', 'denied'], ['badcode', 'link'], ['over', 'ended'], ['noanswer', 'timeout']]) {
  test(`first screen "${screen}" gives the code ${want}, and nothing is pressed`, async () => {
    await assert.rejects(join({ screen }), code(want));
    assert.deepEqual(await meet.do('clicks'), []);
  });
}

test('already in the call with this account: joins too, never switches', async () => {
  await join({ screen: 'switch' });
  assert.ok((await meet.do('clicks')).includes('Join here too'));
  await never();
});

test('a page that cannot be opened gives error. A closed window gives closed. A stop gives asked', async () => {
  page = await context.newPage();
  await assert.rejects(joinMeet(page, 'http://127.0.0.1:9/', { test: true }), code('error'));
  const p = join({ admit: 'never' }); p.catch(() => {});
  await until(async () => page && (await meet.do('state')).screen === 'waiting', 10_000);
  await page.close();
  await assert.rejects(p, code('closed'));
  const ac = new AbortController();
  const q = join({ admit: 'never' }, { signal: ac.signal }); q.catch(() => {});
  setTimeout(() => ac.abort(), 1500);
  await assert.rejects(q, code('asked'));
});

for (const [name, options] of [['a click of the page script', {}], ['the old name of the button', { labels: 'old' }], ['already on', { captions: 'on' }], ['only a real key press', { captions: 'stubborn' }]]) {
  test(`captions turn on: ${name}`, async () => {
    await join({ join: 'now', ...options });
    assert.equal(await enableCaptions(page, { tries: 3 }), true);
    assert.equal((await meet.do('state')).captions, true);
  });
}

test('captions that never turn on give false', async () => {
  await join({ join: 'now', captions: 'broken' });
  assert.equal(await enableCaptions(page, { tries: 1, attempts: 1 }), false);
});

test('captions are read from the structure of Meet: names, words, two people, a long block', async () => {
  await join({ join: 'now', people: 2, trim: 60 });
  const settled = [];
  const tr = createCaptionTracker({ onSettled: (s) => settled.push([s.speaker, s.self, s.text]) });
  let n = 0;
  const pump = setInterval(() => { while (n < events.length) tr.push(events[n++]); }, 20);
  try {
    assert.ok(await enableCaptions(page));
    const lines = [['Alex Morgan', 'Good morning, we make candles in a small workshop near the river.'], ['Alex Morgan', 'What kind of videos do you film for shops like ours?'], ['Sam Rivera', 'And who will read this?']];
    for (const [speaker, text] of lines) { await meet.do('caption', speaker, text, 1200); await sleep(1100); }
    await meet.do('caption', 'You', 'I am an AI assistant.');
    await until(() => settled.length >= 4, 4000);
    assert.deepEqual(settled, [...lines.map(([s, t]) => [s, false, t]), ['You', true, 'I am an AI assistant.']]);
  } finally { clearInterval(pump); tr.close(); }
});

test('a person speaks over WebRTC: the sound arrives, the captions come 0.9 s later', async () => {
  await join({ join: 'now' });
  assert.ok(await enableCaptions(page));
  assert.ok(await until(() => events.filter((e) => e.type === 'remote_track').length === 3, 5000), 'three streams like Meet');
  await meet.do('loadClip', 'tone');
  sound = []; events = [];
  const { start } = await meet.do('say', { clip: 'tone' });
  await sleep(2600);
  const all = sound.flatMap((c) => [...c]);
  const loud = all.filter((v) => Math.abs(v) > 3000).length / 16000;
  assert.ok(loud > 0.5, `loud for ${loud.toFixed(2)} s`);
  const caps = events.filter((e) => e.type === 'caption');
  assert.equal(caps.at(-1).text, 'This stands for a tone.');
  assert.equal(caps.at(-1).speaker, 'Alex Morgan');
  const lag = caps.at(-1).t - (start + 1000);
  assert.ok(lag > 850 && lag < 1500, `captions ${lag} ms behind`);
});

test('people come and go. A muted microphone is seen and turned on', async () => {
  await join({ join: 'now', people: 0 });
  assert.equal(await peopleCount(page), 1);
  assert.equal(await waitForOthers(page, { timeoutMs: 300, pollMs: 100 }), false);
  const w = waitForOthers(page, { timeoutMs: 5000, pollMs: 100 });
  await meet.do('comeIn', 'Sam Rivera');
  assert.equal(await w, true);
  assert.equal(await meet.do('comeIn', 'Robin Lee'), 3);
  assert.equal(await peopleCount(page), 3);
  await meet.do('goOut', 'Sam Rivera');
  assert.equal(await peopleCount(page), 2);
  assert.equal(await micIsOff(page), false);
  assert.equal(await ensureMicOn(page), false);
  await meet.do('hostMute');
  assert.equal(await micIsOff(page), true);
  assert.equal(await ensureMicOn(page), true);
  assert.equal(await micIsOff(page), false);
});

test('the end of the call is noticed: ended, removed, alone, too long, closed', async () => {
  const quick = { pollMs: 200, aloneMinutes: 1, maxMinutes: 5 };
  for (const [order, want, more] of [['endCall', 'ended', {}], ['remove', 'ended', {}], [null, 'too_long', { maxMinutes: 0.01 }], ['goOut', 'alone', { aloneMinutes: 0.01 }]]) {
    await join({ join: 'now' });
    const w = watchCall(page, { ...quick, ...more });
    if (order !== 'goOut') { await sleep(300); }
    if (order) await meet.do(order, 'Alex Morgan');
    assert.equal(await w, want, String(order));
    await page.close();
  }
  await join({ join: 'now' });
  const w = watchCall(page, quick);
  await page.close();
  assert.equal(await w, 'closed');
});

test('a call goes on while people are there and while a note covers it', async () => {
  await join({ join: 'now' });
  assert.ok(await enableCaptions(page));
  await meet.do('caption', 'Alex Morgan', "I think no one else is here and you're the only one here.");
  await meet.do('popup');
  const w = watchCall(page, { pollMs: 200, aloneMinutes: 0.005 });
  assert.equal(await Promise.race([w, sleep(2000).then(() => 'still there')]), 'still there');
  await meet.do('endCall');
  assert.equal(await w, 'ended');
});

test('leaves when a note lies over the button', async () => {
  await join({ join: 'now' });
  await meet.do('popup');
  await leaveMeet(page);
  assert.equal((await meet.do('state')).screen, 'left');
});

test('leaves with the button', async () => {
  await join({ join: 'now' });
  await leaveMeet(page);
  assert.equal((await meet.do('state')).screen, 'left');
  await leaveMeet(page); // a second time does nothing
  await never();
});

test('nothing outside this Mac was asked for', () => assert.deepEqual(outside, []));
