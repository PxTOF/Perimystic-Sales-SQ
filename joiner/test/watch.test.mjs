// The look from outside: a program that hangs, or whose app is gone, is ended together with everything that it started.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn, execFileSync } from 'node:child_process';

const WATCH = new URL('../src/watch.mjs', import.meta.url).href;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };
const until = async (f, ms) => { const end = Date.now() + ms; while (!f()) { if (Date.now() > end) return false; await sleep(30); } return true; };

/** A small program with a child of its own. `after` is what it does once the child runs. */
function start(after, options = '{ hangMs: 600, loadMs: 600, orphanMs: 600, lookMs: 100 }', cmd = null) {
  const code = `import { startWatch } from ${JSON.stringify(WATCH)}; import { spawn } from 'node:child_process';
    const kid = spawn('/bin/sleep', ['60'], { stdio: 'ignore', detached: true }); const watch = startWatch(${options}); watch.ready();
    process.stdout.write(process.pid + ' ' + kid.pid + '\\n'); setInterval(() => {}, 1000); setTimeout(() => { ${after} }, 300);`;
  const run = cmd ? spawn('/bin/sh', ['-c', cmd], { stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, NODE: process.execPath, CODE: code } }) : spawn(process.execPath, ['--input-type=module', '-e', code], { stdio: ['ignore', 'pipe', 'pipe'] });
  const p = { run, out: '', err: '', sig: undefined };
  run.stdout.on('data', (d) => { p.out += d; }); run.stderr.on('data', (d) => { p.err += d; }); run.once('exit', (code_, sig) => { p.code = code_; p.sig = sig; p.at = Date.now(); });
  p.pids = async () => { assert.ok(await until(() => /\d+ \d+\n/.test(p.out), 8000), p.err); return p.out.trim().split(' ').map(Number); };
  return p;
}
const clean = (...pids) => { for (const pid of pids) { try { process.kill(pid, 'SIGKILL'); } catch { /* it is gone */ } } };

test('a program that hangs is ended, and so is everything that it started', async () => {
  const p = start('for (;;) {}'); const [pid, kid] = await p.pids();
  try {
    assert.ok(alive(kid)); assert.ok(await until(() => p.sig !== undefined, 6000), 'it still runs');
    assert.equal(p.sig, 'SIGKILL'); assert.match(p.err, /it hangs/); assert.ok(await until(() => !alive(kid), 1000), 'its child still runs');
  } finally { clean(pid, kid); }
});
test('a program that works is left alone, and one that is done ends as always', async () => {
  const p = start(''); const [pid, kid] = await p.pids();
  try { await sleep(2000); assert.ok(alive(pid) && alive(kid)); } finally { clean(pid, kid); }
  const q = start("watch.stop(); process.kill(kid.pid); process.exit(3);"); const [a, b] = await q.pids();
  try { assert.ok(await until(() => q.sig !== undefined, 4000)); assert.deepEqual([q.code, q.sig], [3, null]); } finally { clean(a, b); }
});
test('the app is gone: it does not stay in the call', async () => {
  const p = start('', undefined, '"$NODE" --input-type=module -e "$CODE" & sleep 1'); const [pid, kid] = await p.pids();
  try { assert.ok(alive(pid)); assert.ok(await until(() => !alive(pid) && !alive(kid), 8000), 'it still runs'); } finally { clean(pid, kid); }
});
test('nothing of these tests is left', () => { assert.doesNotMatch(String(execFileSync('/bin/ps', ['-axo', 'command='])), /hangMs: 600/); });
