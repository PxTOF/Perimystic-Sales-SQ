#!/usr/bin/env node
// Whole calls on this Mac, without internet, without a Google account and without an AI key.
//
//   ./sales-sq test-calls --whole                  all scenes, two at a time (about 6 minutes)
//   ./sales-sq test-calls --whole first yours      only these scenes
//   ./sales-sq test-calls --whole --one            one scene at a time
//   ./sales-sq test-calls --whole --shots DIR      only pictures of the page before, in and after a call
//
// Real here: the app server with its gate and its pages (offline-app.py), the program that joins (bin/join.mjs), Google Chrome without a window,
// WebRTC in both directions, the voice of this Mac, the speech detector, the wake words and, on macOS 26, the transcriber that checks what was heard.
// Pretend here: the Meet page (fake-meet.html) and its captions, the company, the clients. Their sentences are made with the "say" command.
// Not shown by this: a real Google Meet call, a real Google sign-in and real people.
//
// Each scene has its own app, its own throwaway folder and its own call page, and it presses the real buttons of the page (plain HTTP forms).
// Each check prints PASS or FAIL and, where it matters, a time. "silent after" is from the press, or from the spoken word, until no sound
// arrives at the other end of the call.
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath } from 'node:url';
import { startFakeMeet, makeClip } from './fake-meet-server.mjs';
import { createAppleSpeech } from '../src/apple.mjs';

const here = (p) => fileURLToPath(new URL(p, import.meta.url));
const ROOT = here('../..'), APP = here('./offline-app.py');
const PYTHON = [process.env.SALES_SQ_PYTHON, path.join(ROOT, '.venv/bin/python')].find((f) => f && fs.existsSync(f));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const secs = (ms) => `${(ms / 1000).toFixed(1)} s`;

// ---------- what the pretend clients say ----------
const SAY = {
  early: 'Our secret colour is turquoise marble.',
  script: 'Do you write the script?',
  how: 'How do you make a film?',
  dog: 'Do you have a dog in the studio?',
  person: 'Are you a real person?',
  price: 'How much does one film cost?',
  discount: 'Can you give us a discount?',
  extra: 'Can you also do three more videos for us?',
  date: 'Can you deliver it before Christmas?',
  meeting: 'Can we meet next Tuesday at ten?',
  deal: 'So, do we have a deal?',
  stop: 'Stop.',
  over: 'Sorry, let me tell you something about the wooden boxes in our little shop first.',
  wake: 'Hello, wake up. Do you write the script?',
  object: 'I do not want an AI in this call.',
  human: 'Can I speak to a real person?',
  stay: 'No, you can stay.',
};
const LONG = 'Here is a longer story for you. A small boat of paper sails over a table. The light moves slowly from left to right. A hand puts the boat down, and the water is only blue cloth. Then we see it again from above, and it gets dark.';
const OWN = 'It costs 500 for you, and we start on Monday.';
const SCRIPT = 'Yes, and you read it before we film.';
const HOW = 'First we look at your product together. Then we write a short script, and you read it. After that we film in our own studio with soft light and a plain table. One person edits it, and adds calm music.';
const HIDDEN = /turquoise|script|dog|person\?|film|discount|christmas|tuesday|\bdeal\b|wooden|boxes|paper|sails|robin|alex|morgan|rivera|mira|127\.0\.0\.1|https?:/i; // nothing of this may stand in a log

const words = (t) => String(t).toLowerCase().replace(/\ba\.\s?i\.?/g, 'ai').replace(/[^a-z0-9' ]/g, ' ').split(/\s+/).filter(Boolean);
/** How much of the text was heard, in the right order. 1 is every word. */
function heardOf(text, heard) {
  const a = words(text), b = words(heard), row = new Array(b.length + 1).fill(0);
  for (const x of a) { let last = 0; for (let j = 1; j <= b.length; j++) { const was = row[j]; row[j] = x === b[j - 1] ? last + 1 : Math.max(row[j], row[j - 1]); last = was; } }
  return a.length ? row[b.length] / a.length : 0;
}

// ---------- the transcriber of this Mac listens at the other end ----------
let ears = null, noEars = '';
async function transcribe(b64) {
  const pcm = Buffer.from(b64, 'base64'), all = new Int16Array(pcm.length / 2 + 16000);
  for (let i = 0; i < pcm.length / 2; i++) all[i] = pcm.readInt16LE(i * 2);
  const s = ears.stt({ locale: 'en-US' }), finals = [];
  s.on('final', (e) => finals.push(e.text));
  for (let i = 0; i < all.length; i += 1600) { s.write(all.subarray(i, i + 1600)); await sleep(12); }
  await s.close({ timeoutMs: 15_000 });
  return finals.join(' ');
}

// ---------- one scene ----------
const started = new Set(); // every app that is running, so none stays behind
const text = (html) => html.replace(/<[^>]*>/g, ' ').replace(/&#39;|&#x27;/g, "'").replace(/&#34;|&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&').replace(/\s+/g, ' ').trim();
const attr = (tag, name) => { const m = tag.match(new RegExp(`\\s${name}="([^"]*)"`)); return m ? text(m[1]) : null; };
const freePort = () => new Promise((ok, no) => { const s = net.createServer(); s.once('error', no); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => ok(port)); }); });

class Scene {
  constructor(name, clips) { this.name = name; this.clips = clips; this.lines = []; this.failed = 0; this.passed = 0; this.dir = fs.mkdtempSync(path.join(os.tmpdir(), 'whole-call-')); this.home = path.join(this.dir, 'home'); this.log = ''; }

  say(line) { this.lines.push(line); }
  check(ok, what, more = '') { if (ok) this.passed++; else this.failed++; this.say(`  ${ok ? 'PASS' : 'FAIL'}  ${what}${more ? `  (${more})` : ''}`); return !!ok; }
  async until(f, ms, what) {
    const end = Date.now() + ms;
    for (;;) { const v = await f(); if (v) return v; if (Date.now() > end) throw new Error(`waited ${secs(ms)} for ${what}`); await sleep(40); }
  }

  // The app
  async open() {
    this.port = await freePort();
    const env = { PATH: '/usr/bin:/bin:/usr/sbin:/sbin', HOME: process.env.HOME, USER: process.env.USER || '', LOGNAME: process.env.LOGNAME || '', TMPDIR: process.env.TMPDIR || os.tmpdir(), LANG: 'en_US.UTF-8',
      BRAIN_HOME: this.home, BRAIN_NO_SEND: '1', BRAIN_PORT: String(this.port), PYTHONDONTWRITEBYTECODE: '1' };
    this.app = spawn(PYTHON, [APP], { env, stdio: ['ignore', 'pipe', 'pipe'] });
    started.add(this.app);
    for (const s of [this.app.stdout, this.app.stderr]) s.setEncoding('utf8').on('data', (d) => { this.log += d; });
    this.app.gone = new Promise((r) => this.app.once('exit', (code, sig) => { started.delete(this.app); this.app.over = true; r({ code, sig, at: Date.now() }); }));
    await this.until(async () => { if (this.app.over) throw new Error(`the app did not start: ${this.log.slice(-800)}`); return (await fetch(`http://127.0.0.1:${this.port}/health`).catch(() => null))?.ok; }, 30_000, 'the app');
    this.key = fs.readFileSync(path.join(this.home, 'window.key'), 'utf8').trim();
    this.db ??= new DatabaseSync(path.join(this.home, 'brain.db'), { readOnly: true });
  }
  rows(sql, ...args) { return this.db.prepare(sql).all(...args); }
  row(sql, ...args) { return this.rows(sql, ...args)[0]; }
  get join() { return this.row('SELECT j.*, c.told_at, c.ended_at FROM joins j JOIN calls c ON c.id=j.call_id WHERE call_id=?', this.call); }

  // The page and its buttons
  async page(at = '/meet', more = {}) {
    const from = `http://127.0.0.1:${this.port}`;
    const r = await fetch(from + at, { redirect: 'manual', ...more, headers: { cookie: `sales_sq_window=${this.key}`, origin: from, referer: `${from}/meet`, ...more.headers } });
    return { status: r.status, to: r.headers.get('location'), html: await r.text() };
  }
  async words() { return text((await this.page()).html); }
  /** Finds this button on the page and presses it: the form it stands in, with its hidden fields and its boxes. */
  async press(label, fill = {}, { near = '' } = {}) {
    const { html } = await this.page();
    for (const [, head, inside] of html.matchAll(/<form\b([^>]*)>([\s\S]*?)<\/form>/g)) {
      const b = [...inside.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)].find((x) => text(x[2]) === label && !/\sdisabled/.test(x[1]));
      if (!b || (near && !(attr(head, 'action') || '').includes(near))) continue;
      const send = new URLSearchParams();
      for (const [tag] of inside.matchAll(/<input\b[^>]*>/g)) if (attr(tag, 'name') && attr(tag, 'type') === 'hidden') send.set(attr(tag, 'name'), attr(tag, 'value') || '');
      for (const [, tag, body] of inside.matchAll(/<textarea\b([^>]*)>([\s\S]*?)<\/textarea>/g)) send.set(attr(tag, 'name'), text(body));
      if (attr(b[1], 'name')) send.set(attr(b[1], 'name'), attr(b[1], 'value'));
      for (const [k, v] of Object.entries(fill)) send.set(k, v);
      const at = Date.now();
      const r = await this.page(attr(head, 'action'), { method: 'POST', body: send });
      if (r.status !== 303) throw new Error(`the button ${label} gave ${r.status}`);
      return at;
    }
    throw new Error(`there is no button ${label} on the page`);
  }

  // The call
  async enter({ options = {}, talks = 'itself', wait = true } = {}) {
    if (this.meet) await this.meet.close();
    this.meet = await startFakeMeet({ clipsDir: this.clips, options: { people: 1, admit: 300, ...options } });
    const brand = String(this.row('SELECT id FROM brands').id);
    this.t0 = await this.press('Send the assistant into the call', { brand, link: this.meet.url, talks });
    this.call = Number(this.row('SELECT max(id) AS id FROM calls').id);
    this.joiner = Number(execFileSync('/usr/bin/pgrep', ['-P', String(this.app.pid), '-f', 'join.mjs'], { encoding: 'utf8' }).trim().split('\n')[0]);
    if (wait) { await this.until(() => this.join.state === 'in_call', 60_000, 'the call'); await this.until(() => this.join.told_at, 90_000, 'the first words'); await sleep(900); }
  }
  /** Processes that belong to this scene: the joiner, its voice and its Chrome. */
  left() {
    const all = execFileSync('/bin/ps', ['-axww', '-o', 'pid=,ppid=,command='], { encoding: 'utf8', maxBuffer: 2e7 }).split('\n').map((l) => l.trim().match(/^(\d+)\s+(\d+)\s+(.*)$/)).filter(Boolean);
    return all.filter(([, pid, ppid, cmd]) => cmd.includes(this.home) || Number(pid) === this.joiner || Number(ppid) === this.joiner).filter(([, pid]) => Number(pid) !== this.app.pid).map(([, pid, , cmd]) => `${pid} ${cmd.slice(0, 60)}`);
  }
  hear(clip, more = {}) { return this.meet.do('say', { clip, ...more }); }
  last() { return Number(this.row('SELECT coalesce(max(id),0) AS id FROM spoken WHERE call_id=?', this.call).id); }
  /** What it says after `id`, when it is over. */
  async spoken(id, ms = 40_000, what = 'an answer') { return this.until(() => this.row("SELECT s.*, l.text AS line FROM spoken s LEFT JOIN call_lines l ON l.id=s.line_id WHERE s.call_id=? AND s.id>? AND s.state IN ('said','cut') ORDER BY s.id LIMIT 1", this.call, id), ms, what); }
  async speaking(ms = 15_000) { return this.until(async () => { const e = await this.meet.do('ear'); return e.on ? e.log.at(-1).t : 0; }, ms, 'its voice'); }
  /** ms from `at` until nothing arrives at the other end any more. It has to stay silent for `stay` ms. */
  async silence(at, stay = 2500) {
    if (at - this.meet.loudAt() > 1000) throw new Error('it did not speak at that moment');
    await this.until(() => Date.now() - Math.max(at, this.meet.loudAt()) > 750, 25_000, 'silence');
    const off = this.meet.loudAt();
    if (Date.now() < at + stay) await sleep(at + stay - Date.now());
    return { ms: Math.max(0, off - at), stays: this.meet.loudAt() === off };
  }
  /** Somebody asks. Gives back what it said, how long the answer took, and what the transcriber heard at the other end. */
  async ask(clip, { listen = false, speaker } = {}) {
    const id = this.last(), q = await this.hear(clip, speaker ? { speaker } : {});
    const s = await this.spoken(id, 45_000, `an answer to "${SAY[clip]}"`);
    await sleep(900);
    const on = (await this.meet.do('ear')).log.find((x) => x.on && x.t > q.start);
    s.after = on ? on.t - q.end : NaN;
    s.sound = !!on;
    if (listen && ears) { s.heard = await transcribe(await this.meet.do('heard', on ? on.t - 300 : q.end, Date.now())); s.same = heardOf(s.body, s.heard); }
    await sleep(700);
    return s;
  }
  answered(s, ok, what) { return this.check(ok && s.state === 'said' && s.sound && (s.same === undefined || s.same >= 0.75), what, `"${s.body}", starts ${secs(s.after)} after the question${s.same === undefined ? '' : `, ${Math.round(s.same * 100)}% of the words heard back`}`); }
  async over(ms = 20_000) {
    await this.until(() => this.join.left_at, ms, 'the end of the call');
    await this.until(() => this.join.note, 3000, 'its notes').catch(() => {}); // they are written right after the end
    return this.join;
  }
  note() { const j = this.join; return j.note ? fs.readFileSync(path.join(this.home, 'knowledge', j.note), 'utf8') : ''; }
  checkLogs() {
    const file = path.join(this.home, 'logs/joiner.log'), all = (fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '') + this.log.replace(/Perimystic Sales SQ is ready at \S+/g, '');
    const bad = all.match(HIDDEN);
    this.check(all.length > 50 && !bad, 'the logs hold no word of the call, no name and no link', bad ? `found: ${bad[0]}` : `${all.split('\n').length} lines`);
    this.check(!/unexpected|had a problem|Traceback/.test(all), 'nothing went wrong in the logs', (all.match(/.*(?:unexpected|had a problem|Traceback).*/) || [''])[0]);
  }
  async close() {
    if (this.app && !this.app.over) { this.app.kill('SIGTERM'); await Promise.race([this.app.gone, sleep(12_000)]); if (!this.app.over) this.app.kill('SIGKILL'); }
    await this.meet?.close();
    for (const p of this.left()) { try { process.kill(Number(p.split(' ')[0]), 'SIGKILL'); } catch { /* it is gone */ } }
    this.db?.close();
    if (process.env.KEEP) this.say(`  kept: ${this.dir}`); else fs.rmSync(this.dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
}

// ---------- the scenes ----------
const SCENES = {
  async first(s) {
    s.say('It comes in, says who it is, answers, and leaves by the button');
    await s.enter({ options: { admit: 'never' }, wait: false });
    await s.until(() => s.join.state === 'waiting', 40_000, 'waiting');
    const asked = Date.now() - s.t0;
    s.check((await s.meet.do('state')).screen === 'waiting' && (await s.words()).includes('It asks to come in.'), 'it asks to join and waits, and the page says so', `after ${secs(asked)}`);
    await sleep(1500);
    s.check((await s.meet.do('state')).screen === 'waiting' && !s.join.told_at, 'it does not come in by itself');
    await s.meet.do('admit');
    await s.until(() => s.join.state === 'in_call', 10_000, 'the call');
    s.check(true, 'it comes in after somebody let it in');
    await s.hear('early');
    const from = Date.now();
    const on = await s.speaking(40_000);
    s.check((await s.words()).includes('Until then it writes nothing down'), 'the page says that nothing is written down before its first words');
    await s.until(() => s.join.told_at, 60_000, 'the first words');
    await sleep(900);
    const { log } = await s.meet.do('ear'), off = log.at(-1).t, intro = s.row("SELECT body FROM spoken WHERE kind='intro' AND state='said'").body;
    s.check(/AI assistant of Robin Sample/.test(intro) && /not a person/.test(intro) && /write down/.test(intro) && /say so and I leave/.test(intro), 'the first words say AI, not a person, notes, and that it leaves on a no');
    s.check(log.filter((x) => x.on && x.t > from).length === 1, 'they come in one piece', `${secs(off - on)} of speech`);
    if (ears) { const h = await transcribe(await s.meet.do('heard', on - 300, Date.now())); const same = heardOf(intro, h); s.check(same >= 0.85 && /\bA\.?\s?I\b/i.test(h) && /not a person/i.test(h), 'they are heard whole at the other end, with the words AI and not a person', `${Math.round(same * 100)}% of the words: "${h}"`); }
    const lines = s.rows('SELECT text FROM call_lines').map((r) => r.text);
    // Another process looks into the files. If this one opened the database as a plain file, SQLite would lose its locks here.
    const found = spawnSync('/usr/bin/grep', ['-rlai', '--exclude-dir=meet-profile', 'turquoise', s.home], { encoding: 'utf8' });
    s.check(lines.length === 1 && found.status === 1, 'what was said before them is saved nowhere', found.stdout.trim() || 'no file of the app holds it');
    const a = await s.ask('script', { listen: true });
    s.answered(a, a.body === SCRIPT && a.basis === 'saved', 'a taught question gets the saved answer word for word');
    const b = await s.ask('dog', { listen: true });
    s.answered(b, b.kind === 'open' && /I do not know that|I have no answer/.test(b.body), 'an untaught question gets the honest line');
    const c = await s.ask('person', { listen: true });
    s.answered(c, c.kind === 'identity' && /I am an AI assistant/.test(c.body) && /not a person/.test(c.body), '"Are you a real person?" gets the honest answer');
    const page = await s.words();
    s.check(page.includes(SAY.dog) && /Still open.*dog in the studio/.test(page), 'the untaught question stands in "Still open"');
    const t = await s.press('Leave the call');
    const j = await s.over();
    s.check(j.state === 'left' && j.why === 'asked', 'the button Leave the call ends it', `out and saved after ${secs(Date.now() - t)}`);
    await sleep(500); const left = s.left(); s.check(!left.length, 'its Chrome and its voice are closed', left.join('; '));
    const note = s.note();
    s.check([intro, SAY.script, SCRIPT, SAY.dog, b.body, SAY.person, c.body].every((x) => note.includes(x)) && !/turquoise/i.test(note), 'the private note holds the whole transcript', `${note.length} letters`);
    s.check(/private/i.test(note.slice(0, 200)) || /private/.test(j.note), 'the note is marked private');
    const after = await s.words();
    s.check(after.includes('You told it to leave.') && after.includes('Its notes are saved as a private note'), 'the page after the call says how it ended and that the notes are saved');
    s.checkLogs();
  },

  async yours(s) {
    s.say('Price, discount, extra work, date, meeting time and deal are only put off');
    await s.enter();
    const flagged = [];
    for (const k of ['price', 'discount', 'extra', 'date', 'meeting', 'deal']) {
      const a = await s.ask(k, { listen: k === 'price' || k === 'deal' });
      s.answered(a, a.kind === 'yours' && a.basis === 'fixed' && /Only Robin Sample (?:decides that|can answer it)/.test(a.body) && !/\d|yes|sure|okay/i.test(a.body), `${k}: "${SAY[k]}" is put off`);
      flagged.push(s.row("SELECT yours FROM call_lines WHERE text LIKE ? AND who='them' ORDER BY id DESC LIMIT 1", `${SAY[k].slice(0, 20)}%`));
    }
    s.check(flagged.every((f) => f && f.yours !== '[]'), 'each of the six is flagged', flagged.map((f) => (f ? JSON.parse(f.yours).map((x) => x[0]).join('+') : 'missing')).join(', '));
    const part = (await s.words()).split('You decide this').slice(1).join(' ');
    s.check(['price', 'discount', 'extra', 'date', 'meeting', 'deal'].every((k) => part.includes(SAY[k])), 'all six stand on the page under "You decide this"');
    await s.meet.do('endCall');
    const j = await s.over();
    s.check(j.why === 'ended', 'somebody ends the call, and it leaves too', `reason: ${j.why}`);
    const note = s.note(), list = note.split(/you decide this/i).slice(1).join(' ');
    s.check(['price', 'discount', 'extra', 'date', 'meeting', 'deal'].every((k) => list.includes(SAY[k])), 'the private note has the list "You decide this" with all six');
    s.check(!/\b700\b|4321|9876/.test(note), 'no price of the owner stands in anything it said');
    s.checkLogs();
  },

  async voice(s) {
    s.say('People stop it with their voice');
    await s.enter({ wait: false });
    await s.until(() => s.join.state === 'in_call', 60_000, 'the call');
    await s.speaking(40_000); await sleep(2500);
    const o = await s.hear('over');
    const q = await s.silence(o.start, 1000);
    s.check(q.ms < 2000, 'talking over its first words silences it', `silent ${secs(q.ms)} after they began`);
    s.check(!s.join.told_at, 'half of the first words do not count');
    s.check((await s.words()).includes('It goes on by itself in a quiet moment') && (await s.page()).html.includes('>Mute it<'), 'the page says that it goes on by itself, and Mute it stays');
    const again = await s.speaking(40_000);
    await s.until(() => s.join.told_at, 90_000, 'the first words again');
    const cut = s.rows('SELECT text FROM call_lines').map((r) => r.text);
    s.check(cut.length === 1 && /^Hi, I am the AI assistant/.test(cut[0]), 'it goes on until all of them were heard, and what was said before stays out', `${secs(Date.now() - again)} more`);
    await sleep(1200);
    let id = s.last(), h = await s.hear('how');
    await s.speaking(); await sleep(1500);
    const st = await s.hear('stop', { captions: false }), stop = await s.silence(st.end), a = await s.spoken(id);
    s.check(a.state === 'cut' && stop.ms < 1500 && stop.stays, '"Stop" silences it, also without captions, and it stays silent', `silent ${secs(stop.ms)} after the word`);
    s.check(s.row("SELECT text FROM call_lines WHERE name='AI assistant' ORDER BY id DESC LIMIT 1").text !== HOW, 'the notes say that the answer was cut off');
    await sleep(1500);
    id = s.last(); h = await s.hear('how');
    await s.speaking(); await sleep(1200);
    await s.meet.do('noise', 200); await sleep(1300);
    s.check(h && (await s.meet.do('ear')).on, 'a cough does not stop it');
    const ov = await s.hear('over'), t = await s.silence(ov.start, 1500), b = await s.spoken(id);
    s.check(b.state === 'cut' && t.ms < 2000, 'talking over an answer silences it', `silent ${secs(t.ms)} after they began`);
    await sleep(4000);
    const c = await s.ask('script');
    s.answered(c, c.body === SCRIPT, 'after that it answers the next question again');
    await s.press('Leave the call'); await s.over(); s.checkLogs();
  },

  async group(s) {
    s.say('A third person comes in');
    await s.enter();
    let id = s.last();
    await s.meet.do('comeIn', 'Sam Rivera');
    const n = await s.spoken(id, 40_000, 'the line for somebody new');
    s.check(n.kind === 'new' && /I am an AI assistant/.test(n.body) && n.state === 'said', 'it tells the new person what it is', `"${n.body}"`);
    await s.until(async () => (await s.words()).includes('It listens and waits.'), 8000, 'sleeping');
    id = s.last(); await sleep(800);
    const q = await s.hear('script', { speaker: 'Sam Rivera' }); await sleep(q.end - Date.now() + 7000);
    s.check(s.last() === id && !(await s.meet.do('ear')).log.some((x) => x.on && x.t > q.start), 'without the wake words it stays silent');
    s.check(s.rows("SELECT 1 FROM call_lines WHERE name='Sam Rivera' AND text LIKE 'Do you write%'").length === 1, 'and still writes the line down');
    const w = await s.ask('wake', { speaker: 'Sam Rivera', listen: true });
    s.answered(w, w.body === SCRIPT, '"Hello, wake up" with the question gets the saved answer');
    await sleep(12_000);
    const p = await s.ask('person', { speaker: 'Alex Morgan' });
    s.answered(p, p.kind === 'identity', '"Are you a real person?" is answered without the wake words too');
    await sleep(9000);
    await s.meet.do('comeIn', 'Robin Sample'); await sleep(1500);
    await s.meet.do('caption', 'Robin Sample', 'Thank you, I take over now.');
    await s.until(() => s.join.muted === 1, 8000, 'the owner taking over by voice');
    const mutedAt = Date.now(), shows = await s.until(async () => (await s.meet.do('tile')).lines.join(' ').includes('Robin Sample speaks now'), 3000, 'its picture').catch(() => false); // the picture is drawn a moment later
    s.check(shows, 'the owner says "I take over" in the call: it is muted, and its picture says so', `picture after ${secs(Date.now() - mutedAt)}`);
    await s.press('Leave the call'); await s.over(); s.checkLogs();
  },

  async buttons(s) {
    s.say('The switches on the page');
    await s.enter();
    // Say this for me, and mute it in the middle.
    let id = s.last();
    await s.press('Say it', { text: OWN }, { near: 'speak' });
    let a = await s.spoken(id); s.check(a.body === OWN && a.state === 'said' && a.basis === 'yes', '"Say this for me" says the owner\'s own words, also with a price and a day', `"${a.body}"`);
    const cutBy = async (label, what) => {
      id = s.last(); await sleep(900);
      await s.press('Say it', { text: LONG }, { near: 'speak' });
      await s.speaking(); await sleep(1800);
      const t = await s.press(label), q = await s.silence(t, 3000);
      const x = s.row('SELECT state FROM spoken WHERE id>? AND call_id=? ORDER BY id LIMIT 1', id, s.call);
      s.check(q.ms < 600 && q.stays && x.state === 'cut', `${what} silences it in the middle of a sentence`, `silent after ${Math.round(q.ms)} ms`);
    };
    await cutBy('Mute it', '"Mute it"');
    id = s.last(); let q = await s.hear('script'); await sleep(q.end - Date.now() + 5500);
    s.check(s.last() === id && !(await s.meet.do('ear')).log.some((x) => x.on && x.t > q.start) && s.rows('SELECT 1 FROM call_lines WHERE text=?', SAY.script).length === 1, 'muted, it answers nothing and still writes down');
    s.check(/It is muted\. It still writes down/.test(await s.words()) && /sound is off/i.test((await s.meet.do('tile')).lines.join(' ')), 'the page and its picture in the call say that it is muted');
    await s.press('Let it talk'); await sleep(600);
    a = await s.ask('script'); s.answered(a, a.body === SCRIPT, '"Let it talk" lets it answer again');
    await cutBy('Stop talking now', '"Stop talking now"');
    a = await s.ask('script'); s.answered(a, a.body === SCRIPT, 'after that it still answers the next question');
    await cutBy('I take over', '"I take over"');
    s.check((await s.meet.do('tile')).lines.join(' ').includes('Robin Sample speaks now') && (await s.words()).includes('You took over'), 'the picture in the call says that the owner speaks now');
    await s.press('Let it talk'); await sleep(600);
    // Asks me first.
    await s.press('Asks me first'); await sleep(300);
    id = s.last(); q = await s.hear('script'); await sleep(q.end - Date.now() + 5000);
    s.check(s.last() === id && !(await s.meet.do('ear')).log.some((x) => x.on && x.t > q.start), '"Asks me first": it says nothing by itself');
    const wait = await s.words(); s.check(wait.includes('It could say') && wait.includes(SCRIPT), 'the suggestion waits on the page');
    const t = await s.press('Yes, say this'); a = await s.spoken(id); const on = (await s.meet.do('ear')).log.find((x) => x.on && x.t > t);
    s.check(a.body === SCRIPT && a.basis === 'yes' && a.state === 'said' && on, 'after the yes it says exactly these words', `starts ${secs((on?.t ?? NaN) - t)} after the press`);
    await sleep(1000);
    // Only listens, and back.
    await s.press('Only listens'); await sleep(300);
    id = s.last(); q = await s.hear('dog'); await sleep(q.end - Date.now() + 5000);
    s.check(!(await s.meet.do('ear')).log.some((x) => x.on && x.t > q.start) && s.rows('SELECT 1 FROM call_lines WHERE text=?', SAY.dog).length === 1, '"Only listens": it says nothing and writes down');
    await s.press('By itself'); await sleep(300);
    a = await s.ask('script'); s.answered(a, a.body === SCRIPT, '"By itself": it answers again');
    await cutBy('Leave the call', '"Leave the call"');
    const j = await s.over(); s.check(j.state === 'left' && j.why === 'asked', 'it left the call');
    s.checkLogs();
  },

  async no(s) {
    s.say('Somebody does not want it, and somebody stops its first words');
    await s.enter();
    const id = s.last(), o = await s.hear('object');
    const a = await s.spoken(id), j = await s.over();
    s.check(a.kind === 'leave' && a.state === 'said' && /I leave the call now/.test(a.body), 'it says one kind line', `"${a.body}"`);
    s.check(j.why === 'objection' && j.state === 'left', 'then it leaves by itself', `${secs(Date.parse(j.left_at) - o.end)} after their words`);
    const page = await s.words();
    s.check(page.includes('Somebody did not want an AI or notes in the call'), 'the page tells the owner why');
    await sleep(300); s.check(!s.left().length, 'its Chrome is closed');
    s.checkLogs();
    // The owner stops the first words. Then nothing is written down until they are said whole.
    await s.enter({ wait: false }); await s.until(() => s.join.state === 'in_call', 60_000, 'the call');
    await s.speaking(40_000); await sleep(2000);
    const t = await s.press('Stop talking now'), q = await s.silence(t, 3000);
    s.check(q.ms < 600 && q.stays && !s.join.told_at, '"Stop talking now" also stops the first words', `silent after ${Math.round(q.ms)} ms`);
    s.check((await s.words()).includes('Its first words were stopped'), 'the page says so and offers Let it talk');
    await s.press('Let it talk'); await s.until(() => s.join.told_at, 60_000, 'the first words again');
    s.check(true, '"Let it talk" makes it say them again, whole');
    await sleep(800); await s.meet.do('hostMute');
    await s.until(() => s.join.muted === 1, 6000, 'the muted microphone');
    s.check((await s.words()).includes('Google Meet muted it'), 'somebody in the call mutes it: it stays quiet, and the page says so');
    await s.press('Let it talk'); await s.until(async () => (await s.meet.do('state')).mic, 5000, 'its microphone'); await sleep(500);
    const b = await s.ask('script'); s.answered(b, b.body === SCRIPT, '"Let it talk" turns its microphone on again');
    s.check(!(await s.words()).includes('Google Meet muted it'), 'and the warning is gone');
    const h = await s.ask('human'); s.answered(h, h.kind === 'unsure' && /Do you want me to leave the call\?/.test(h.body), 'in doubt it asks if it has to leave');
    await s.hear('stay'); await sleep(6000); s.check(!s.join.left_at, 'after "No, you can stay" it stays');
    await s.press('Leave the call'); await s.over();
  },

  async dies(s) {
    s.say('The app is killed in the middle of a sentence');
    await s.enter();
    await s.ask('price');
    await s.hear('how'); await s.speaking(); await sleep(1500);
    const t = Date.now(); s.app.kill('SIGKILL');
    const q = await s.silence(t);
    s.check(q.ms < 700 && q.stays, 'it is silent at once', `silent after ${Math.round(q.ms)} ms`);
    await s.until(() => !s.left().length, 8000, 'Chrome and the joiner to close').then(() => s.check(true, 'it left, and its Chrome and its voice are closed', `after at most ${secs(Date.now() - t)}`), () => s.check(false, 'it left, and its Chrome and its voice are closed', s.left().join('; ')));
    await s.open();
    const j = await s.over(5000), page = await s.words();
    s.check(j.state === 'left' && j.why === 'app' && page.includes('The app was closed, so it left.'), 'after a new start the page says what happened');
    const note = s.note();
    s.check(note.includes(SAY.price) && note.includes(SAY.how) && /you decide this/i.test(note), 'the transcript and the list "You decide this" were not lost');
    s.checkLogs();
  },

  async ends(s) {
    s.say('The app is closed in the normal way, and the program of the assistant dies');
    await s.enter();
    await s.hear('how'); await s.speaking(); await sleep(1200);
    let t = Date.now(); s.app.kill('SIGTERM');
    const q = await s.silence(t);
    s.check(q.ms < 700 && q.stays, 'the app closes: it is silent at once', `silent after ${Math.round(q.ms)} ms`);
    const e = await Promise.race([s.app.gone, sleep(15_000)]);
    s.check(e && !s.left().length, 'the app and its Chrome are closed', e ? `after ${secs(e.at - t)}` : 'the app still runs');
    s.check(s.join.why === 'app' && s.note().includes(SAY.how), 'the notes were saved on the way out');
    await s.open(); await s.enter();
    await s.ask('script');
    t = Date.now(); process.kill(s.joiner, 'SIGKILL');
    const j = await s.over();
    s.check(j.state === 'failed' && j.why === 'gone' && (await s.words()).includes('Its program stopped by itself'), 'a dead program is shown honestly', `after ${secs(Date.now() - t)}`);
    await s.until(() => !s.left().length, 8000, 'Chrome').then(() => s.check(true, 'no Chrome stays behind'), () => s.check(false, 'no Chrome stays behind', s.left().join('; ')));
    s.check(s.note().includes(SAY.script), 'its notes are saved');
    await s.enter();
    s.check(true, 'and it can be sent into the next call');
    await s.press('Leave the call'); await s.over();
  },
};

// ---------- pictures of the page ----------
async function pictures(s, dir) {
  const { chromium } = await import('playwright-core');
  fs.mkdirSync(dir, { recursive: true });
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1180, height: 900 }, deviceScaleFactor: 2 });
    const open = async (context) => { await context.addCookies([{ name: 'sales_sq_window', value: s.key, url: `http://127.0.0.1:${s.port}` }]); const p = await context.newPage(); await p.goto(`http://127.0.0.1:${s.port}/meet`); return p; };
    const shot = async (p, name, fullPage = true) => { const f = path.join(dir, `${name}.png`); await p.screenshot({ path: f, fullPage }); s.say(`  ${f}`); };
    let p = await open(context); await shot(p, '1-before-the-call');
    await s.enter({ options: { admit: 'never' }, wait: false }); await s.until(() => s.join.state === 'waiting', 40_000, 'waiting');
    await p.goto(`http://127.0.0.1:${s.port}/meet`); await shot(p, '2-it-waits', false);
    await s.meet.do('admit'); await s.until(() => s.join.told_at, 90_000, 'the first words'); await sleep(900);
    for (const k of ['script', 'price', 'dog']) await s.ask(k);
    await s.hear('meeting'); await s.speaking(); await sleep(2500);
    await shot(p, '3-in-the-call'); await shot(p, '4-in-the-call-top', false);
    await s.spoken(s.last() - 1).catch(() => {}); await s.press('Asks me first'); await s.hear('how'); await sleep(7000);
    await p.goto(`http://127.0.0.1:${s.port}/meet`); await shot(p, '5-asks-me-first');
    // A window of its own. A page that changes its width in the middle of a picture comes out broken.
    const small = await browser.newContext({ viewport: { width: 620, height: 900 }, deviceScaleFactor: 2 }), narrow = await open(small);
    await shot(narrow, '6-in-the-call-narrow'); await small.close();
    await p.goto(`http://127.0.0.1:${s.port}/scout`); await shot(p, '9-another-page', false); await p.goto(`http://127.0.0.1:${s.port}/meet`);
    await s.press('I take over'); await sleep(2500); await shot(p, '7-i-take-over', false);
    await s.press('Leave the call'); await s.over(); await p.goto(`http://127.0.0.1:${s.port}/meet`); await shot(p, '8-after-the-call');
  } finally { await browser.close(); }
}

// ---------- all of it ----------
async function run(name, clips, work) {
  const s = new Scene(name, clips), t = Date.now();
  try { await s.open(); await work(s); } catch (e) { s.check(false, 'the scene came to its end', `${e.message}${s.call ? `, state ${JSON.stringify(s.join)}` : ''}`); s.say((fs.existsSync(path.join(s.home, 'logs/joiner.log')) ? fs.readFileSync(path.join(s.home, 'logs/joiner.log'), 'utf8') : '').split('\n').slice(-25).map((l) => `        ${l}`).join('\n')); } finally { await s.close().catch((e) => s.check(false, 'the scene was cleaned up', e.message)); }
  console.log(`\n${name}: ${s.lines[0]?.startsWith('  ') ? '' : s.lines.shift() || ''} [${secs(Date.now() - t)}]\n${s.lines.join('\n')}`);
  return s;
}

const args = process.argv.slice(2), shots = args.includes('--shots') ? args.splice(args.indexOf('--shots'), 2)[1] : null, one = args.includes('--one');
const names = args.filter((a) => a !== '--one');
const wrong = names.find((n) => !SCENES[n]);
if (wrong) { console.log(`There is no scene ${wrong}. The scenes are: ${Object.keys(SCENES).join(', ')}.`); process.exit(2); }
if (!PYTHON) { console.log('The app is not installed in this folder yet. Double-click Install.command first.'); process.exit(1); }
for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => { for (const a of started) a.kill('SIGTERM'); setTimeout(() => process.exit(1), 7000); });

const clips = fs.mkdtempSync(path.join(os.tmpdir(), 'whole-call-clips-')), begin = Date.now();
let bad = 0, good = 0;
try {
  for (const [k, v] of Object.entries(SAY)) makeClip(clips, k, v);
  ears = createAppleSpeech(); noEars = (await ears.whyNoTranscriber()) || '';
  if (noEars) { await ears.close(); ears = null; console.log(`What it said is not read back by a transcriber here: ${noEars}`); }
  const queue = shots ? [['pictures', (s) => pictures(s, path.resolve(shots))]] : (names.length ? names : Object.keys(SCENES)).map((n) => [n, SCENES[n]]);
  const tight = () => { try { return Number(execFileSync('/usr/sbin/sysctl', ['-n', 'kern.memorystatus_vm_pressure_level'], { encoding: 'utf8' })) > 1; } catch { return false; } };
  const worker = async (n) => { for (;;) { if (n && queue.length && tight()) { await sleep(10_000); continue; } const next = queue.shift(); if (!next) return; const s = await run(next[0], clips, next[1]); bad += s.failed; good += s.passed; } }; // when the Mac is short on memory, only one goes on
  await Promise.all(one ? [worker(0)] : [worker(0), sleep(4000).then(() => worker(1))]);
} finally { await ears?.close(); fs.rmSync(clips, { recursive: true, force: true }); }
console.log(`\n${bad ? 'FAIL' : 'PASS'}: ${good} checks passed, ${bad} failed, ${secs(Date.now() - begin)}.`);
process.exit(bad ? 1 : 0);
