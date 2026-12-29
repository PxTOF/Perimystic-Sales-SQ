// The line between Python and this program.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PassThrough, Writable } from 'node:stream';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createWire, parse, format, isFromWire, MAX_LINE } from '../src/wire.mjs';

const GO = { t: 'go', link: 'https://meet.google.com/abc-defg-hij', test: false, intro: 'Hello, I am an AI.', ack: 'Yes?', tile: { title: 'AI', line: 'x' }, talks: 'asked', voice: 'auto', hears: 'en-US', max_minutes: 90, alone_minutes: 3, profile: '/p', models: '/m', helper: '/h' };
const line = (o) => JSON.stringify(o) + '\n';
const tick = () => new Promise((r) => setImmediate(r));
function setup() {
  const input = new PassThrough(), output = new PassThrough(), got = [], out = [];
  let closes = 0;
  output.on('data', (d) => out.push(...String(d).split('\n').filter(Boolean).map((l) => JSON.parse(l))));
  const wire = createWire({ input, output, onMessage: (m) => got.push(m), onClose: () => { closes++; } });
  return { input, output, got, out, wire, get closes() { return closes; } };
}

test('every message of the contract is read; unknown fields are dropped; it is frozen and marked', () => {
  for (const m of [GO, { t: 'say', id: 'a1', text: 'Hello.', turn: null }, { t: 'say', id: 'a1', text: 'Hello.', turn: 't1' }, { t: 'silent', turn: 't1' }, { t: 'quiet' }, { t: 'mute', on: true }, { t: 'talks', talks: 'never' }, { t: 'tile', line: '' }, { t: 'leave', why: 'asked' }]) {
    const p = parse(JSON.stringify({ ...m, secret: 'x' }));
    assert.deepEqual(p, m); assert.ok(Object.isFrozen(p) && isFromWire(p));
  }
  assert.ok(!isFromWire({ ...GO }) && !isFromWire(null) && !isFromWire('x'), 'only parse makes one');
  assert.deepEqual([parse(line({ ...GO, max_minutes: undefined })).max_minutes, parse(line({ ...GO, test: undefined })).test, parse(line({ ...GO, hears: undefined })).hears, parse(line({ ...GO, hears: 'hi-IN' })).hears], [120, false, 'en-US', 'hi-IN']);
});
test('wrong sizes and types are not read', () => {
  const bad = [null, 5, 'x', [], {}, { t: 'x' }, { t: 'constructor' }, { t: '__proto__' }, { t: 'say', id: 'a', text: 5 }, { t: 'say', id: 'a', text: '   ' }, { t: 'say', id: 'a', text: 'x'.repeat(4001) },
    { t: 'say', id: 'a b', text: 'x' }, { t: 'say', id: 5, text: 'x' }, { t: 'say', id: 'x'.repeat(65), text: 'x' }, { t: 'say', id: 'a', text: 'x', turn: 7 }, { t: 'say', text: 'x' },
    { t: 'mute', on: 'true' }, { t: 'mute' }, { t: 'talks', talks: 'always' }, { t: 'silent' }, { ...GO, intro: '' }, { ...GO, intro: undefined }, { ...GO, talks: 'x' }, { ...GO, test: 1 }, { ...GO, hears: 'xx' }, { ...GO, hears: 5 },
    { ...GO, max_minutes: -1 }, { ...GO, max_minutes: '90' }, { ...GO, profile: 'p' }, { ...GO, helper: '/x\0y' }, { ...GO, tile: 'x' }];
  for (const b of bad) assert.equal(parse(JSON.stringify(b)), null, JSON.stringify(b).slice(0, 80));
  assert.equal(parse('{"t":"quiet"'), null); assert.equal(parse('x'.repeat(MAX_LINE + 1)), null);
  assert.equal(parse('{"t":"leave","why":"whatever it wants"}').why, 'asked');
  assert.equal(parse('{"t":"say","id":"a","text":"one\\u0000two\\nthree"}').text, 'one two three');
});
test('first go, only one go, and lines that come in pieces', async () => {
  const x = setup();
  x.input.write(line({ t: 'say', id: 'early', text: 'x' }));
  const all = Buffer.from(line({ ...GO, intro: 'Grüezi, I am an AI. \u{1F600}' }) + line(GO) + line({ t: 'quiet' }) + '{"t":"mute",');
  for (const b of all) x.input.write(Buffer.from([b])); // also cuts letters in two
  await tick(); x.input.write('"on":false}\r\n\n\nrubbish\n'); await tick();
  assert.deepEqual(x.got.map((m) => m.t), ['go', 'quiet', 'mute']); assert.equal(x.got[0].intro, 'Grüezi, I am an AI. \u{1F600}');
});
test('a line without an end does not fill the memory, and the next one works', async () => {
  const x = setup(); x.input.write(line(GO));
  for (let i = 0; i < 50; i++) x.input.write('y'.repeat(4000));
  x.input.write('\n' + line({ t: 'quiet' })); await tick();
  assert.deepEqual(x.got.map((m) => m.t), ['go', 'quiet']);
});
test('stdin ends, breaks, or nobody reads stdout: told once, and nothing is read after it', async () => {
  for (const how of ['end', 'destroy', 'output']) {
    const x = setup(); x.input.write(line(GO)); await tick();
    if (how === 'end') x.input.end('{"t":"quiet"}'); else if (how === 'destroy') x.input.destroy(new Error('broken')); else x.output.destroy(new Error('EPIPE'));
    await tick(); await tick(); await tick();
    assert.equal(x.closes, 1, how); assert.deepEqual(x.got.map((m) => m.t), ['go'], 'half a line does not count');
    assert.equal(x.wire.send({ t: 'people', n: 2 }), true);
  }
});
test('what goes out keeps to the contract', async () => {
  const x = setup();
  for (const m of [{ t: 'state', state: 'starting' }, { t: 'state', state: 'left', why: 'alone' }, { t: 'line', id: 'l1', who: 'Alex', text: 'Hello.' }, { t: 'turn', id: 't1', who: 'Alex', text: 'Hello?', lines: ['l1'], woken: false, people: 2 },
    { t: 'spoken', id: 'intro', whole: true }, { t: 'talk', state: 'listening' }, { t: 'people', n: 3 }, { t: 'problem', code: 'mic_off' }]) { assert.ok(x.wire.send(m)); await tick(); assert.deepEqual(x.out.at(-1), m); }
  const n = x.out.length;
  for (const m of [{ t: 'nothing' }, { t: 'state', state: 'x' }, { t: 'spoken', id: 'a' }, { t: 'problem', code: 'x' }, { t: 'people', n: null }, null]) assert.ok(!x.wire.send(m));
  await tick(); assert.equal(x.out.length, n);
  assert.equal(JSON.parse(format({ t: 'state', state: 'failed', why: 'strange' })).why, 'error');
  assert.ok(format({ t: 'line', id: 'l1', who: 'A'.repeat(500), text: '"'.repeat(9000) }).length <= MAX_LINE);
  assert.equal(JSON.parse(format({ t: 'line', id: 'l1', who: 'A\nB', text: 'x\u2028y' })).who, 'A B');
});
test('a Python that does not read: messages wait, only the newest talk and people are kept, memory has an end', async () => {
  const go = []; let release;
  const output = new Writable({ highWaterMark: 1, write(c, e, cb) { go.push(String(c)); release = cb; } });
  const wire = createWire({ input: new PassThrough(), output });
  wire.send({ t: 'state', state: 'in_call' });
  for (let i = 0; i < 100; i++) { wire.send({ t: 'people', n: i }); wire.send({ t: 'talk', state: i % 2 ? 'sleeping' : 'listening' }); }
  wire.send({ t: 'line', id: 'l1', who: 'Alex', text: 'x' }); assert.equal(wire.waiting, 3);
  for (let i = 0; i < 9000; i++) wire.send({ t: 'line', id: `m${i}`, who: 'Alex', text: 'x' });
  assert.equal(wire.waiting, 5000); assert.ok(wire.dropped > 0);
  for (let i = 0; i < 6000 && release; i++) { const r = release; release = null; r(); await tick(); }
  assert.equal(wire.waiting, 0); assert.match(go.at(-1), /m8999/);
});
test('a real pipe that nobody reads does not hold the program up', async () => {
  const wireFile = fileURLToPath(new URL('../src/wire.mjs', import.meta.url));
  const child = spawn(process.execPath, ['--input-type=module', '-e', `
    import { createWire } from ${JSON.stringify(wireFile)};
    const w = createWire({ input: process.stdin, output: process.stdout, onClose: () => process.exit(0) });
    let late = 0, last = Date.now(), n = 0;
    const t = setInterval(() => { late = Math.max(late, Date.now() - last - 10); last = Date.now(); for (let i = 0; i < 40; i++) w.send({ t: 'line', id: 'l' + i, who: 'Alex', text: 'x'.repeat(3000) });
      if (++n === 50) { clearInterval(t); process.stderr.write(JSON.stringify({ late, waiting: w.waiting })); } }, 10);`], { stdio: ['pipe', 'pipe', 'pipe'] });
  // stdout is never read here.
  const res = await new Promise((ok, no) => { const to = setTimeout(() => no(new Error('it hangs')), 15000); child.stderr.once('data', (d) => { clearTimeout(to); ok(JSON.parse(String(d))); }); });
  assert.ok(res.waiting > 1000 && res.late < 1000, JSON.stringify(res));
  const code = new Promise((r) => child.once('exit', r)); child.stdin.end(); assert.equal(await code, 0);
});
