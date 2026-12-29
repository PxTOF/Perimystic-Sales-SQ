// One call. It ties the parts together:
//
//   sound of the call --> listener --> talk <-- caption tracker <-- captions of the page
//                                       |
//                        words of Python (wire) --> voice of this Mac --> sound into the call
//
// It keeps no file and writes no word of the call into the log. The words go to Python and nowhere else.
import { b64ToInt16, float32ToB64, resampleTo48k } from './audio.mjs';
import { createCaptionTracker } from './captions.mjs';
import { createTalk, NOBODY, WORDS } from './talk.mjs';
import { isFromWire } from './wire.mjs';

const CAPTIONS_LOST_MS = 12_000; // this much speech without one caption means that the captions are gone
const VOICE_TRIES = 3;           // so many times in a row without sound, and nobody can be told what this is: leave
const LAST_NUMBER_MS = 10_000;   // one missed look at the number of people is no news
const OWN_ECHO_MS = 4000;        // its own captions can come this late
const NAMESAKE = 'Guest (You)';  // Meet calls the assistant "You". A guest can have this name too
const errName = (e) => String((e && (e.code || e.name)) || 'error').slice(0, 40); // never the message: it can hold words or the link

/** Cuts a text into sentences, so the first one can be heard soon. No letter is changed. */
export function sentences(text) {
  const out = [];
  for (const s of String(text).split(/(?<=[.!?])\s+/)) {
    if (!s) continue;
    if (out.length && (!/[\p{L}\p{N}]/u.test(s) || s.length < 12 || out[out.length - 1].length < 12)) out[out.length - 1] += ' ' + s;
    else out.push(s);
  }
  return out.filter((s) => /[\p{L}\p{N}]/u.test(s));
}

/** The voices of the Mac read "AI" like "eye", so nobody hears what it is. With the dots they say both letters. The words stay the same. */
export const spelled = (text) => String(text).replace(/\bAI\b\.?/g, 'A.I.');

/**
 * The voice. It speaks one field of one message that came over the wire, and nothing else.
 *   say(msg, field, done, from)   done(whole, why) is called once. why: 'voice' (no sound was made), 'lost' (the page did not play it)
 *                                 from: how many sentences at the start were heard already, so it goes on after them
 *   clear()                       silent now, also in the middle of a word. done is not called for what was cut.
 *                                 It gives back how many sentences from the start were heard whole
 */
export function createMouth({ tts, voice = 'auto', inPage, log = () => {}, synthMs = 20_000, slackMs = 4000, setTimer = setTimeout, clearTimer = clearTimeout }) {
  const FIELDS = { go: ['intro', 'ack'], say: ['text'] };
  let gen = 0, job = null, seq = 0;

  function end(j, whole, why) {
    if (job !== j) return;
    job = null;
    clearTimer(j.timer);
    if (!whole) stopSound();
    j.done(whole, why);
  }
  function stopSound() {
    gen++;
    try { tts.stop(); } catch { /* the voice is gone, so it is silent */ }
    // A piece that is still on its way to the page is older than this number and is not played any more.
    inPage((g) => { window.__joinerStop = Math.max(window.__joinerStop || 0, g); window.__meetbot.clear(); }, gen);
  }
  function check(j) { if (j.sent && !j.ids.size) end(j, true); }

  async function speak(j, g) {
    for (const part of j.parts) {
      let pcm, late;
      try {
        pcm = await Promise.race([tts.synth(spelled(part), { voice }), new Promise((_, no) => { late = setTimer(() => no(new Error('late')), synthMs); })]);
      } catch (e) {
        if (job !== j || g !== gen) return;
        log('no voice', errName(e));
        return end(j, false, 'voice');
      } finally { clearTimer(late); }
      if (job !== j || g !== gen) return;
      if (!pcm || pcm.stopped || !pcm.length) return end(j, false, 'voice');
      const f = resampleTo48k(pcm, tts.sampleRate);
      const id = `p${++seq}`;
      j.ids.add(id);
      const r = await inPage(([b64, uid, n]) => ((window.__joinerStop || 0) > n ? null : window.__meetbot.enqueue(b64, uid)), [float32ToB64(f), id, g]);
      if (job !== j || g !== gen) return;
      if (!r || r.muted) return end(j, false, 'lost');
      // If the page never says that the sound is over, nobody knows if it was heard.
      clearTimer(j.timer);
      j.timer = setTimer(() => end(j, false, 'lost'), Math.max(r.queuedMs || 0, (f.length / 48) | 0) + slackMs);
    }
    j.sent = true;
    check(j);
  }

  return {
    say(msg, field, done, from = 0) {
      if (job) clear();
      const j = { done, ids: new Set(), sent: false, timer: null, parts: [], heard: 0 };
      // The only door to the voice: a message that wire.mjs made out of a line of Python.
      if (isFromWire(msg) && FIELDS[msg.t]?.includes(field)) j.parts = sentences(msg[field]);
      if (from > 0 && from < j.parts.length) { j.heard = from; j.parts = j.parts.slice(from); }
      job = j;
      if (!j.parts.length) { queueMicrotask(() => end(j, false, 'nothing')); return; }
      speak(j, gen).catch((e) => { log('voice failed', errName(e)); end(j, false, 'voice'); });
    },
    clear,
    duck(on) { inPage((v) => window.__meetbot.duck(v), !!on); },
    played(id, stopped) {
      const j = job;
      if (!j || !j.ids.has(id)) return;
      if (stopped) return end(j, false, 'lost');
      j.ids.delete(id);
      j.heard++;
      check(j);
    },
    get busy() { return !!job; },
  };
  function clear() {
    const j = job;
    job = null;
    if (j) clearTimer(j.timer);
    stopSound();
    return j ? j.heard : 0;
  }
}

/** Was this caption its own voice? `spoken` are the last texts that it said. The captions can have some words wrong. */
export function soundsLike(caption, spoken) {
  const words = (t) => String(t).toLowerCase().replace(/[’`]/g, "'").replace(/[^\p{L}\p{N}'\s]/gu, ' ').split(/\s+/).filter(Boolean).slice(-200);
  const pairs = (w) => w.slice(1).map((x, i) => `${w[i]} ${x}`);
  const got = words(caption);
  if (!got.length) return true;
  const all = spoken.map(words);
  if (got.length < 3) return all.some((w) => ` ${w.join(' ')} `.includes(` ${got.join(' ')} `));
  const known = new Set(all.flatMap(pairs)), mine = pairs(got);
  const share = mine.filter((p) => known.has(p)).length / mine.length;
  // "I do not want this" is close to its own first words. So a no needs more to count as its own voice.
  return share >= (WORDS.objects.test(caption) ? (got.length > 8 ? 0.65 : 0.8) : 0.5);
}

/**
 * go          the first message of Python
 * apple       { tts, stt } of apple.mjs
 * makeListener(handlers) -> { push, close }
 * send        sends a message to Python
 * micOn       async, turns the microphone in Meet on again
 */
export function createCall({ go, apple, makeListener, send = () => {}, log = () => {}, micOn = async () => {}, times = {}, tracker: trackerOptions = {} }) {
  let page = null, finished = false, endResolve;
  const ended = new Promise((r) => { endResolve = r; });
  const stats = { audioChunks: 0, captions: 0, lines: 0 };

  const inPage = (fn, arg) => {
    if (!page) return Promise.resolve(null);
    try { return Promise.resolve(page.evaluate(fn, arg)).catch((e) => { if (!finished) log('the page did not answer', errName(e)); return null; }); } catch { return Promise.resolve(null); }
  };

  // Each problem is told once, and again only when it was gone in between.
  const problems = new Set();
  const problem = (code) => { if (!problems.has(code)) { problems.add(code); send({ t: 'problem', code }); } };
  const solved = (code) => problems.delete(code);

  // ---------- the lines ----------
  let lineNo = 0;
  const speakers = new Set();
  function addLine(who, text) {
    const id = `l${++lineNo}`;
    stats.lines++;
    send({ t: 'line', id, who: who || NOBODY, text });
    return id;
  }

  // ---------- voice and talk ----------
  let silentTries = 0, quietSince = -Infinity;
  const spoken = [];             // the last texts that it said, to know its own captions
  const mouth = createMouth({ tts: apple.tts, voice: go.voice, inPage, log, ...times.mouth });
  const talk = createTalk({
    go, ...times.talk,
    deps: {
      send, log, settle: () => tracker.flush(),
      onState: (s) => { inPage((st) => window.__meetbot.setState(st), s); },
      mouth: {
        say(msg, field, done, from) {
          spoken.push(msg[field]); if (spoken.length > 6) spoken.shift();
          mouth.say(msg, field, (whole, why) => {
            quietSince = Date.now();
            if (whole) { silentTries = 0; solved('voice'); } else if (why !== 'nothing') { silentTries++; problem('voice'); }
            done(whole, why);
            if (silentTries >= VOICE_TRIES && !talk.introWhole) endResolve('voice');
          }, from);
        },
        clear() { if (mouth.busy) quietSince = Date.now(); return mouth.clear(); }, duck: mouth.duck,
      },
    },
  });

  // ---------- captions ----------
  let backup = false, uncaptioned = 0, speechAt = 0; // backup: the transcriber of the Mac stands in for the captions
  const tracker = createCaptionTracker({
    settleMs: 700, ...trackerOptions,
    onUpdate: (u) => talk.onCaptionUpdate(u),
    onSettled: (s) => {
      if (s.self || !s.text) return;
      if (s.speaker) speakers.add(s.speaker);
      talk.onCaptionSettled({ ...s, line: addLine(s.speaker, s.text) });
      guessPeople();
    },
  });
  // Meet writes "You" at its own words. But a guest can have the name "You" too, and a no of this guest has to be heard.
  const namesakes = new Set();
  function isOwn({ blockKey, text }) {
    const key = blockKey || 'You';
    if (namesakes.has(key)) return false;
    if (soundsLike(text, spoken)) return true;
    const near = mouth.busy || Date.now() - quietSince < OWN_ECHO_MS;
    if (near && !WORDS.objects.test(text)) return true;
    namesakes.add(key); if (namesakes.size > 200) namesakes.delete(namesakes.values().next().value);
    return false;
  }
  function captionsGone() {
    if (backup) return;
    backup = true;
    log('no captions', stt ? 'the Mac writes down now' : 'and no transcriber');
    problem('captions_off');
  }
  function captionSeen() {
    uncaptioned = 0;
    if (!backup) return;
    backup = false;
    log('captions are back');
    solved('captions_off');
  }

  // ---------- the transcriber of the Mac ----------
  const finals = [];
  let stt = null;
  try {
    stt = apple.stt({ locale: go.hears === 'en-US' || !go.hears ? 'en-US' : 'en-IN' }); // it has no Hindi, and Indian English is the closest
    const gone = (e) => { if (stt) { stt = null; log('no transcriber', errName(e && e.where ? { code: e.where } : e)); } };
    stt.on('partial', (p) => { if (backup && p.text) talk.onCaptionUpdate({ speaker: NOBODY, text: p.text, added: p.text, blockKey: 'mac' }); });
    stt.on('final', (f) => {
      if (!f.text || finished) return;
      finals.push({ t: Date.now(), text: f.text }); if (finals.length > 50) finals.shift();
      if (backup) talk.onCaptionSettled({ speaker: NOBODY, text: f.text, blockKey: 'mac', line: addLine(NOBODY, f.text) });
      else talk.onTranscript({ text: f.text });
    });
    stt.on('missing', gone); stt.on('error', gone);
  } catch (e) { stt = null; log('no transcriber', errName(e)); }

  // ---------- the ear ----------
  const listener = makeListener({
    onWake: (ev) => { if (!finished) talk.onWake(ev); },
    onStop: (ev) => { if (!finished) talk.onStop(ev); },
    onSpeechStart: () => { speechAt = Date.now(); talk.onSpeechStart(); },
    onSpeechEnd: () => {
      if (speechAt) uncaptioned += Date.now() - speechAt;
      speechAt = 0;
      if (uncaptioned >= CAPTIONS_LOST_MS) captionsGone();
      talk.onSpeechEnd();
    },
    onTurnEnd: () => { Promise.resolve(talk.onTurnEnd()).catch((e) => log('turn failed', errName(e))); },
    log,
  });

  // ---------- people ----------
  let known = null, told = null, last = 0, lastAt = 0; // how many are in the call, the assistant included
  function tellPeople() {
    // When Meet shows no number, everybody who was heard counts.
    // It never guesses fewer than Meet showed before, because then the next look would sound like somebody new.
    const n = known ?? Math.max(last, 1 + Math.max(1, speakers.size));
    if (n === told) return;
    told = n;
    talk.setPeople(n);
    send({ t: 'people', n });
  }
  function guessPeople() { if (known === null && told !== null) tellPeople(); }

  // ---------- orders of Python ----------
  let wantMute = false, line = null;
  function command(m) {
    if (finished || !isFromWire(m)) return;
    switch (m.t) {
      case 'say': return talk.onSay(m);
      case 'silent': return talk.onSilent(m);
      case 'quiet': return talk.quiet();
      case 'mute':
        wantMute = m.on;
        if (m.on) { talk.mute(true); inPage(() => window.__meetbot.mute(true)); return; }
        // The page and Meet first, so the first word is not lost.
        Promise.allSettled([inPage(() => window.__meetbot.mute(false)), talk.silencedBy('mic') ? micOn() : null]).then(() => {
          if (wantMute || finished) return;
          solved('mic_off');
          talk.mute(false, 'mic'); talk.mute(false);
        });
        return;
      case 'talks': return talk.setTalks(m.talks);
      case 'tile': line = m.line; inPage((v) => window.__meetbot.setTile({ line: v }), line); return;
      case 'leave': talk.end(); endResolve(m.why); return;
      default:
    }
  }

  return {
    talk, ended, stats, command,
    attach(p) { page = p; },
    /** The page was opened. What was ordered before that is shown and done now. */
    refresh() {
      if (wantMute) inPage(() => window.__meetbot.mute(true));
      if (line !== null) inPage((v) => window.__meetbot.setTile({ line: v }), line);
      inPage((st) => window.__meetbot.setState(st), talk.state === 'followup' ? 'listening' : talk.state);
    },
    /** In the call, and somebody is there: say the opening words. */
    begin() { talk.begin(); },
    setPeople(n) {
      if (Number.isInteger(n) && n > 0) { known = last = n; lastAt = Date.now(); }
      else if (known === null || Date.now() - lastAt >= LAST_NUMBER_MS) known = null;
      tellPeople();
    },
    captionsOn(on) { if (on) uncaptioned = 0; else captionsGone(); },
    /** Somebody in the call turned the microphone of the assistant off. That is a wish. Only the owner turns it on again. */
    micIsOff() {
      if (finished || talk.silencedBy('mic')) return;
      talk.mute(true, 'mic');
      problem('mic_off');
    },
    onAudio(b64) {
      if (finished) return;
      try {
        const pcm = b64ToInt16(b64);
        stats.audioChunks++;
        listener.push(pcm);
        if (stt) stt.write(pcm);
      } catch (e) { log('a piece of sound was lost', errName(e)); }
    },
    onEvent(ev) {
      if (!ev || finished) return;
      if (ev.type === 'caption') {
        stats.captions++;
        const from = ev.speaker === 'You' && !isOwn(ev) ? { ...ev, speaker: NAMESAKE } : ev;
        if (from.speaker !== 'You') captionSeen();
        tracker.push(from);
        return;
      }
      if (ev.type === 'playback_done') mouth.played(ev.id, !!ev.stopped);
    },
    /** Silent at once. Whatever Python sends now is not spoken. */
    hush() { talk.end(); inPage(() => window.__meetbot.mute(true)); },
    /** The last words go out as lines, then every part is closed. */
    async finish() {
      if (finished) return;
      talk.end();
      tracker.flush();
      finished = true;
      tracker.close();
      const s = stt; stt = null;
      await Promise.allSettled([(async () => listener.close?.())(), (async () => s?.close?.({ timeoutMs: 500 }))()]);
    },
  };
}
