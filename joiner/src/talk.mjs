// Decides when it listens, when it asks Python for an answer, when it speaks and when it is quiet.
//
//   sleeping --"Hello, wake up"--> listening --turn ends--> thinking --say from Python--> speaking
//      ^                              ^                        |                             |
//      |                              +---- silent, or 8 s ----+                             |
//      +-- nobody goes on (10 s) -----+<-----------------------------------------------------+
//
// With one other person in the call (and talks = "asked") it always listens. No wake words are needed.
//
// There are no words in this file that can be spoken. It only passes on messages of Python (wire.mjs):
// the opening words ("intro") and the short answer to the wake words ("ack") out of "go", and every "say".
// The opening words come first, and they count only when they were spoken whole.
//
// It has no code for sound or the network. Everything comes in through `deps`, so tests use pretend parts.

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const GREETING = '(?:hello|hallo|helo|hullo|halo|hey|hay|hi|hai|he)';
const WAKE_UP = '(?:wake|woke|wakes|vake|wek|week|weak)[\\s,.!-]*(?:up|app|ap)';

// These two are looked at word by word. A caption can hold a "Mmmmmm" of any length, and a pattern with a choice inside a
// repetition can need years for that. A letter that comes many times in a row counts once.
const plainWords = (t) => String(t).toLowerCase().replace(/[’`]/g, "'").replace(/(\p{L})\1+/gu, '$1').split(/[\s,.!?\u0964-]+/).filter(Boolean);
const once = (s) => new Set(plainWords(s));
const SOUNDS = once('m mm hm mhm mmhm hmm uh huh uhuh uhhuh um ah oh ok okay right yeah yes sure cool nice');
const STOP_WORDS = once("ok okay please hey no and just can could will would you now stop it that that's talking speaking be quiet enough shut up shush silence go back to sleep thanks thank");
const ANY_STOP = /\b(?:stop|quiet|enough|shut up|shush|silence|go (?:back )?to slep)\b/; // sleep without its second e, see above
// The same in Hindi, in English letters and in its own. "Bas" counts only when nothing else is said: "bas ek video" is no stop.
const HINDI_STOP = once('ruko rukiye rukiyega rukho rukko rocco bas bass chup रुको रुकिए रुकिये बस चुप');
const HINDI_HELP = once('ruk ho jao jaiye jaao band karo kariye kijiye kar do ab abhi ek minute please ji haan theek hai bolna रुक हो जाओ जाइए जाइये बंद बन्द करो करिए कीजिए कर दो अब अभी एक मिनट प्लीज जी ठीक है बोलना');
const HINDI_PAIR = /(?:^| )(?:ruk ja(?:o|iye)|band (?:karo|kar do|kariye|kijiye)|रुक (?:जाओ|जाइए|जाइये)|ब(?:ं|न्)द (?:करो|कर दो|करिए|कीजिए))(?= |$)/;
const hindiStop = (t) => {
  const w = plainWords(t);
  return w.length > 0 && w.every((x) => HINDI_STOP.has(x) || HINDI_HELP.has(x) || STOP_WORDS.has(x)) && (w.some((x) => HINDI_STOP.has(x)) || HINDI_PAIR.test(w.join(' ')));
};
const only = (t, set) => { const w = plainWords(t); return w.length > 0 && w.every((x) => set.has(x)); };

/** The words that steer it, and how captions may write them. A stop and a no count in Hindi too. */
export const WORDS = {
  wake: new RegExp(`\\b${GREETING}[\\s,.!?-]+${WAKE_UP}\\b`, 'i'),
  // "Hello." and "Wake up." can arrive as two captions. Then "wake up" alone, as everything that was said, counts too.
  wakeAlone: /^\s*(?:please[\s,]+)?wake[\s-]*up[\s.!?]*$/i,
  stripWake: (t) => t.replace(new RegExp(`^.*?\\b${GREETING}[\\s,.!?-]+${WAKE_UP}\\b[\\s,.!?]*`, 'i'), '')
    .replace(/^\s*wake[\s-]*up\b[\s,.!?]*/i, '').trim(),
  // A plain "stop" is only for it while it speaks.
  stopWhileTalking: /(?<!\b(?:don'?t|do not|never|non|can'?t|bus|full)[\s-])\bstop\b(?! (?:by|over|at|in)\b)/i,
  sleep: /\bgo (?:back )?to sleep\b/i,
  // Everything that was said is only a stop.
  onlyStop: { test: (t) => only(t, STOP_WORDS) && ANY_STOP.test(plainWords(t).join(' ')) || hindiStop(t) },
  // Ends a talk that began with the wake words.
  thatIsAll: /^\s*(?:ok(?:ay)?[\s,]+)?(?:that'?s all|that is all|that's it|nothing else|we'?re done)\b[\s.!]*$/i,
  // Sounds people make while they listen. Never a question.
  listening: { test: (t) => !t.includes('?') && only(t, SOUNDS) },
  // Two things that Python must always get to see, also while it sleeps: "is this a bot?" and "I do not want this".
  asksWhat: /\b(?:is (?:this|that|it|there|someone|somebody|anyone)|are (?:you|they|we)|am i (?:talking|speaking|being)|do i (?:talk|speak))\b[^?.!]{0,40}\b(?:bot|ai|a\.i\.|robot|machine|automated|recording|recorded|real person|human|note ?taker)\b/i,
  // This one is wider than needed. Python reads the words again and decides alone (src/brain/no_ai.py).
  objects: new RegExp([
    "\\b(?:no|not|don'?t|dont|won'?t|stop|without|never|against|turn off|switch off|remove|exclude|mute|kick|leave|uncomfortable|rather|forbid\\w*|policy)\\b[^.!?]{0,60}\\b(?:bots?|ai|a\\.i\\.|robots?|machines?|assistants?|record\\w*|transcri\\w*|note ?tak\\w*|notes|listening|consent|agree|okay with|writ\\w+ (?:this |it |that |everything )?down|written|(?:my|our) (?:words?|voices?)|what (?:i|we) sa(?:y|id))\\b",
    '\\b(?:bot|ai|robot|machine|assistant|thing)\\b[^.!?]{0,30}\\b(?:leave|go(?: away)?|get out|off|out|not allowed)\\b',
    "\\bi (?:object|refuse|don'?t consent|do not consent|say no)\\b|\\b(?:delete|erase)\\b[^.!?]{0,30}\\b(?:said|say|wrote|words?|voice|that|everything)\\b|\\b(?:private|confidential|creepy|off the record|just (?:us|the two of us)|without it)\\b",
    "\\b(?:real|actual) (?:person|human)\\b|\\ba human\\b|\\b(?:turn|switch) (?:yourself|it) off\\b|\\bleave us\\b|\\b(?:you|please|to|mind) (?:can |should |must |have to |to )?(?:leave|leaving|go away|log off|hang up|get out)\\b|^\\W*(?:please )?(?:go|leave|go away|get lost|log out|get out)\\W*$",
    // Hindi. A \b does not work next to its letters.
    '\\b(?:nahi|nahin|nhi|mat|band|hata\\w*|nikal\\w*|jao|jaiye|dikkat|insaan|kyun)\\b|नह|मत|ब(?:ं|न्)द|हटा|निकल|जाओ|जाइ|दिक्कत|इंसान|क्यों',
  ].join('|'), 'i'),
};
const STOP_WORD = /\b(?:stop\w*|enough|quiet|silence|shut up|shush|wait|hold on|pause|cancel|sleep|ruko|rukiye|bas|chup)\b|रुको|रुकिए|बस|चुप/i;

const norm = (t) => String(t).toLowerCase().replace(/[^\p{L}\p{N}\s']/gu, ' ').split(/\s+/).filter(Boolean);
/** Is this piece already in the newer text, even if a word was corrected? */
function covers(cur, piece) {
  const c = norm(cur), p = norm(piece);
  if (!p.length || c.length < p.length) return false;
  if (new RegExp(`(?:^| )${esc(p.join(' '))}(?: |$)`).test(c.join(' '))) return true;
  return p.length >= 3 && p.filter((w, i) => c[i] === w).length / p.length >= 0.6;
}

export const NOBODY = 'Someone'; // the name when nobody knows who spoke

export function createTalk({
  go,                       // the first message of Python: go.intro and go.ack are the only words in it that are spoken
  talks: firstTalks = go.talks,
  followUpSec = 10,         // after an answer the same person may go on this long without the wake words
  lateMs = 600,             // words that come after the speech ended are taken when it was quiet this long
  listenTimeoutSec = 15,    // woken, but nobody says anything
  interruptMs = 600,        // somebody who talks over it this long wants to speak
  captionWaitMs = 1500,     // how long to wait for the last words of a turn
  answerMs = 8000,          // how long Python has for an answer
  introGapMs = 800,         // quiet before the opening words, and before they are said again
  gapMs = 300,              // quiet before a "say" that belongs to no turn
  echoMs = 1500,            // the wake words out of its own opening words can come back as an echo
  introKeepMs = 60_000,     // the opening words go on where they were cut only when that was not longer ago
  politeMs = 8000,          // but it does not wait longer than this for a quiet moment
  deps,
}) {
  const { mouth, send = () => {}, onState = () => {}, settle = () => {}, log = () => {},
    now = () => Date.now(), setTimer = setTimeout, clearTimer = clearTimeout } = deps;

  let state = 'sleeping', talks = firstTalks, people = 2, ended = false, dozing = false;
  let conv = null;               // a talk that began with the wake words: { who, until }
  let shown = null;
  const silenced = new Set();    // why it may make no sound at all: 'mute' (the owner), 'mic' (Meet)

  // ---------- the words of the turn that is open ----------
  const newTurn = () => ({ pieces: [], current: new Map(), sent: null });
  let turn = newTurn();
  let turnOpen = false, ending = 0, endSeq = 0;
  let speechActive = false, speechEndedAt = 0, lastCaptionAt = 0;
  let justWoke = false, wokeByKeyword = false, lastWakeAt = -Infinity, lastStopAt = -Infinity, cutInAt = -Infinity;
  let afterStop = null;          // what was said around a stop: { at, conv }
  let held = false;              // a turn that ended while it spoke

  // ---------- what it waits for and what it says ----------
  let active = null;             // the turn Python thinks about, or answers now: { id, since, spoke, again, woken }
  let seq = 0, epoch = 0;
  let playing = null;            // { kind: 'intro' | 'ack' | 'say', id, msg, field, turn }
  let waiting = [];              // what waits to be spoken, in order
  const seen = [];               // ids of "say", so none is spoken twice
  let introWhole = false, introWanted = false, introItem = null, introCuts = 0, introEndedAt = -Infinity, begun = false;
  let introFrom = 0, introCutAt = -Infinity; // the sentences of the opening words that were heard whole, and when they were cut
  let ducked = false;
  let followTimer = null, interruptTimer = null, lateTimer = null, listenTimer = null, answerTimer = null, pumpTimer = null;
  const stats = { wakes: 0, stops: 0, turns: 0, spoken: 0, cut: 0, interrupts: 0, late: 0 };

  const off = (t) => { if (t) clearTimer(t); return null; };
  const others = () => Math.max(0, people - 1);
  const open = () => talks === 'asked' && others() <= 1 && !dozing;
  const muted = () => silenced.size > 0;
  const resting = () => !playing && !active && !waiting.length;

  function setState(s, why = '') {
    if (s !== state) log('state', s, why);
    state = s;
    const out = s === 'followup' ? 'listening' : s;
    if (out === shown) return;
    shown = out;
    onState(out);
    send({ t: 'talk', state: out });
  }

  /** Nothing to do: listen, wait for the same person to go on, or sleep. */
  function rest(why = '') {
    if (ended) return;
    followTimer = off(followTimer);
    if (talks === 'never') { conv = null; return setState('sleeping', why); }
    if (open()) { conv = null; return setState('listening', why); }
    if (!conv) return setState('sleeping', why);
    const left = conv.until - now();
    if (left <= 0) { conv = null; return setState('sleeping', 'nobody went on'); }
    setState('followup', why);
    followTimer = setTimer(() => {
      followTimer = null;
      if (state === 'followup' && !speechActive && !ending) rest('time is over');
    }, left + 5);
  }
  const moreTime = () => { if (conv) conv.until = now() + followUpSec * 1000; };

  // ---------- speaking ----------
  function report(item, whole) {
    stats[whole ? 'spoken' : 'cut']++;
    const again = item.kind === 'intro' && !whole ? { again: introWanted && !ended } : {};
    send({ t: 'spoken', id: item.id, whole, ...again });
  }
  function unduck() {
    interruptTimer = off(interruptTimer);
    if (ducked) { ducked = false; mouth.duck(false); }
  }
  /** Silent now, also in the middle of a word. */
  function cut(why) {
    const it = playing;
    playing = null;
    pumpTimer = off(pumpTimer);
    const heard = it ? mouth.clear() || 0 : 0;
    unduck();
    if (!it) return null;
    if (it.kind === 'intro') {
      introCuts++;
      // Somebody talked over it: it goes on with the sentence that was cut. After a stop it begins again.
      introFrom = introWanted && !muted() ? heard : 0; introCutAt = now();
    }
    log('cut', it.kind, why);
    report(it, false);
    return it;
  }
  function refuse(which = () => true) {
    const no = waiting.filter(which);
    waiting = waiting.filter((x) => !which(x));
    for (const x of no) report(x, false);
  }
  /** What Python still thinks about does not count any more. A late answer is refused. */
  function dropTurn() {
    epoch++;
    answerTimer = off(answerTimer);
    if (!active) return;
    const t = active.id;
    active = null;
    refuse((x) => x.turn === t);
  }
  function hush(why) { cut(why); dropTurn(); refuse(); introItem = null; }

  /** How long to wait for a quiet moment. 0 = speak now. */
  function wait(item) {
    const intro = item.kind === 'intro';
    if (item.turn && !speechActive) return 0; // somebody asked and waits for this
    const gap = intro ? introGapMs * Math.min(4, 1 + introCuts) : gapMs;
    // Before the opening words come (again), it looks at what was just said. Maybe somebody does not want it here.
    if (intro && active) return 200;
    const busy = speechActive || (intro && (turnOpen || ending > 0));
    const quiet = busy ? 0 : now() - speechEndedAt;
    if (!busy && quiet >= gap) return 0;
    const polite = politeMs * (intro ? Math.min(3, 1 + introCuts) : 1) - (now() - item.since);
    if (polite <= 0) return 0;
    return busy ? Math.min(200, polite) : Math.min(gap - quiet, polite);
  }
  function pump() {
    pumpTimer = off(pumpTimer);
    if (ended || !begun || playing || muted()) return;
    let item;
    if (!introWhole) {
      if (!introWanted && !waiting.length) return;
      item = introItem ||= { kind: 'intro', id: 'intro', msg: go, field: 'intro', turn: null, since: now() };
    } else item = waiting[0];
    if (!item) return;
    const ms = wait(item);
    if (ms > 0) { pumpTimer = setTimer(pump, Math.max(20, ms)); return; }
    if (item.kind === 'intro') introItem = null; else waiting.shift();
    playing = item;
    followTimer = off(followTimer); listenTimer = off(listenTimer);
    setState('speaking', item.kind);
    let over = false;
    if (item.kind === 'intro' && now() - introCutAt > introKeepMs) introFrom = 0; // too long ago, nobody remembers the start
    mouth.say(item.msg, item.field, (whole, why) => { if (!over) { over = true; finished(item, whole, why); } }, item.kind === 'intro' ? introFrom : 0);
  }
  function finished(item, whole, why) {
    if (playing !== item) return; // cut before, and already reported
    playing = null;
    unduck();
    if (!whole) log('not spoken', item.kind, why || '');
    if (item.kind === 'intro' && !whole) { introCuts++; introFrom = 0; }
    if (item.kind === 'intro' && whole) {
      introWhole = true; introWanted = false; introEndedAt = now();
      // What was said up to here was said before anybody knew. It goes out now, before Python hears that
      // the opening words are over, so Python can throw it away. Only a "no" or "is this a bot?" is kept.
      settle();
      const { fresh } = words(whose());
      if (!WORDS.objects.test(fresh) && !WORDS.asksWhat.test(fresh)) { held = false; turn = newTurn(); }
    }
    report(item, whole);
    if (item.kind === 'say' && item.turn && active && active.id === item.turn && !waiting.some((x) => x.turn === item.turn)) active = null;
    if (item.kind !== 'intro') moreTime();
    pump();
    if (!playing) afterTalk();
  }
  function afterTalk() {
    if (active) return setState('thinking', 'more to say');
    if (held && !turnOpen) { held = false; setState(restState(), 'said while it spoke'); return endTurnSoon(); }
    if (speechActive || turnOpen) return setState(restState(), 'somebody speaks');
    turn = newTurn();
    rest('done');
  }
  const restState = () => (open() || conv ? 'listening' : 'sleeping');

  // ---------- orders of Python ----------
  function onSay(m) {
    if (seen.includes(m.id) || m.id === 'intro' || m.id === 'ack') return;
    seen.push(m.id); if (seen.length > 1000) seen.shift();
    const item = { kind: 'say', id: m.id, msg: m, field: 'text', turn: m.turn, since: now() };
    if (ended || muted()) { report(item, false); if (m.turn) onSilent(m); return; }
    if (m.turn && (!active || active.id !== m.turn)) { stats.late++; return report(item, false); }
    if (m.turn) answerTimer = off(answerTimer);
    waiting.push(item);
    pump();
  }
  function onSilent(m) {
    if (!active || active.id !== m.turn || playing || waiting.some((x) => x.turn === m.turn)) return;
    const woken = active.woken;
    dropTurn();
    if (woken) moreTime();
    if (speechActive || turnOpen) return setState(restState());
    turn = newTurn();
    rest('nothing to answer');
    pump();
  }
  function quiet() {
    introWanted = false; // said again only before the next thing it says, or when somebody wakes it
    hush('quiet'); held = false;
    if (!ended) setAfterCut();
  }
  /** No sound at all while there is one reason for it. It goes on listening. */
  function mute(on, reason = 'mute') {
    if (!on) {
      silenced.delete(reason);
      if (muted()) return;
      if (begun && !introWhole) introWanted = true;
      return pump();
    }
    silenced.add(reason);
    if (cut(reason) || waiting.length) dropTurn();
    refuse(); held = false; introItem = null;
    if (!active && !ended) setAfterCut();
  }
  function setAfterCut() {
    if (speechActive || turnOpen) setState(restState()); else rest('quiet');
  }
  function setTalks(t) {
    if (t === talks) return;
    talks = t; dozing = false; conv = null;
    if (t === 'never') { if (playing && playing.kind !== 'intro') cut('only listens'); dropTurn(); held = false; }
    if (resting()) setAfterCut();
  }
  function setPeople(n) {
    if (n === people) return;
    people = n;
    if (resting() && !turnOpen && !speechActive && !ending) rest('people');
    else if (resting() && (state === 'sleeping' || state === 'listening') && !justWoke) setState(restState(), 'people');
  }
  function begin() {
    if (begun || ended) return;
    begun = true; introWanted = true;
    rest('begins');
    pump();
  }
  function end() {
    if (ended) return;
    hush('leaves');
    ended = true;
    for (const t of [followTimer, interruptTimer, lateTimer, listenTimer, answerTimer, pumpTimer]) off(t);
  }

  // ---------- wake and stop ----------
  function endTurnSoon() {
    lateTimer = off(lateTimer);
    lateTimer = setTimer(() => {
      lateTimer = null;
      if (!speechActive && (state === 'listening' || state === 'followup')) onTurnEnd();
    }, lateMs);
  }
  function wake({ source, who = null }) {
    if (ended || talks === 'never') return;
    if (state !== 'sleeping' && now() - lastWakeAt < 2500) return; // the same words, heard by a second ear
    if (source === 'keyword' && now() - introEndedAt < echoMs) return; // an echo of its own opening words
    dozing = false;
    conv = { who: who || (conv && conv.who) || null, until: now() + (listenTimeoutSec + followUpSec) * 1000 };
    lastWakeAt = now(); stats.wakes++; justWoke = true; wokeByKeyword = source === 'keyword';
    turnOpen = turnOpen || speechActive;
    if (begun && !introWhole) introWanted = true;
    if (playing && playing.kind === 'intro') return; // let it finish. Who wants to stop it says stop, or talks over it
    if (playing || active) { cut('woken'); dropTurn(); }
    followTimer = off(followTimer);
    setState('listening', 'woken');
    listenTimer = off(listenTimer);
    if (!speechActive) {
      listenTimer = setTimer(() => {
        listenTimer = null;
        if (state === 'listening' && !speechActive && resting()) { justWoke = false; conv = null; rest('woken, but nobody spoke'); }
      }, listenTimeoutSec * 1000);
      endTurnSoon();
    }
  }
  function stop({ source, sleep = false }) {
    stats.stops++; lastStopAt = now();
    log('stop', source);
    const before = conv;
    introWanted = false;
    hush('stop'); held = false;
    lateTimer = off(lateTimer); listenTimer = off(listenTimer);
    justWoke = false; conv = null;
    if (sleep) dozing = true;
    // It is silent at once. But a short sound can be taken for "stop", and "stop, I do not want this" is more than a stop.
    // So the whole turn is looked at when it ends.
    if (source !== 'words' && (speechActive || turnOpen || lastWords())) afterStop = { at: now(), conv: before };
    else { afterStop = null; turn = newTurn(); }
    setState(restState(), 'stop');
  }
  const lastWords = () => now() - lastCaptionAt < 1500 && turn.current.size > 0;

  // ---------- what the listener hears ----------
  function onWake() { wake({ source: 'keyword' }); }
  function onStop(ev = {}) {
    if (ended) return;
    const busy = playing || active || now() - cutInAt < 2000;
    if (ev.onlyWhileTalking && !busy) return;
    if (!busy && state === 'sleeping') return;
    stop({ source: 'keyword', sleep: WORDS.sleep.test(ev.phrase || '') });
  }
  function onSpeechStart() {
    if (ended) return;
    speechActive = true;
    listenTimer = off(listenTimer); followTimer = off(followTimer);
    if (!turnOpen) {
      turnOpen = true;
      // The words of a turn that is just ending stay. So do the words that Python thinks about.
      if (!ending && (!active || playing)) { turn = newTurn(); held = false; afterStop = null; }
    }
    if (playing && !ducked) { ducked = true; mouth.duck(true); }
    if (active && !playing) active.spoke = true;
    if (!playing && !active) return;
    interruptTimer = off(interruptTimer);
    interruptTimer = setTimer(() => { interruptTimer = null; talkedOver(); }, interruptMs);
  }
  /** Longer than a cough: they want to speak. */
  function talkedOver() {
    if (playing) {
      const intro = playing.kind === 'intro';
      if (intro) introWanted = true;
      stats.interrupts++; cutInAt = now();
      cut('talked over');
      // What belongs to an answer is over. The opening words come again in the next quiet moment.
      if (intro) pump(); else refuse();
      dropTurn();
      if (conv) moreTime();
      return setState(restState(), 'talked over');
    }
    if (active) goOn('still speaks');
  }
  /** They went on before the answer came: hear the whole sentence, then ask again with all of it. */
  function goOn(why) {
    const old = active.sent, woken = active.woken;
    cutInAt = now();
    dropTurn();
    turn.sent = old; turnOpen = turnOpen || speechActive;
    justWoke = false; if (woken) moreTime();
    setState('listening', why);
    if (!speechActive) endTurnSoon();
  }
  function onSpeechEnd() {
    if (ended) return;
    speechActive = false; speechEndedAt = now();
    unduck(); // a cough or a "mm-hm": it goes on in full loudness
    pump();
  }

  const quietFor = (ms) => now() - lastCaptionAt >= ms;
  const isNobody = (w) => !w || w === NOBODY;
  /** Whose turn is it? In a talk with the wake words only that person counts. */
  function whose() {
    const all = [...turn.pieces, ...turn.current.values()];
    if (!open() && conv && !isNobody(conv.who)) return all.some((p) => p.who === conv.who || isNobody(p.who)) ? conv.who : null;
    return (all.find((p) => WORDS.wake.test(p.text)) || all.find((p) => p.text) || {}).who || null;
  }
  function words(who) {
    const mine = (p) => open() || p.who === who || isNobody(p.who);
    const cur = [...turn.current.values()].filter(mine).map((p) => p.text);
    const pieces = turn.pieces.filter(mine);
    const kept = pieces.filter((p) => !cur.some((c) => covers(c, p.text)));
    return { fresh: [...kept.map((p) => p.text), ...cur].filter(Boolean).join(' ').trim(), lines: pieces.map((p) => p.line).filter(Boolean) };
  }

  async function onTurnEnd() {
    if (ended) return;
    lateTimer = off(lateTimer);
    turnOpen = false;
    if (playing) { held = true; return; }
    if (active) return;                    // a cough while it thinks. New words come through the captions
    const stopped = afterStop && now() - afterStop.at < 8000 ? afterStop : null;
    if (state === 'sleeping' && !stopped) { turn = newTurn(); return; }
    // The words come from the captions, and those come a little after the speech.
    const mine = ++endSeq, e = epoch;
    ending++;
    try {
      await waitFor(() => words(whose()).fresh && quietFor(400) && (lastCaptionAt >= speechEndedAt || now() - speechEndedAt > 1200), captionWaitMs);
      if (ended || mine !== endSeq || e !== epoch || playing || active) return;
      if (speechActive) { turnOpen = true; return; } // they went on
      settle();                            // the lines go out before the turn that names them
      if (ended || e !== epoch || playing || active) return;
    } finally { ending--; }
    afterStop = null;

    let who = whose();
    let { fresh, lines } = words(who);
    const before = turn.sent;
    turn = newTurn();
    if (before && covers(fresh, before.text)) fresh = fresh.split(/\s+/).slice(norm(before.text).length).join(' ');
    const heard = before ? `${before.text} ${fresh}`.trim() : fresh;
    if (before) { lines = [...new Set([...before.lines, ...lines])]; who = before.who; }
    const text = WORDS.stripWake(heard);

    if (stopped) return stoppedTurn(stopped, text, who, lines);
    if (fresh && WORDS.onlyStop.test(WORDS.stripWake(fresh))) return stop({ source: 'words', sleep: WORDS.sleep.test(fresh) });
    if (conv && !open() && WORDS.thatIsAll.test(text)) { conv = null; justWoke = false; return rest('that is all'); }
    const woke = justWoke || WORDS.wake.test(heard) || WORDS.wakeAlone.test(heard);
    const heardWake = justWoke && wokeByKeyword;
    justWoke = false;
    if (woke && conv && isNobody(conv.who) && who) conv.who = who;
    // The wake words were heard, but the captions wrote something else: a few words without a question are those words.
    const garbled = heardWake && text && text === heard && text.split(/\s+/).length <= 4 && !/\?/.test(text) && !WORDS.objects.test(text);
    if (woke && (!text || garbled)) return acknowledge();
    if (!text || WORDS.listening.test(text)) return rest('no words for it');
    ask({ who, text, lines, woken: woke || !!conv, again: !!(before && before.again) });
  }
  /** After a stop: the rest of the sentence counts only when it is clearly something else. */
  function stoppedTurn(was, text, who, lines) {
    const n = norm(text).length;
    const rest0 = text.replace(/^.*?\b(?:stop\w*|wait|enough|quiet|hold on)\b(?: it| that| now| please| talking| speaking)*[\s,.!?]*/i, '');
    const more = WORDS.objects.test(text) || WORDS.asksWhat.test(text)
      || (n >= 3 && !STOP_WORD.test(text))                                            // it was no stop at all
      || (norm(rest0).length >= 3 && !STOP_WORD.test(rest0) && /\?/.test(rest0));      // "Stop. What about the red one?"
    if (!more || talks === 'never') return rest('stop');
    if (!WORDS.sleep.test(text)) dozing = false;
    if (was.conv && (!was.conv.who || !who || was.conv.who === who)) { conv = was.conv; moreTime(); }
    ask({ who, text, lines, woken: !!conv });
  }
  function acknowledge() {
    listenTimer = off(listenTimer);
    moreTime();
    if (!go.ack || muted() || !introWhole) { pump(); return playing ? undefined : rest('woken'); }
    waiting.push({ kind: 'ack', id: 'ack', msg: go, field: 'ack', turn: null, since: -Infinity });
    pump();
  }

  /** A finished turn that may need an answer. Only Python knows the answer. */
  function ask({ who, text, lines, woken, again = false }) {
    listenTimer = off(listenTimer); followTimer = off(followTimer);
    if (talks === 'never') return rest('only listens');
    // Nobody was told yet what this is. So the opening words come first. Python only has to know when somebody does not want it.
    if (!introWhole && !WORDS.objects.test(text) && !WORDS.asksWhat.test(text)) { if (conv) introWanted = begun; pump(); return playing ? undefined : rest('before the opening words'); }
    dropTurn();
    const id = `t${++seq}`;
    active = { id, since: now(), spoke: false, woken, sent: { who: who || NOBODY, text, lines, again } };
    stats.turns++;
    setState('thinking');
    send({ t: 'turn', id, who: who || NOBODY, text, lines, woken, people });
    answerTimer = setTimer(() => {
      answerTimer = null;
      if (!active || active.id !== id || playing || waiting.some((x) => x.turn === id)) return;
      log('no answer in time');
      onSilent({ turn: id });
    }, answerMs);
  }

  // ---------- captions ----------
  function onCaptionUpdate({ speaker, added = '', text = '', self = false, blockKey = null }) {
    if (self || ended) return;
    lastCaptionAt = now();
    const who = speaker || NOBODY, key = blockKey || who, all = String(text || added);
    // Only the new words and three before them, so words that did their work are not found again.
    const w = all.split(/\s+/).filter(Boolean), n = String(added || '').split(/\s+/).filter(Boolean).length || w.length;
    const tail = w.slice(-(n + 3)).join(' ');
    if (all) { turn.current.delete(key); turn.current.set(key, { who, text: all }); }
    if (talks !== 'never' || playing) {
      if (WORDS.sleep.test(tail) && (playing || active || conv)) return stop({ source: 'captions', sleep: true });
      if (WORDS.stopWhileTalking.test(tail) && (playing || (active && active.spoke))) return stop({ source: 'captions' });
    }
    // The captions come after the first ear: the same "wake up" must not end the answer it began,
    // and an old one must not wake it again after a stop.
    const same = state === 'sleeping' ? now() - lastStopAt < 3000 : now() - lastWakeAt < 6000;
    if (WORDS.wake.test(tail) && !same && (state === 'sleeping' || playing || active)) return wake({ source: 'captions', who });
    if (active && !playing) {
      if (who !== active.sent.who && !isNobody(who)) return;
      // The end of the question was still on its way: ask again with all of it. Once, or when they really speak.
      const fits = now() - active.since < 2500 || active.spoke;
      if (fits && !active.sent.again && norm(all).length && !covers(active.sent.text, all) && !WORDS.listening.test(all)) {
        active.sent = { ...active.sent, again: !active.spoke };
        goOn('more words');
      }
      return;
    }
    if (state === 'listening' || state === 'followup') { if (!speechActive && !turnOpen && !ending) endTurnSoon(); }
  }
  function onCaptionSettled({ speaker, text = '', self = false, blockKey = null, line = null }) {
    if (self || ended || !text) return;
    lastCaptionAt = now();
    const who = speaker || NOBODY, key = blockKey || who;
    turn.current.delete(key);
    turn.pieces.push({ who, text, line });
    if (turn.pieces.length > 60) turn.pieces.shift();
    if (state !== 'sleeping' || talks === 'never' || ending) return;
    if (WORDS.wakeAlone.test(text) && now() - lastStopAt > 3000) return wake({ source: 'captions', who });
    if (WORDS.asksWhat.test(text) || WORDS.objects.test(text)) {
      turn = newTurn(); afterStop = null;
      ask({ who, text, lines: line ? [line] : [], woken: false });
    }
  }
  /** The transcriber of the Mac: a third ear, only for the wake words. */
  function onTranscript({ text = '' }) {
    if (ended || state !== 'sleeping' || now() - lastWakeAt < 8000 || now() - lastStopAt < 6000) return;
    if (!WORDS.wake.test(text) && !WORDS.wakeAlone.test(text)) return;
    turn.pieces.push({ who: NOBODY, text, line: null });
    wake({ source: 'transcriber' });
  }

  function waitFor(cond, ms) {
    return new Promise((resolve) => {
      const last = now() + ms;
      const tick = () => { if (ended || cond() || now() >= last) return resolve(); setTimer(tick, 50); };
      tick();
    });
  }

  return {
    begin, end, onSay, onSilent, quiet, mute, setTalks, setPeople,
    onWake, onStop, onSpeechStart, onSpeechEnd, onTurnEnd, onCaptionUpdate, onCaptionSettled, onTranscript,
    get state() { return state; },
    get speaking() { return !!playing; },
    get introWhole() { return introWhole; },
    get muted() { return muted(); },
    silencedBy: (reason) => silenced.has(reason),
    get people() { return people; },
    stats,
  };
}
