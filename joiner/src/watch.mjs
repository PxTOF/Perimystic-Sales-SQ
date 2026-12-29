// A second look from outside. When this program hangs, no button works any more and it would stay in the call.
// So a small thread of its own looks for a sign of life. When none comes for about 4 seconds, or when the app that
// started this is gone and the normal way out did not work, it ends Chrome and this program at once.
//
//   const watch = startWatch(); ... watch.ready(); ... watch.stop();
//   ready()  the parts are loaded, so from now on it has to be quick. Before that it may take 20 seconds
//   stop()   the program ends by itself now
//
// It counts looks and not the time of day, so a Mac that slept is no reason to end.
import { Worker, isMainThread, workerData } from 'node:worker_threads';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';

const BEAT = 0, LIMIT = 1, DONE = 2, NAP = 3;

export function startWatch({ hangMs = 4000, loadMs = 20_000, orphanMs = 9000, lookMs = 500 } = {}) {
  const signs = new Int32Array(new SharedArrayBuffer(16));
  signs[LIMIT] = Math.ceil(loadMs / lookMs);
  const beat = setInterval(() => Atomics.add(signs, BEAT, 1), Math.max(20, lookMs / 3));
  beat.unref();
  const worker = new Worker(new URL(import.meta.url), { execArgv: [], workerData: { signs, lookMs, orphans: Math.ceil(orphanMs / lookMs), parent: process.ppid } });
  worker.on('error', () => {}); // without it the program still works
  worker.unref();
  return {
    ready() { Atomics.store(signs, LIMIT, Math.ceil(hangMs / lookMs)); },
    stop() { Atomics.store(signs, DONE, 1); clearInterval(beat); },
  };
}

/** Every process that came out of this one, the youngest last. */
function family(root) {
  const rows = String(execFileSync('/bin/ps', ['-axo', 'pid=,ppid='], { timeout: 3000 })).split('\n').map((l) => l.trim().split(/\s+/).map(Number));
  const out = [];
  for (const queue = [root]; queue.length;) {
    const at = queue.shift();
    for (const [pid, ppid] of rows) if (ppid === at && pid > 1 && !out.includes(pid)) { out.push(pid); queue.push(pid); }
  }
  return out;
}

function endAll(why) {
  try { fs.writeSync(2, `[joiner] ${why}, ends now\n`); } catch { /* nobody reads it */ }
  let some = [];
  try { some = family(process.pid); } catch { /* then only this program ends, and Chrome closes when its line is gone */ }
  for (const pid of some) { try { process.kill(pid, 'SIGKILL'); } catch { /* it is gone */ } }
  process.kill(process.pid, 'SIGKILL');
}

if (!isMainThread && workerData?.signs) {
  const { signs, lookMs, orphans, parent } = workerData;
  let last = -1, still = 0, alone = 0;
  while (!Atomics.load(signs, DONE)) {
    Atomics.wait(signs, NAP, 0, lookMs);
    if (Atomics.load(signs, DONE)) break;
    const now = Atomics.load(signs, BEAT);
    still = now === last ? still + 1 : 0;
    last = now;
    alone = process.ppid === parent ? 0 : alone + 1;
    if (still >= Atomics.load(signs, LIMIT)) endAll('it hangs');
    if (alone >= orphans) endAll('the app is gone');
  }
}
