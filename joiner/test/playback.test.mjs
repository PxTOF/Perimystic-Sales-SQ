// The sound into the call and the card on the camera, on the pretend Meet page in a hidden Chrome:
// no gaps (checked sample by sample on the microphone track, and again after WebRTC), clear(), mute(), duck(),
// the events, the card, and how the hearing arrives. Nothing leaves this Mac.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { launchBrowser } from '../src/browser.mjs';
import { joinMeet } from '../src/meet.mjs';
import { resampleTo48k, float32ToB64, int16ToFloat, floatToInt16, b64ToInt16, wavBytes, readWav } from '../src/audio.mjs';
import { startFakeMeet } from './fake-meet-server.mjs';

const SR = 48000;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms, step = 30) { const end = Date.now() + ms; while (Date.now() < end) { const v = await fn(); if (v) return v; await sleep(step); } return null; }

// ---------------------------------------------------------------- without a browser
test('resampleTo48k is clean (1 kHz tone, 22.05 -> 48 kHz)', () => {
  const sr = 22050, n = sr * 2, x = new Int16Array(n);
  for (let i = 0; i < n; i++) x[i] = Math.round(16000 * Math.sin(2 * Math.PI * 1000 * i / sr));
  const y = resampleTo48k(x, sr);
  let e = 0, s = 0;
  for (let i = 2000; i < y.length - 2000; i++) { const r = (16000 / 32768) * Math.sin(2 * Math.PI * 1000 * i / SR); e += (y[i] - r) ** 2; s += r * r; }
  const snr = 10 * Math.log10(s / e);
  assert.ok(snr > 70, `${snr.toFixed(1)} dB`);
  assert.ok(Math.abs(y.length - n * SR / sr) < 2);
});
test('sound helpers: there and back', () => {
  const f = Float32Array.from([0, 0.5, -0.5, 1, -1, 2]);
  assert.deepEqual([...floatToInt16(f)], [0, 16384, -16383, 32767, -32767, 32767]);
  const w = readWav(wavBytes(f, 16000));
  assert.equal(w.rate, 16000); assert.equal(w.samples.length, 6);
  assert.ok(Math.abs(w.samples[1] - 0.5) < 0.001);
  const p = Int16Array.from([1, -2, 300]);
  assert.deepEqual([...b64ToInt16(Buffer.from(p.buffer).toString('base64'))], [1, -2, 300]);
  assert.equal(int16ToFloat(p)[0], 1 / 32768);
});

// ---------------------------------------------------------------- helpers
// A tone without a jump, cut into chunks of uneven size.
function toneChunks(totalSec, sizesMs, freq = 500, amp = 0.3) {
  const total = Math.round(totalSec * SR), out = [];
  let i = 0, k = 0;
  while (i < total) {
    const len = Math.min(total - i, Math.round(sizesMs[k++ % sizesMs.length] * SR / 1000)), c = new Float32Array(len);
    for (let j = 0; j < len; j++) c[j] = amp * Math.sin(2 * Math.PI * freq * (i + j) / SR);
    out.push(c); i += len;
  }
  return out;
}
const span = (x, level) => { let on = -1, off = -1; for (let i = 0; i < x.length; i++) if (Math.abs(x[i]) > level) { if (on < 0) on = i; off = i; } return { on, off, ms: on < 0 ? 0 : (off - on + 1) / SR * 1000 }; };
// Jumps in a recorded clean tone: x[n+1] + x[n-1] - 2cos(w) x[n] is about 0 for a clean sine.
function jumps(x, freq) {
  const c = 2 * Math.cos(2 * Math.PI * freq / SR), { on, off, ms } = span(x, 0.05);
  let n = 0, last = -1e9;
  for (let i = on + 200; i < off - 200; i++) if (Math.abs(x[i + 1] + x[i - 1] - c * x[i]) > 0.004 && i - last > 48) { n++; last = i; }
  return { n: on < 0 ? -1 : n, ms };
}
// Holes after a codec: 10 ms windows inside the sound that fall below half of the middle level.
function holes(x, win = 480) {
  const r = [];
  for (let i = 0; i + win <= x.length; i += win) { let s = 0; for (let j = i; j < i + win; j++) s += x[j] * x[j]; r.push(Math.sqrt(s / win)); }
  const act = r.map((v, i) => [v, i]).filter(([v]) => v > 0.02);
  if (!act.length) return { n: -1, ms: 0 };
  const first = act[0][1], last = act.at(-1)[1], med = act.map(([v]) => v).sort((a, b) => a - b)[act.length >> 1];
  let n = 0; for (let i = first + 1; i < last; i++) if (r[i] < med * 0.5) n++;
  return { n, ms: (last - first + 1) * win / SR * 1000 };
}

// ---------------------------------------------------------------- the page
let dir, context, page, meet;
const events = [], heard = [];
const ev = (type, id) => events.find((e) => e.type === type && e.id === id);
const enqueue = (f32, id) => page.evaluate(([b, i]) => window.__meetbot.enqueue(b, i), [float32ToB64(f32), id]);
const record = () => page.evaluate(() => window.__recStart());
async function recorded(which = 'direct') {
  await page.evaluate(() => window.__recStop());
  const b = Buffer.from(await page.evaluate((w) => window.__recGet(w), which), 'base64');
  return new Float32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length));
}

before(async () => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'joiner-playback-'));
  meet = await startFakeMeet({ options: { join: 'now' } });
  ({ context, page } = await launchBrowser({
    profileDir: path.join(dir, 'profile'), headless: true, test: true,
    botConfig: { tile: { title: 'Assistant of Jamie Stone', line: 'Example Studio' } },
    onAudio: (b64) => heard.push({ t: Date.now(), n: Buffer.from(b64, 'base64').length / 2 }),
    onEvent: (e) => events.push({ ...e, at: Date.now() }),
  }));
  await joinMeet(page, meet.url, { test: true, timeoutMs: 20_000 });
  // Two recorders: the microphone track itself, and the same track after WebRTC (Opus).
  await page.evaluate(async () => {
    const ac = new AudioContext({ sampleRate: 48000 });
    const code = `class R extends AudioWorkletProcessor {
      constructor() { super(); this.on = false; this.port.onmessage = (e) => { this.on = e.data === 'start'; }; }
      process(inp) { const x = inp[0] && inp[0][0]; if (this.on && x) this.port.postMessage(x.slice(0)); return true; } }
      registerProcessor('rec', R);`;
    await ac.audioWorklet.addModule(URL.createObjectURL(new Blob([code], { type: 'application/javascript' })));
    const mk = (stream) => {
      const src = ac.createMediaStreamSource(stream), node = new AudioWorkletNode(ac, 'rec');
      const r = { chunks: [], node, an: ac.createAnalyser(), fast: ac.createAnalyser() };
      r.an.fftSize = 256; r.fast.fftSize = 32;
      node.port.onmessage = (e) => r.chunks.push(e.data);
      src.connect(node); node.connect(ac.destination); src.connect(r.an); src.connect(r.fast);
      return r;
    };
    const tr = window.micStream.getAudioTracks()[0];
    const rec = (window.__rec = { direct: mk(new MediaStream([tr])) });
    const p1 = new RTCPeerConnection(), p2 = new RTCPeerConnection();
    p1.onicecandidate = (e) => e.candidate && p2.addIceCandidate(e.candidate);
    p2.onicecandidate = (e) => e.candidate && p1.addIceCandidate(e.candidate);
    const got = new Promise((res) => { p2.ontrack = (e) => { const ms = new MediaStream([e.track]), a = new Audio(); a.muted = true; a.srcObject = ms; a.play().catch(() => {}); rec.rx = mk(ms); res(); }; });
    p1.addTrack(tr.clone(), new MediaStream([tr]));
    const o = await p1.createOffer(); await p1.setLocalDescription(o); await p2.setRemoteDescription(o);
    const an = await p2.createAnswer(); await p2.setLocalDescription(an); await p1.setRemoteDescription(an);
    await got;
    const both = [rec.direct, rec.rx];
    window.__recStart = () => both.forEach((r) => { r.chunks = []; r.node.port.postMessage('start'); });
    window.__recStop = () => both.forEach((r) => r.node.port.postMessage('stop'));
    window.__recGet = (which) => {
      const ch = rec[which].chunks; let n = 0; for (const c of ch) n += c.length;
      const all = new Float32Array(n); let at = 0; for (const c of ch) { all.set(c, at); at += c.length; }
      const u8 = new Uint8Array(all.buffer); let s = '';
      for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
      return btoa(s);
    };
    const peak = (an) => { const b = new Float32Array(an.fftSize); an.getFloatTimeDomainData(b); let m = 0; for (const v of b) m = Math.max(m, Math.abs(v)); return m; };
    window.__level = () => peak(rec.direct.an);
    window.__waitSilent = async (t0, limitMs = 500) => { while (performance.now() - t0 < limitMs) { if (peak(rec.direct.fast) < 0.002) return performance.now() - t0; await new Promise((r) => setTimeout(r, 1)); } return -1; };
  });
  await sleep(1000); // the codec settles
});
after(async () => {
  await context?.close().catch(() => {});
  await meet?.close();
  if (dir) fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5 });
});

test('one tone in uneven chunks and two ids plays without a gap, also after WebRTC', async (t) => {
  await record(); await sleep(300);
  const chunks = toneChunks(3, [120, 37, 150, 61, 200, 90, 13]);
  for (let k = 0; k < chunks.length; k++) await enqueue(chunks[k], k < chunks.length / 2 ? 'g1' : 'g2');
  assert.ok(await until(() => ev('playback_done', 'g2'), 6000));
  await sleep(400);
  const direct = jumps(await recorded('direct'), 500), rx = holes(await recorded('rx'));
  t.diagnostic(`${chunks.length} chunks, ${direct.ms.toFixed(1)} ms on the track, ${rx.ms} ms after WebRTC`);
  assert.equal(direct.n, 0, 'jumps on the track');
  assert.ok(Math.abs(direct.ms - 3000) < 5, `${direct.ms} ms`);
  assert.equal(rx.n, 0, 'holes after WebRTC');
  assert.ok(Math.abs(rx.ms - 3000) < 60, `${rx.ms} ms`);
  const [s1, d1, s2, d2] = [ev('playback_started', 'g1'), ev('playback_done', 'g1'), ev('playback_started', 'g2'), ev('playback_done', 'g2')];
  assert.ok(s1 && d1 && s2 && d2 && s1.at <= s2.at && d1.at <= d2.at && !d1.stopped && !d2.stopped);
  assert.equal(await page.evaluate(() => window.__meetbot.stats.underruns), 0);
});

test('the pretend Meet page logs when the assistant can be heard', async () => {
  assert.ok(await until(async () => !(await meet.do('bot')).on, 3000), 'quiet first');
  const before = (await meet.do('bot')).log.length;
  for (const c of toneChunks(0.6, [200])) await enqueue(c, 'log');
  assert.ok(await until(async () => (await meet.do('bot')).log.length >= before + 2, 5000));
  const b = await meet.do('bot'), [on, off] = b.log.slice(before);
  assert.ok(on.on && !off.on && Math.abs(off.t - on.t - 600) < 150, `${off.t - on.t} ms`);
  assert.equal(b.on, false);
  assert.ok(b.heardPeak > -30, `the other people hear it too (${b.heardPeak.toFixed(0)} dB)`);
  const info = await page.evaluate(() => window.__meetbot.micInfo());
  assert.ok(info.some((x) => x.on && x.bytes > 0));
});

test('clear(): silence at once, every id is reported, and it works again after that', async (t) => {
  const after = [], wall = [];
  for (let k = 0; k < 3; k++) {
    await record(); await sleep(100);
    const chunks = toneChunks(4, [200]).map(float32ToB64);
    await page.evaluate(([cs, n]) => cs.forEach((c, i) => window.__meetbot.enqueue(c, `c${n}${i < 10 ? 'a' : 'b'}`)), [chunks, k]);
    await sleep(700 + k * 37);
    const r = await page.evaluate(async () => {
      const level = window.__level(), t0 = performance.now(), res = window.__meetbot.clear();
      return { level, res, ms: await window.__waitSilent(t0), speaking: window.__meetbot.isSpeaking() };
    });
    await sleep(150);
    assert.ok(r.level > 0.1); assert.equal(r.speaking, false);
    assert.deepEqual(r.res.stoppedIds, [`c${k}a`, `c${k}b`]);
    after.push(span(await recorded(), 0.003).ms - r.res.playedMs); wall.push(r.ms);
  }
  t.diagnostic(`sound after the call ${after.map((v) => v.toFixed(0)).join(', ')} ms; silent on the track after ${wall.map((v) => v.toFixed(0)).join(', ')} ms`);
  assert.ok(after.every((v) => v <= 50 && v > -5), String(after));
  assert.ok(wall.every((v) => v >= 0 && v < 200), String(wall));
  await sleep(100);
  const done = events.filter((e) => e.type === 'playback_done' && /^c0/.test(e.id));
  assert.equal(done.length, 2); assert.ok(done.every((e) => e.stopped === true));
  await enqueue(toneChunks(0.3, [300])[0], 'again');
  const d = await until(() => ev('playback_done', 'again'), 3000);
  assert.equal(d.stopped, false);
});

test('mute(true): stops at once and lets nothing through until mute(false). Hearing goes on', async () => {
  for (const c of toneChunks(3, [300])) await enqueue(c, 'm1');
  await sleep(400);
  const r = await page.evaluate(() => window.__meetbot.mute(true));
  assert.deepEqual(r.stoppedIds, ['m1']);
  assert.ok(await until(() => ev('playback_done', 'm1')?.stopped, 1000));
  await sleep(200);
  await record();
  const q = await enqueue(toneChunks(0.5, [500])[0], 'm2');
  assert.equal(q.muted, true);
  assert.ok(await until(() => ev('playback_done', 'm2')?.stopped, 1000), 'the caller does not wait for ever');
  assert.equal(ev('playback_started', 'm2'), undefined);
  const n = heard.length;
  await sleep(700);
  assert.equal(span(await recorded(), 0.003).ms, 0);
  assert.ok(heard.length > n + 3, 'still hears');
  assert.ok((await meet.do('tile')).lines.includes('My sound is off'));
  await page.evaluate(() => window.__meetbot.mute(false));
  await enqueue(toneChunks(0.3, [300])[0], 'm3');
  assert.equal((await until(() => ev('playback_done', 'm3'), 3000)).stopped, false);
});

test('duck(): down to 0.15 and back', async () => {
  for (const c of toneChunks(3, [250])) await enqueue(c, 'duck');
  await sleep(700);
  const r = await page.evaluate(async () => {
    const wait = (ms) => new Promise((ok) => setTimeout(ok, ms)), full = window.__level();
    window.__meetbot.duck(true); await wait(300); const low = window.__level();
    window.__meetbot.duck(false); await wait(300); const back = window.__level();
    window.__meetbot.clear();
    return { low: low / full, back: back / full };
  });
  assert.ok(Math.abs(r.low - 0.15) < 0.02, `${r.low}`);
  assert.ok(Math.abs(r.back - 1) < 0.03, `${r.back}`);
});

test('the card always says that it is an AI', async () => {
  const AI = 'AI assistant \u00b7 not a person';
  const tile = () => meet.do('tile');
  const states = { sleeping: 'Writing down what is said', listening: 'Listening\u2026', thinking: 'Thinking\u2026', speaking: 'Speaking. Say \u2018Stop\u2019 to stop me' };
  for (const [s, want] of Object.entries(states)) {
    assert.equal(await page.evaluate((v) => window.__meetbot.setState(v), s), true);
    assert.deepEqual((await tile()).lines, ['Assistant of Jamie Stone', AI, want, 'Example Studio']);
  }
  assert.equal(await page.evaluate(() => window.__meetbot.setState('dancing')), false);
  await page.evaluate(() => window.__meetbot.setTile({ line: 'Jamie Stone speaks now' }));
  assert.equal((await tile()).lines.at(-1), 'Jamie Stone speaks now');
  await page.evaluate(() => window.__meetbot.setTile({ title: 'A real person', line: '' }));
  assert.deepEqual((await tile()).lines, ['A real person', AI, states.speaking]);
  await page.evaluate(() => window.__meetbot.setTile({ title: '  ' }));
  assert.equal((await tile()).lines[0], 'AI assistant');
  // It is really painted: the middle of the video has bright pixels.
  const bright = await page.evaluate(async () => {
    await new Promise((r) => setTimeout(r, 400));
    const v = document.getElementById('tile'), c = document.createElement('canvas'); c.width = 640; c.height = 360;
    const g = c.getContext('2d'); g.drawImage(v, 0, 0, 640, 360);
    const d = g.getImageData(100, 205, 440, 30).data; let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i] > 150) n++;
    return n;
  });
  assert.ok(bright > 200, `${bright} bright points`);
  if (process.env.TILE_SHOT) await page.locator('#tile').screenshot({ path: process.env.TILE_SHOT });
});

test('hearing: a chunk about every 85 ms, 16 kHz, nothing lost', async () => {
  heard.length = 0;
  await sleep(2000);
  const c = heard.slice(2), iv = c.slice(1).map((x, i) => x.t - c[i].t).sort((a, b) => a - b), mid = iv[iv.length >> 1];
  const rate = c.slice(1).reduce((s, x) => s + x.n, 0) / ((c.at(-1).t - c[0].t) / 1000);
  assert.ok(c.length > 10 && mid >= 60 && mid <= 110, `${mid} ms`);
  assert.ok(Math.abs(rate - 16000) < 1200, `${Math.round(rate)} a second`);
});
