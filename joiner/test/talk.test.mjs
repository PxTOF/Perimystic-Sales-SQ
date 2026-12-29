// Tests of the talk with a pretend voice and short times. The answers of Python come from the test.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createTalk, WORDS } from '../src/talk.mjs';
import { parse } from '../src/wire.mjs';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const INTRO = 'Hello, I am an AI assistant of Robin from Blue Kite. I am not a person.';
const goWith = (o = {}) => parse(JSON.stringify({ t: 'go', link: 'http://127.0.0.1:1/', test: true, intro: INTRO, ack: 'Yes?', tile: { title: 'AI', line: '' }, talks: 'asked', voice: 'auto', profile: '/tmp/p', models: '/tmp/m', helper: '/tmp/h', ...o }));

function setup({ people = 2, begin = true, answer = null, talks = 'asked', ack, ...opts } = {}) {
  const c = { said: [], sent: [], clear: 0, duck: [], states: [], settled: 0 };
  let now = null, n = 0, talk;
  const mouth = {
    say(msg, field, done) { now = { text: msg[field], done }; c.said.push(msg[field]); },
    clear() { c.clear++; now = null; },
    duck(on) { c.duck.push(on); },
  };
  const say = (text, turn = null, id = `s${++n}`) => { talk.onSay(parse(JSON.stringify({ t: 'say', id, text, turn }))); return id; };
  talk = createTalk({
    go: goWith({ talks, ...(ack === undefined ? {} : { ack }) }), followUpSec: 0.4, interruptMs: 120, captionWaitMs: 250, lateMs: 80, listenTimeoutSec: 0.6, answerMs: 300, introGapMs: 30, gapMs: 10, politeMs: 400, echoMs: 0, ...opts,
    deps: {
      mouth, settle: () => { c.settled++; }, onState: (s) => c.states.push(s),
      send: (m) => { c.sent.push(m); if (m.t === 'turn' && answer) setTimeout(() => answer(m, say), 5); },
    },
  });
  const play = (whole = true, why) => { const p = now; now = null; p?.done(whole, why); };
  const x = {
    talk, c, say, play,
    get now() { return now && now.text; },
    turns: () => c.sent.filter((m) => m.t === 'turn'),
    spoken: () => c.sent.filter((m) => m.t === 'spoken').map((m) => [m.id, m.whole]),
    cap: (text, added = text, speaker = 'Alex') => talk.onCaptionUpdate({ speaker, added, text }),
  };
  talk.setPeople(people);
  if (begin) talk.begin();
  return x;
}
async function ready(o) { const x = setup(o); await sleep(40); assert.equal(x.now, INTRO); x.play(); x.c.said.length = 0; return x; }
async function speak(x, text, { who = 'Alex', key = false } = {}) {
  x.talk.onSpeechStart();
  if (key) x.talk.onWake({ phrase: 'hello wake up' });
  let sofar = '';
  for (const w of text.split(' ')) { sofar = `${sofar} ${w}`.trim(); x.cap(sofar, w, who); }
  x.talk.onSpeechEnd();
  await x.talk.onTurnEnd();
}

test('the words that steer it', () => {
  for (const t of ['Hello, wake up', 'hello wake up what is the plan', 'Hello. Wake up!', 'hallo week up', 'Hey wake up', 'he wake app', 'hello woke up']) assert.ok(WORDS.wake.test(t), t);
  for (const t of ['we need to wake up early tomorrow', 'hello everyone', 'hello, I woke at six', 'the week up to Friday', 'Hey, what time did you wake up?']) assert.ok(!WORDS.wake.test(t) && !WORDS.wakeAlone.test(t), t);
  assert.ok(WORDS.wakeAlone.test('Wake up.'));
  assert.equal(WORDS.stripWake("Hello, wake up. What's the plan?"), "What's the plan?");
  for (const t of ['stop', 'please stop', 'okay stop it']) assert.ok(WORDS.stopWhileTalking.test(t), t);
  for (const t of ["don't stop", 'non-stop work', 'at the bus stop', 'stop by the studio']) assert.ok(!WORDS.stopWhileTalking.test(t), t);
  for (const t of ['Stop.', 'Okay okay please stop talking', 'please stop now', 'Stop. Stop!', 'go to sleep', "No, that's enough."]) assert.ok(WORDS.onlyStop.test(t), t);
  for (const t of ['Stop recording this', 'stop, what about the red one?', 'where do we stop', 'nothing', 'enough people liked it', 'stop listening to us']) assert.ok(!WORDS.onlyStop.test(t), t);
  for (const t of ['Wait, is this a bot?', 'are you a real person', 'Am I speaking to a machine?', 'are we being recorded']) assert.ok(WORDS.asksWhat.test(t), t);
  for (const t of ['who is the assistant manager', 'is this the blue one?', 'are you free on Friday']) assert.ok(!WORDS.asksWhat.test(t), t);
  for (const t of ["I don't want an AI in this call", 'please stop recording', 'no robots please, turn that bot off', 'I would rather not have this written, no notes please', "I'm not comfortable with the assistant"]) assert.ok(WORDS.objects.test(t), t);
  for (const t of ['we make candles', 'what do you sell', "I don't know the size yet"]) assert.ok(!WORDS.objects.test(t), t);
  for (const t of ['Mm hmm.', 'okay, right', 'Yeah yeah']) assert.ok(WORDS.listening.test(t), t);
  assert.ok(!WORDS.listening.test('okay so what is next') && !WORDS.listening.test('') && !WORDS.onlyStop.test('please, okay'));
  for (const t of ['Can we do this just the two of us', 'I object', 'I do not consent', 'Delete what I said', 'Turn yourself off', 'Would you mind leaving', 'Our policy forbids AI']) assert.ok(WORDS.objects.test(t), t);
  // Hindi, in its own letters and in English letters.
  for (const t of ['Ruko.', 'ruk jao please', 'Bas!', 'bas karo', 'chup ho jao', 'band karo', 'रुको।', 'रुक जाओ', 'बस, बस।', 'चुप', 'बंद करो', 'ek minute ruko']) assert.ok(WORDS.onlyStop.test(t), t);
  for (const t of ['bas ek video chahiye', 'the band plays', 'ek minute please', 'ab karo', 'theek hai', 'बस एक फिल्म चाहिए', 'haan ji', 'jao', 'recording band karo']) assert.ok(!WORDS.onlyStop.test(t), t);
  for (const t of ['मुझे AI नहीं चाहिए', 'record mat karo', 'रिकॉर्डिंग बंद करो', 'bot ko hatao', 'aap jaiye']) assert.ok(WORDS.objects.test(t), t);
  // A caption can be as long as it wants. No word list may need long for it.
  for (const t of ['m'.repeat(2000) + ', what do you make', `M${'m'.repeat(38)}, what do you make?`, 'please stop '.repeat(200) + 'x', 'please '.repeat(400) + 'x', 'h m '.repeat(500) + 'x', 'no '.repeat(700), 'uh huh '.repeat(300) + '?', 'a'.repeat(4000), 'do not want '.repeat(300), 'hello '.repeat(600)]) {
    for (const k of Object.keys(WORDS)) { const t0 = performance.now(); if (typeof WORDS[k] === 'function') WORDS[k](t); else WORDS[k].test(t); const ms = performance.now() - t0; assert.ok(ms < 50, `${k} needs ${ms | 0} ms for ${t.slice(0, 20)}`); }
  }
});

// ---------- the opening words ----------
test('the opening words come first and whole; what was asked before is not a turn', async () => {
  const x = setup({ begin: false });
  await speak(x, 'what do you sell?');
  const id = x.say('Something Python sends too early.');
  assert.deepEqual(x.c.said, []);
  x.talk.begin(); await sleep(40);
  assert.deepEqual(x.c.said, [INTRO]);
  assert.deepEqual(x.spoken(), [], 'nothing counts before it was heard');
  x.play(); await sleep(30);
  assert.deepEqual(x.c.said, [INTRO, 'Something Python sends too early.']);
  assert.deepEqual(x.spoken(), [['intro', true]]);
  x.play(); assert.deepEqual(x.spoken(), [['intro', true], [id, true]]);
  assert.equal(x.turns().length, 0);
});
test('talked over: the opening words are said again from the start, before anything else', async () => {
  const x = setup(); await sleep(40);
  x.talk.onSpeechStart(); x.cap('so anyway what is new'); await sleep(160);
  assert.equal(x.now, null); assert.deepEqual(x.spoken(), [['intro', false]]); assert.equal(x.c.sent.find((m) => m.t === 'spoken').again, true, 'it goes on by itself');
  x.say('A greeting.');
  x.talk.onSpeechEnd(); await x.talk.onTurnEnd(); await sleep(120);
  assert.deepEqual(x.c.said, [INTRO, INTRO]);
  x.play(); await sleep(30); assert.equal(x.now, 'A greeting.');
});
test('somebody greets back every few seconds: the opening words still come to their end', async () => {
  const heard = []; let from = 0, at = 0, timer = null, end = null; const parts = ['one', 'two', 'three', 'four', 'five'], sent = [];
  const mouth = { say(m, f, done, first = 0) { from = first; at = first; end = done; const next = () => { timer = setTimeout(() => { heard.push(parts[at++]); if (at < parts.length) next(); else end(true); }, 100); }; next(); }, clear() { clearTimeout(timer); return at; }, duck() {} };
  const talk = createTalk({ go: goWith(), interruptMs: 20, introGapMs: 5, gapMs: 5, lateMs: 20, captionWaitMs: 40, politeMs: 60, echoMs: 0, deps: { mouth, send: (m) => sent.push(m) } });
  talk.setPeople(2); talk.begin();
  for (let n = 0; n < 12 && !talk.introWhole; n++) { await sleep(250); if (talk.introWhole) break; talk.onSpeechStart(); talk.onCaptionUpdate({ speaker: 'Alex', added: 'Hello', text: 'Hello' }); await sleep(30); talk.onSpeechEnd(); await talk.onTurnEnd(); }
  assert.ok(talk.introWhole, 'it never came to the end'); assert.deepEqual(heard, parts, 'each sentence was heard whole, one time'); talk.end();
});
test('a cough during the opening words: a little quieter, then on', async () => {
  const x = setup(); await sleep(40);
  x.talk.onSpeechStart(); assert.deepEqual(x.c.duck, [true]); await sleep(40); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  assert.deepEqual(x.c.duck, [true, false]); assert.equal(x.now, INTRO); assert.equal(x.c.clear, 0);
});
test('"stop" during the opening words: quiet, and not again by itself; but again before the next thing', async () => {
  for (const next of ['say', 'wake']) {
    const x = setup(); await sleep(40);
    x.talk.onSpeechStart(); x.talk.onStop({ phrase: 'stop', onlyWhileTalking: true }); assert.equal(x.now, null);
    x.cap('Stop.'); x.talk.onSpeechEnd(); await x.talk.onTurnEnd(); await sleep(150);
    assert.equal(x.c.said.length, 1, 'no second try by itself'); assert.equal(x.c.sent.find((m) => m.t === 'spoken').again, false);
    if (next === 'say') x.say('One more thing.'); else await speak(x, 'Hello wake up', { key: true });
    await sleep(80); assert.deepEqual(x.c.said, [INTRO, INTRO], next);
  }
});
test('muted before or during the opening words: said whole after the owner lets it talk', async () => {
  for (const when of ['before', 'during']) {
    const x = setup({ begin: false });
    if (when === 'before') x.talk.mute(true);
    x.talk.begin(); await sleep(40);
    if (when === 'during') { assert.equal(x.now, INTRO); x.talk.mute(true); }
    await sleep(80); assert.equal(x.now, null);
    x.c.said.length = 0; x.talk.mute(false); await sleep(40);
    assert.deepEqual(x.c.said, [INTRO], when);
  }
});
test('the owner stops the opening words: quiet until the owner lets it talk, also when it was not muted', async () => {
  const x = setup(); await sleep(40); assert.equal(x.now, INTRO);
  x.talk.quiet(); await sleep(150); assert.equal(x.now, null); assert.equal(x.c.said.length, 1);
  x.talk.mute(false, 'mic'); x.talk.mute(false); await sleep(60); assert.deepEqual(x.c.said, [INTRO, INTRO]);
});
test('no voice for the opening words: they do not count, and it tries again', async () => {
  const x = setup(); await sleep(40); x.play(false, 'voice');
  assert.deepEqual(x.spoken(), [['intro', false]]); await sleep(150); assert.equal(x.now, INTRO);
});
test('somebody does not want an AI while it still introduces itself: Python gets to know', async () => {
  const x = setup(); await sleep(40);
  x.talk.onSpeechStart(); x.cap("no, I don't want an AI here"); await sleep(160); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  assert.equal(x.turns().length, 1); assert.match(x.turns()[0].text, /don't want an AI/);
});
test('small words said during the opening words are no question afterwards', async () => {
  const x = setup(); await sleep(40);
  x.talk.onSpeechStart(); x.cap('hello there friend'); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  x.play(); await sleep(400); assert.equal(x.turns().length, 0); assert.equal(x.talk.state, 'listening');
});

test('an echo of its own opening words does not wake it', async () => {
  const x = await ready({ people: 3, echoMs: 100 }); x.talk.onWake({}); assert.equal(x.talk.state, 'sleeping');
  await sleep(110); x.talk.onWake({}); assert.equal(x.talk.state, 'listening'); x.talk.end();
});

// ---------- with one other person ----------
test('with one other person every finished turn goes to Python, and its words are spoken', async () => {
  const x = await ready({ answer: (m, say) => say(`Answer to ${m.id}.`, m.id) });
  await speak(x, 'What do you make?');
  const [t] = x.turns();
  assert.deepEqual([t.who, t.text, t.woken, t.people], ['Alex', 'What do you make?', false, 2]);
  await sleep(30); assert.equal(x.now, `Answer to ${t.id}.`); assert.equal(x.talk.state, 'speaking');
  x.play(); assert.equal(x.talk.state, 'listening');
  await speak(x, 'And who is it for?'); assert.equal(x.turns().length, 2); await sleep(30); x.play();
  assert.deepEqual(x.c.sent.filter((m) => m.t === 'talk').map((m) => m.state).slice(-6), ['thinking', 'speaking', 'listening', 'thinking', 'speaking', 'listening']);
});
test('"silent": it goes on listening and says nothing', async () => {
  const x = await ready();
  await speak(x, 'I was at the lake last week'); assert.equal(x.talk.state, 'thinking');
  x.talk.onSilent({ turn: x.turns()[0].id }); assert.equal(x.talk.state, 'listening');
  await speak(x, 'It was nice there'); assert.equal(x.turns().length, 2); assert.deepEqual(x.c.said, []);
});
test('a silent Python never holds it up, and a late answer is not spoken', async () => {
  const x = await ready();
  await speak(x, 'What do you make?'); await sleep(350);
  assert.equal(x.talk.state, 'listening');
  const id = x.say('Too late.', x.turns()[0].id); await sleep(30);
  assert.deepEqual(x.c.said, []); assert.deepEqual(x.spoken().at(-1), [id, false]);
  await speak(x, 'Are you still there?'); assert.equal(x.turns().length, 2);
});
test('an answer to a turn that nobody asked, or the same id twice, is not spoken twice', async () => {
  const x = await ready();
  x.say('For nobody.', 't99'); assert.deepEqual(x.c.said, []);
  x.say('Once.', null, 'same'); x.say('Once.', null, 'same'); await sleep(40); x.play(); await sleep(40);
  assert.deepEqual(x.c.said, ['Once.']);
});
test('"Hello, wake up" also works with one other person', async () => {
  const x = await ready();
  await speak(x, 'Hello wake up'); assert.equal(x.now, 'Yes?'); x.play(); assert.deepEqual(x.spoken().at(-1), ['ack', true]);
  await speak(x, 'Hello wake up, what do you make?'); assert.equal(x.turns()[0].text, 'what do you make?'); assert.equal(x.turns()[0].woken, true);
});
test('sounds of listening are no turn', async () => {
  const x = await ready();
  await speak(x, 'Mm hmm.'); await speak(x, 'Okay, yeah.'); assert.equal(x.turns().length, 0);
});

// ---------- with more people ----------
test('with more people it sleeps; the wake words open a talk with that person only', async () => {
  const x = await ready({ people: 4, answer: (m, say) => say('An answer.', m.id) });
  assert.equal(x.talk.state, 'sleeping');
  await speak(x, 'I think we should start on Friday'); assert.equal(x.turns().length, 0);
  await speak(x, 'Hello wake up, what do you make?', { key: true });
  assert.deepEqual([x.turns()[0].text, x.turns()[0].woken, x.turns()[0].people], ['what do you make?', true, 4]);
  await sleep(30); x.play(); assert.equal(x.talk.state, 'followup');
  await speak(x, 'I do not agree with that plan', { who: 'Sam' }); assert.equal(x.turns().length, 1, 'somebody else');
  await speak(x, 'and for whom is it?'); assert.equal(x.turns().length, 2, 'the same person, without the wake words');
  await sleep(30); x.play(); await sleep(450); assert.equal(x.talk.state, 'sleeping');
  await speak(x, 'and what else is there?'); assert.equal(x.turns().length, 2);
});
test('other people who talk do not make the 10 seconds longer', async () => {
  const x = await ready({ people: 4, answer: (m, say) => say('An answer.', m.id) });
  await speak(x, 'Hello wake up, what do you make?', { key: true }); await sleep(30); x.play();
  for (let i = 0; i < 4; i++) { await speak(x, 'we could also paint it', { who: 'Sam' }); await sleep(20); }
  assert.equal(x.talk.state, 'sleeping');
});
test('wake words alone: the short answer of Python, then the question', async () => {
  const x = await ready({ people: 3 });
  await speak(x, 'Hello wake up', { key: true }); assert.equal(x.now, 'Yes?'); x.play();
  await speak(x, 'what do you make?'); assert.equal(x.turns()[0].text, 'what do you make?');
  const y = await ready({ people: 3, ack: '' });
  await speak(y, 'Hello wake up', { key: true }); assert.deepEqual(y.c.said, []); await speak(y, 'what do you make?'); assert.equal(y.turns().length, 1);
});
test('garbled wake words get the short answer, not a turn', async () => {
  for (const t of ['He many what sap', 'happy', 'Hello, work up.']) {
    const x = await ready({ people: 3 }); await speak(x, t, { key: true });
    assert.deepEqual([x.now, x.turns().length], ['Yes?', 0], t);
  }
});
test('captions that come after the end of the turn still count', async () => {
  const x = await ready({ people: 3 });
  x.talk.onSpeechStart(); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  x.cap('Hello, wake up. What do you make?'); await sleep(600);
  assert.equal(x.turns()[0].text, 'What do you make?');
});
test('"Hello." and "Wake up." in two captions; the transcriber of the Mac as a third ear', async () => {
  const x = await ready({ people: 3 });
  x.talk.onSpeechStart(); x.cap('Hello.'); x.talk.onCaptionSettled({ speaker: 'Alex', text: 'Hello.' });
  x.cap('Wake up.'); x.talk.onSpeechEnd(); x.talk.onCaptionSettled({ speaker: 'Alex', text: 'Wake up.' }); await sleep(600);
  assert.equal(x.now, 'Yes?');
  const y = await ready({ people: 3 }); y.talk.onTranscript({ text: 'Hello, wake up. Is it finished?' }); await sleep(600);
  assert.equal(y.turns()[0].text, 'Is it finished?');
});
test('two ears hear the same wake words: one short answer', async () => {
  const x = await ready({ people: 3 });
  x.talk.onSpeechStart(); x.cap('Hello, wake up.'); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  x.talk.onWake({ phrase: 'hello wake up' }); x.play(); await sleep(200); assert.deepEqual(x.c.said, ['Yes?']);
});
test('woken, but nobody speaks: it does not listen for ever', async () => {
  const x = await ready({ people: 3, lateMs: 5000 });
  x.talk.onWake({}); assert.equal(x.talk.state, 'listening'); await sleep(700); assert.equal(x.talk.state, 'sleeping');
});
test('"is this a bot?" and "I do not want this" reach Python also while it sleeps', async () => {
  const x = await ready({ people: 5 });
  x.talk.onCaptionSettled({ speaker: 'Sam', text: 'Wait, is this a bot?', line: 'l7' });
  assert.deepEqual(x.turns()[0], { t: 'turn', id: 't1', who: 'Sam', text: 'Wait, is this a bot?', lines: ['l7'], woken: false, people: 5 });
  x.talk.onSilent({ turn: 't1' });
  x.talk.onCaptionSettled({ speaker: 'Sam', text: "Please, I don't want to be recorded.", line: 'l8' }); assert.equal(x.turns().length, 2);
});
test('a second person comes in: from then on only with the wake words, and back', async () => {
  const x = await ready();
  assert.equal(x.talk.state, 'listening'); x.talk.setPeople(3); assert.equal(x.talk.state, 'sleeping');
  await speak(x, 'What do you make?'); assert.equal(x.turns().length, 0);
  x.talk.setPeople(2); assert.equal(x.talk.state, 'listening'); await speak(x, 'What do you make?'); assert.equal(x.turns().length, 1);
});
test('talks = wake: always the wake words. talks = never: no turn at all, but what the owner sends is spoken', async () => {
  const x = await ready({ talks: 'wake' });
  await speak(x, 'What do you make?'); assert.equal(x.turns().length, 0);
  await speak(x, 'Hello wake up, what do you make?', { key: true }); assert.equal(x.turns().length, 1);
  x.talk.setTalks('never'); assert.equal(x.talk.state, 'sleeping');
  await speak(x, 'Hello wake up, what do you make?', { key: true }); x.talk.onCaptionSettled({ speaker: 'Alex', text: 'is this a bot?' });
  assert.equal(x.turns().length, 1);
  x.say('Typed by the owner.'); await sleep(40); assert.equal(x.now, 'Typed by the owner.');
  const y = setup({ talks: 'never' }); await sleep(40); assert.equal(y.now, INTRO, 'it still says what it is');
});

// ---------- stop, mute, quiet ----------
test('"stop" while it speaks: silent at once, by both ears; the word alone in a talk does nothing', async () => {
  for (const how of ['keyword', 'captions']) {
    const x = await ready({ answer: (m, say) => { say('First part.', m.id); say('Second part.', m.id); } });
    x.talk.onStop({ phrase: 'stop', onlyWhileTalking: true }); assert.equal(x.talk.stats.stops, 0, 'it says nothing now');
    await speak(x, 'Tell me more?'); await sleep(30); assert.equal(x.now, 'First part.');
    x.talk.onSpeechStart();
    if (how === 'keyword') x.talk.onStop({ phrase: 'stop', onlyWhileTalking: true }); else x.cap('Stop.');
    assert.equal(x.now, null); assert.deepEqual(x.spoken().slice(-2).map((s) => s[1]), [false, false]);
    if (how === 'keyword') x.cap('Stop.');
    x.talk.onSpeechEnd(); await x.talk.onTurnEnd(); await sleep(60);
    assert.deepEqual(x.c.said, ['First part.'], how); assert.equal(x.turns().length, 1);
    await speak(x, 'What is it made of?'); assert.equal(x.turns().length, 2, 'the talk goes on');
  }
});
test('"stop" while Python still thinks: the answer is not spoken', async () => {
  const x = await ready();
  await speak(x, 'What do you make?');
  x.talk.onSpeechStart(); x.talk.onStop({ phrase: 'stop', onlyWhileTalking: true }); x.cap('Stop.'); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  const id = x.say('The answer.', x.turns()[0].id); await sleep(40);
  assert.deepEqual(x.c.said, []); assert.deepEqual(x.spoken().at(-1), [id, false]);
});
test('a sound that was only like "stop": quiet, and then the question counts', async () => {
  for (const [words, asks] of [['So who is Robin at Blue Kite?', true], ['Stop. How long does the blue one last?', true], ["Stop, I don't want this recorded.", true], ['Okay okay please stop talking', false], ['wait stop please now', false]]) {
    const x = await ready({ people: 3, answer: (m, say) => say('A long answer.', m.id) });
    await speak(x, 'Hello wake up, tell me more?', { key: true }); await sleep(30);
    x.talk.onSpeechStart(); x.talk.onStop({ phrase: 'stop', onlyWhileTalking: true }); assert.equal(x.now, null);
    x.cap(words); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
    assert.equal(x.turns().length, asks ? 2 : 1, words); if (!asks) assert.equal(x.talk.state, 'sleeping', words);
  }
});
test('"go to sleep": also with one person it waits for the wake words', async () => {
  const x = await ready();
  await speak(x, 'Go to sleep.'); assert.equal(x.talk.state, 'sleeping');
  await speak(x, 'What do you make?'); assert.equal(x.turns().length, 0);
  await speak(x, 'Hello wake up, what do you make?', { key: true }); assert.equal(x.turns().length, 1);
});
test('mute: silent in the middle of a word, what waits is refused, it goes on listening', async () => {
  const x = await ready();
  await speak(x, 'What do you make?'); const t = x.turns()[0].id;
  x.say('One.', t, 'a'); x.say('Two.', t, 'b'); x.say('Three.', null, 'c'); assert.equal(x.now, 'One.');
  x.talk.mute(true); assert.equal(x.now, null);
  assert.deepEqual(x.spoken().slice(1), [['a', false], ['b', false], ['c', false]]);
  x.say('Four.', null, 'd'); await sleep(40); assert.deepEqual(x.spoken().at(-1), ['d', false]);
  await speak(x, 'Hello, are you there?'); assert.equal(x.turns().length, 2, 'still listens');
  x.say('Yes.', x.turns()[1].id, 'e'); await sleep(40); assert.deepEqual(x.c.said, ['One.']); assert.equal(x.talk.state, 'listening');
  x.talk.mute(false); await sleep(40); assert.deepEqual(x.c.said, ['One.'], 'nothing old comes back');
  x.say('Five.'); await sleep(40); assert.equal(x.now, 'Five.');
});
test('two reasons to be silent: the owner alone does not undo what Meet did, and the other way round', async () => {
  const x = await ready();
  x.talk.mute(true); x.talk.mute(true, 'mic'); x.talk.mute(false); x.say('One.'); await sleep(40); assert.deepEqual(x.c.said, []);
  x.talk.mute(false, 'mic'); x.say('Two.'); await sleep(40); assert.deepEqual(x.c.said, ['Two.']);
});
test('quiet: silent now, also what waits and what Python still thinks about; later words are fine', async () => {
  const x = await ready();
  x.say('One.', null, 'a'); x.say('Two.', null, 'b'); await sleep(40); x.talk.quiet(); await sleep(40);
  assert.deepEqual(x.c.said, ['One.']); assert.deepEqual(x.spoken().slice(1), [['a', false], ['b', false]]);
  await speak(x, 'What do you make?'); x.talk.quiet(); x.say('Three.', x.turns()[0].id); await sleep(40); assert.deepEqual(x.c.said, ['One.']);
  x.say('Four.'); await sleep(40); assert.equal(x.now, 'Four.');
});
test('after the end nothing is spoken any more', async () => {
  const x = await ready(); x.say('One.'); await sleep(40); x.talk.end(); assert.equal(x.now, null);
  x.say('Two.'); x.talk.mute(false); x.talk.begin(); await sleep(60); assert.deepEqual(x.c.said, ['One.']); assert.deepEqual(x.spoken().at(-1)[1], false);
});

// ---------- two people at once ----------
test('a cough while it speaks: quieter, then on. Talking over it: silent, and it listens', async () => {
  const x = await ready({ answer: (m, say) => { say('A long answer.', m.id); say('And more.', m.id); } });
  await speak(x, 'Please explain?'); await sleep(30);
  x.talk.onSpeechStart(); await sleep(40); x.talk.onSpeechEnd(); assert.deepEqual(x.c.duck, [true, false]); assert.equal(x.now, 'A long answer.');
  await x.talk.onTurnEnd();
  x.talk.onSpeechStart(); x.cap('wait'); await sleep(160); assert.equal(x.now, null); assert.equal(x.talk.state, 'listening');
  x.cap('wait what about the green one?', 'what about the green one?'); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  assert.equal(x.turns()[1].text, 'wait what about the green one?'); assert.deepEqual(x.c.said, ['A long answer.']);
});
test('a pause in the middle of a question: the whole question is asked, the half answer is refused', async () => {
  const x = await ready();
  await speak(x, 'can you make it'); const first = x.turns()[0].id;
  x.talk.onSpeechStart(); await sleep(140); x.cap('in green?'); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  assert.equal(x.turns()[1].text, 'can you make it in green?');
  x.say('Half.', first); x.say('Whole.', x.turns()[1].id); assert.deepEqual(x.c.said, ['Whole.']);
});
test('a cough while Python thinks changes nothing', async () => {
  const x = await ready();
  await speak(x, 'What do you make?'); x.talk.onSpeechStart(); x.say('Candles.', 't1'); await sleep(40); assert.equal(x.now, null, 'waits for the cough');
  x.talk.onSpeechEnd(); await x.talk.onTurnEnd(); await sleep(30); assert.equal(x.now, 'Candles.'); assert.equal(x.turns().length, 1);
});
test('the end of the question comes late in the captions: asked again once, with all of it', async () => {
  const x = await ready();
  await speak(x, 'is the blue one'); x.cap('on Friday afternoon there?'); await sleep(600);
  assert.equal(x.turns().length, 2); assert.equal(x.turns()[1].text, 'is the blue one on Friday afternoon there?');
  x.cap('really?'); await sleep(200); assert.equal(x.turns().length, 2, 'not again and again');
});
test('a short question while it speaks is answered afterwards', async () => {
  const x = await ready({ answer: (m, say) => say('An answer.', m.id) });
  await speak(x, 'Please explain?'); await sleep(30);
  x.talk.onSpeechStart(); x.cap('How big?'); await sleep(30); x.talk.onSpeechEnd(); await x.talk.onTurnEnd(); assert.equal(x.now, 'An answer.');
  x.play(); await sleep(650); assert.equal(x.turns()[1]?.text, 'How big?');
});
test('typed words wait for a quiet moment, but not for ever', async () => {
  const x = await ready(); x.talk.onSpeechStart(); x.say('Typed.'); await sleep(100); assert.equal(x.now, null);
  x.talk.onSpeechEnd(); await sleep(60); assert.equal(x.now, 'Typed.'); x.play();
  x.talk.onSpeechStart(); x.say('More.'); await sleep(500); assert.equal(x.now, 'More.');
});
test('a turn names its lines, and they are settled before the turn goes out', async () => {
  const x = await ready();
  x.talk.onSpeechStart(); x.cap('We sell candles'); x.talk.onCaptionSettled({ speaker: 'Alex', text: 'We sell candles', line: 'l1' });
  x.cap('what about you?'); x.talk.onCaptionSettled({ speaker: 'Alex', text: 'what about you?', line: 'l2' }); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  assert.deepEqual(x.turns()[0].lines, ['l1', 'l2']); assert.equal(x.turns()[0].text, 'We sell candles what about you?'); assert.ok(x.c.settled);
});
test('words that Meet corrects are asked in their last form', async () => {
  const x = await ready(); x.talk.onSpeechStart();
  x.cap('can u'); x.cap('can u hear MI', 'hear MI'); x.cap('can you hear me clearly?', 'you me clearly?'); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  assert.equal(x.turns()[0].text, 'can you hear me clearly?');
});
test('its own captions are never a turn', async () => {
  const x = await ready(); x.talk.onSpeechStart(); x.talk.onCaptionUpdate({ speaker: 'You', text: 'Yes?', added: 'Yes?', self: true }); x.talk.onSpeechEnd(); await x.talk.onTurnEnd();
  assert.equal(x.turns().length, 0);
});
