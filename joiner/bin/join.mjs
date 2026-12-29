#!/usr/bin/env node
// Joins one Google Meet call, hears it and plays the voice. Python starts it, tells it everything over stdin
// and gets everything over stdout (src/wire.mjs). Nobody starts it by hand, and it takes no arguments.
//
//   starting -> joining -> waiting (somebody has to let it in) -> in_call -> left, or failed with a reason
//
// It goes quiet at once and leaves the call within 5 s when Python is gone (stdin closed) or on SIGTERM.
import { spawn } from 'node:child_process';
import { createWire, WHY } from '../src/wire.mjs';
import { startWatch } from '../src/watch.mjs';

const LEAVE_MS = 4500;       // after this it ends, whatever still hangs
const GO_MS = 30_000;        // Python has to say "go" in this time
const LOOK_MS = 2000;        // how often it looks at the number of people and at its microphone

// ---------- the log ----------
// stderr holds no word of a call, no name and no link. So only words of this program and numbers go there.
const log = (...a) => { try { process.stderr.write(`[joiner] ${a.map((x) => String(x).slice(0, 60)).join(' ')}\n`); } catch { /* nobody reads it */ } };
process.stderr.on('error', () => {});
// Other parts and libraries may print things that do not belong into the log, and stdout is only for Python.
for (const k of ['log', 'info', 'warn', 'error', 'debug', 'trace', 'dir', 'table']) console[k] = () => {};
const codeOf = (e) => (e && WHY.includes(e.code) ? e.code : 'error');
const nameOf = (e) => String((e && (e.code || e.name)) || 'error').slice(0, 40);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const within = (p, ms) => Promise.race([Promise.resolve(p).catch(() => {}), sleep(ms)]);

let call = null, page = null, context = null, apple = null, meet = null, started = false, leaving = null, inCall = false;
const early = [];                      // orders that came before the call was ready
const stopJoining = new AbortController();
const watch = startWatch();            // ends all of this when it hangs
const timers = [];

const state = (s, why) => { log('state', s, why || ''); wire.send(why ? { t: 'state', state: s, why } : { t: 'state', state: s }); };

function exit(code) {
  watch.stop();
  // The handlers that end Chrome and the voice.
  try { process.emit('exit', code); } catch { /* we end anyway */ }
  // The model that hears the end of a sentence crashes when a program ends in the normal way, and macOS would write
  // a crash report for every call. So this program turns into a tiny one that only gives the exit code.
  const f = code ? '/usr/bin/false' : '/usr/bin/true';
  try { process.execve(f, [f], {}); } catch { /* an older Node */ }
  process.reallyExit(code);
}

/** Quiet now, then out of the call, then the end. Only the first reason counts. */
function leave(why, { crashed = false } = {}) {
  if (leaving) return leaving;
  leaving = (async () => {
    setTimeout(() => { log('it took too long, ends now'); exit(1); }, LEAVE_MS);
    for (const t of timers) clearInterval(t);
    try { call?.hush(); } catch (e) { log('hush failed', nameOf(e)); }
    stopJoining.abort();
    if (page && meet) await within(meet.leaveMeet(page), 2000);
    if (call) await within(call.finish(), 700);
    const failed = crashed || (!inCall && why !== 'asked');
    state(failed ? 'failed' : 'left', why);
    if (context) await within(context.close(), 1200);
    if (apple) await within(apple.close(), 500);
    for (let i = 0; i < 10 && !wire.closed && (wire.waiting || process.stdout.writableLength); i++) await sleep(30);
    exit(failed ? 1 : 0);
  })();
  return leaving;
}

const wire = createWire({
  input: process.stdin, output: process.stdout,
  onMessage(m) {
    if (m.t === 'go') { started = true; run(m).catch((e) => { log('failed', nameOf(e)); leave(codeOf(e), { crashed: !inCall }); }); return; }
    if (m.t === 'leave') { leave(m.why); return; }
    if (call) call.command(m); else if (early.length < 50) early.push(m);
  },
  onClose() { log('Python is gone'); leave('closed'); },
});
for (const s of ['SIGTERM', 'SIGINT', 'SIGHUP']) process.on(s, () => leave('asked'));
process.on('uncaughtException', (e) => { log('unexpected', nameOf(e)); leave('error', { crashed: true }); });
process.on('unhandledRejection', (e) => { log('unexpected', nameOf(e)); }); // a lost promise is no reason to leave a call
setTimeout(() => { if (!started) { log('no order came'); leave('error'); } }, GO_MS).unref();

async function run(go) {
  state('starting');
  meet = await import('../src/meet.mjs');
  // With BRAIN_NO_SEND=1 (tests) the real Meet is never opened.
  if (!go.test && process.env.BRAIN_NO_SEND === '1') throw meet.problem('link', 'Only the pretend Meet page may be opened now');
  const link = meet.checkLink(go.link, { test: go.test });
  const [{ createCall }, { createListener }, { createAppleSpeech }, { launchBrowser }] = await Promise.all([
    import('../src/call.mjs'), import('../src/listen.mjs'), import('../src/apple.mjs'), import('../src/browser.mjs'),
  ]);
  if (leaving) return;

  // Without a voice it could not say what it is. Then it does not join at all.
  apple = createAppleSpeech({ binPath: go.helper });
  try { await apple.tts.warm(go.voice); } catch (e) { log('no voice', nameOf(e)); throw meet.problem('voice', 'The voice of this Mac does not work'); }
  if (leaving) return;
  call = createCall({
    go, apple, log, send: (m) => wire.send(m),
    makeListener: (on) => createListener({ ...on, modelsDir: go.models }),
    micOn: () => meet.ensureMicOn(page),
  });
  const browser = await launchBrowser({
    profileDir: go.profile, headless: go.test, mute: true, test: go.test, botConfig: { tile: go.tile },
    onAudio: (b64) => call.onAudio(b64), onEvent: (e) => call.onEvent(e),
  });
  ({ context, page } = browser);
  if (leaving) { await within(context.close(), 1200); return; }
  // The Mac must not fall asleep in the middle of a call. This ends together with this program.
  if (!go.test) spawn('/usr/bin/caffeinate', ['-i', '-w', String(process.pid)], { stdio: 'ignore' }).on('error', () => {}).unref();

  call.attach(page);
  for (const m of early.splice(0)) call.command(m);
  call.ended.then((why) => leave(why, { crashed: why === 'voice' }));

  state('joining');
  await meet.joinMeet(page, link, {
    name: go.tile.title || 'AI assistant', test: go.test, signal: stopJoining.signal,
    onStatus: (s) => { if (s === 'waiting' && !leaving) state('waiting'); },
  });
  if (leaving) return;
  inCall = true;
  watch.ready();
  call.refresh();
  state('in_call');

  meet.watchCall(page, { aloneMinutes: go.alone_minutes, maxMinutes: go.max_minutes, pollMs: go.test ? 700 : 4000 })
    .then((why) => leave(why), (e) => { log('the watch ended', nameOf(e)); leave('closed'); });
  page.once('close', () => leave('closed'));
  meet.enableCaptions(page).then(async (on) => {
    if (leaving) return;
    call.captionsOn(on);
    if (on && go.hears !== 'en-US') log(await meet.captionLanguage(page, go.hears) ? 'caption language picked' : 'caption language not found');
  }).catch((e) => log('captions failed', nameOf(e)));

  await meet.ensureMicOn(page).catch(() => {});
  let people = null, looking = false;
  const look = async () => {
    if (looking || leaving || page.isClosed()) return;
    looking = true;
    try {
      people = await meet.peopleCount(page);
      const off = await meet.micIsOff(page);
      if (leaving) return;
      call.setPeople(people);
      if (off) call.micIsOff();
    } catch (e) { log('looking failed', nameOf(e)); } finally { looking = false; }
  };
  await look();
  timers.push(setInterval(look, go.test ? 500 : LOOK_MS));

  // The opening words are for somebody. So it waits until another person is there.
  // When Meet shows no number of people, it waits a little and then speaks.
  const since = Date.now();
  while (!leaving && !(people > 1) && !(people === null && Date.now() - since > 5000)) await sleep(250);
  await sleep(1500);
  if (!leaving) call.begin();
}
