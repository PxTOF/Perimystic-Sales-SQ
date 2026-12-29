// The voice and the spare transcriber. No sound is played: the voice gives numbers, and the tests count them.
// The parts that need the real helper are skipped until ./sales-sq meet-setup was run.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { DEFAULT_BIN, bestVoice, createAppleSpeech, info, rankVoices } from '../src/apple.mjs';

const real = { skip: fs.existsSync(DEFAULT_BIN) ? false : 'the speech helper is not built' };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };
const rms = (a) => { let s = 0; for (const v of a) s += (v / 32768) ** 2; return Math.sqrt(s / Math.max(1, a.length)); };
async function until(fn, ms) { const end = Date.now() + ms; while (Date.now() < end) { const v = await fn(); if (v) return v; await sleep(50); } return null; }

const v = (id, quality, lang) => ({ id: `com.apple.${id}`, name: id.split('.').pop(), lang, quality });
const LIST = [
  v('voice.compact.en-US.Samantha', 1, 'en-US'), v('voice.compact.en-GB.Daniel', 1, 'en-GB'), v('voice.compact.en-IE.Moira', 1, 'en-IE'),
  v('voice.super-compact.en-AU.Karen', 1, 'en-AU'), v('voice.premium.fr-FR.Aude', 3, 'fr-FR'), v('eloquence.en-US.Flo', 3, 'en-US'),
  v('speech.synthesis.voice.Bells', 3, 'en-US'), v('ttsbundle.siri_Nicky_en-US_premium', 3, 'en-US'), v('speech.personalvoice.X', 3, 'en-US'),
];

test('the best voice is natural and English', async () => {
  const name = async (o) => (await bestVoice(o))?.split('.').pop();
  assert.equal(await name({ voices: LIST }), 'Samantha');
  assert.equal(await name({ voices: LIST, prefer: 'en-IE' }), 'Moira');
  assert.equal(await name({ voices: LIST, prefer: 'fr-FR' }), 'Samantha');
  assert.equal(await name({ voices: [...LIST, v('voice.enhanced.en-GB.Kate', 2, 'en-GB')] }), 'Kate');
  assert.equal(await name({ voices: [...LIST, v('voice.enhanced.en-GB.Kate', 2, 'en-GB'), v('voice.premium.en-ZA.Zoe', 3, 'en-ZA')] }), 'Zoe');
  assert.equal(await bestVoice({ voices: LIST.filter((x) => x.lang === 'fr-FR') }), null);
  assert.deepEqual(rankVoices(LIST).map((x) => x.name), ['Samantha', 'Daniel', 'Moira', 'Karen']);
});

test('words in Hindi letters get a Hindi voice, and only these', async () => {
  const hindi = [v('voice.compact.hi-IN.Lekha', 1, 'hi-IN'), v('voice.premium.hil-PH.Other', 3, 'hil-PH')];
  assert.equal(await bestVoice({ voices: [...LIST, ...hindi], lang: 'hi' }), 'com.apple.voice.compact.hi-IN.Lekha');
  assert.equal(await bestVoice({ voices: [...LIST, ...hindi] }), 'com.apple.voice.compact.en-US.Samantha');
  assert.equal(await bestVoice({ voices: LIST, lang: 'hi' }), null);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'speech-'));
  try {
    for (const [has, want] of [[true, ['en', 'hi', 'en']], [false, ['en', 'en', 'en']]]) { // without a Hindi voice the normal one tries it
      const bin = path.join(dir, `helper-${has}`), seen = path.join(dir, `seen-${has}`);
      fs.writeFileSync(bin, `#!/bin/bash
case "$1" in
  info) echo '{"voices":[{"id":"voice-en","name":"A","lang":"en-US","quality":1}${has ? ',{"id":"voice-hi","name":"B","lang":"hi-IN","quality":1}' : ''}]}' ;;
  tts) echo '{"type":"ready"}'; n=0; while read -r line; do case "$line" in *'"say"'*) n=$((n+1)); echo "$line" >> '${seen}'; echo "{\\"type\\":\\"done\\",\\"id\\":\\"s$n\\"}" ;; *quit*) exit 0 ;; esac; done ;;
esac
`, { mode: 0o755 });
      const apple = createAppleSpeech({ binPath: bin });
      for (const words of ['Hello.', 'हम फिल्म बनाते हैं।', 'Hum film banate hain.']) await apple.tts.synth(words);
      await apple.close();
      assert.deepEqual(fs.readFileSync(seen, 'utf8').trim().split('\n').map((x) => JSON.parse(x).voice.slice(6)), want);
    }
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('a missing helper says what to do', async () => {
  const apple = createAppleSpeech({ binPath: '/nowhere/meetspeech' });
  await assert.rejects(apple.tts.synth('Hello.', { voice: 'x' }), /meet-setup/);
  assert.match(await apple.whyNoTranscriber(), /Set up the call assistant again/);
  assert.throws(() => apple.stt(), /meet-setup/);
  await apple.close();
});

test('a Mac without the transcriber says so, and the voice still works', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'speech-'));
  try {
    const bin = path.join(dir, 'helper');
    fs.writeFileSync(bin, `#!/bin/bash
case "$1" in
  info) echo '{"type":"info","transcriber":false,"why":"The transcriber needs macOS 26 or newer.","prefer":"en-GB","voices":[{"id":"com.apple.voice.compact.en-GB.Daniel","name":"Daniel","lang":"en-GB","quality":1}]}' ;;
  stt) echo '{"type":"error","where":"missing","msg":"The transcriber needs macOS 26 or newer."}'; exit 3 ;;
  tts) echo '{"type":"ready"}'; while read -r line; do case "$line" in *say*) echo '{"type":"audio","id":"s1","b64":"AQACAA=="}'; echo '{"type":"done","id":"s1"}' ;; *quit*) exit 0 ;; esac; done ;;
esac
`, { mode: 0o755 });
    const apple = createAppleSpeech({ binPath: bin });
    assert.equal(await apple.whyNoTranscriber(), 'The transcriber needs macOS 26 or newer.');
    const said = await new Promise((r) => apple.stt().on('missing', (e) => r(e.msg)));
    assert.equal(said, 'The transcriber needs macOS 26 or newer.');
    assert.deepEqual([...(await apple.tts.synth('Hello.'))], [1, 2]);
    await apple.close();
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('the real voice makes sentences, stops at once and goes on', real, async () => {
  const apple = createAppleSpeech();
  const { tts } = apple;
  try {
    await tts.warm();
    const pcm = await tts.synth('Hello, I am the assistant.');
    assert.equal(tts.sampleRate, 22050);
    assert.ok(pcm.length > 11025 && rms(pcm) > 0.01, `${pcm.length} samples`);
    const three = await Promise.all(['One.', 'Two.', 'Three.'].map((s) => tts.synth(s)));
    assert.ok(three.every((p) => p.length > 1000 && !p.stopped));

    const long = tts.synth('This is a long answer that keeps going, so the test can see how quickly it stops. '.repeat(3));
    const waiting = tts.synth('This sentence is never made.');
    await until(() => tts.pid, 1000);
    await sleep(20);
    const t = performance.now();
    tts.stop();
    const [a, b] = await Promise.all([long, waiting]);
    assert.ok(performance.now() - t < 500 && a.stopped && b.stopped && b.length === 0);
    assert.ok((await tts.synth('Okay.')).length > 1000);
    assert.equal((await tts.synth('')).length, 0);
    await assert.rejects(tts.synth('Hello.', { voice: 'com.apple.voice.compact.xx.Nobody' }), (e) => !/Hello/.test(e.message));
  } finally {
    const { pid } = tts;
    await apple.close();
    assert.ok(!pid || (await until(() => !alive(pid), 2000)));
  }
});

test('a stop before the voice has started counts too', real, async () => {
  const apple = createAppleSpeech();
  const p = apple.tts.synth('This is never made.');
  apple.tts.stop();
  assert.equal((await p).stopped, true);
  await apple.close();
});

test('the helper knows only English voices', real, async () => {
  const i = await info();
  assert.ok(i.voices.length > 0 && i.voices.every((x) => /^en/i.test(x.lang)));
  assert.equal(typeof i.transcriber, 'boolean');
  assert.ok(i.transcriber || i.why);
});

test('the real transcriber hears the real voice, where macOS has one', real, async (t) => {
  const apple = createAppleSpeech();
  try {
    const why = await apple.whyNoTranscriber();
    if (why) return t.skip(why);
    const said = await apple.tts.synth('The blue lamp stands on the table.');
    const pcm = new Int16Array(Math.floor(said.length * 16000 / 22050) + 16000); // to 16 kHz, and one second of silence
    for (let i = 0; i < pcm.length - 16000; i++) pcm[i] = said[Math.floor(i * 22050 / 16000)];
    const s = apple.stt({ locale: 'fr-FR' }); // it is never French: without that one it takes an English one
    let heard = null;
    s.on('ready', (e) => { heard = e.locale; });
    const finals = [];
    s.on('final', (e) => finals.push(e.text));
    for (let i = 0; i < pcm.length; i += 1600) { s.write(pcm.subarray(i, i + 1600)); await sleep(20); }
    await s.close({ timeoutMs: 10000 });
    assert.match(finals.join(' '), /lamp|table/i);
    assert.match(heard, /^en/);
    assert.ok(!alive(s.pid));
  } finally { await apple.close(); }
});

test('no helper stays when Node is gone', real, async () => {
  for (const how of ['exit', 'SIGKILL']) {
    const script = `import { createAppleSpeech } from ${JSON.stringify(new URL('../src/apple.mjs', import.meta.url).href)};
      const a = createAppleSpeech(); await a.tts.synth('Hi.'); console.log(a.tts.pid);
      ${how === 'exit' ? 'process.exit(0);' : 'setInterval(() => {}, 1000);'}`;
    const ch = spawn(process.execPath, ['--input-type=module', '-e', script], { stdio: ['ignore', 'pipe', 'inherit'] });
    let out = '';
    const gone = new Promise((r) => ch.once('exit', r));
    ch.stdout.on('data', (d) => { out += d; });
    const pid = Number(await until(() => /^\d+\n/.test(out) && out.trim(), 20000));
    assert.ok(pid);
    if (how === 'SIGKILL') ch.kill('SIGKILL');
    await gone;
    assert.ok(await until(() => !alive(pid), 3000), how);
  }
});
