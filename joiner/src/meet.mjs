// The screens of Google Meet: join, notice the end of the call, leave.
// Meet changes its words now and then. So everything is found by the text that is shown or by the accessible
// name, with several variants, and every wait has an end.
//
// Every error that comes out of here has err.code, one of the codes of the wire:
//   signin   the page asks for a Google account        guest    Meet shows "Continue as guest". This is never clicked
//   denied   somebody said no, or Meet lets nobody in   timeout  nobody let it in
//   ended    the call is over                           closed   the Chrome window was closed
//   link     no Meet link, or Meet does not know it     asked    it was told to stop while it was joining
//   error    anything else, for example no internet
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function problem(code, message, cause) {
  const e = new Error(message, cause ? { cause } : undefined);
  e.code = code;
  return e;
}

const RX = {
  // Only the start has to fit: Meet says "Join now without camera", "Ask to join anyway" and so on. Never the join with a phone.
  join: /^(join now|ask to join|join the call now|join here too|join anyway)(?![^]*\bphone\b)/i,
  // Never clicked. "Switch here" would take the call away from the owner's other device. "Continue as guest" means
  // that the profile is not signed in, or that Meet wants a guest to agree to its terms.
  never: /^(switch here|present|continue without microphone and camera|continue as guest)/i,
  guest: /^continue as guest\b/i,
  guestText: /continue as guest/i,
  dismiss: /^(got it|dismiss|close|close dialog|no thanks|not now|ok|okay)$/i,
  nameBox: /^(your name|enter your name|what.?s your name\??)$/i,
  micOn: /turn on microphone/i,
  camOn: /turn on camera/i,
  leave: /leave call/i,
  waiting: /asking to be (let in|admitted)|waiting for the host to let you in|please wait until a meeting host|someone in the call will let you in|you'll join the call when someone lets you in|waiting for the host/i,
  denied: /you can't join this (video )?call|denied your request|ask to join again|your request to join was (denied|declined)|you've been removed|you were removed|you can't create a meeting yourself|you're not allowed to join/i,
  noAnswer: /no one responded to your request/i,
  over: /meeting has ended|this call has ended/i,
  badLink: /check your meeting code|invalid video call name/i,
  // Meet really asks for an account. The guest screen has a "Sign in" link too, so the link alone does not count.
  signIn: /sign in to join|to join, sign in|you need to sign in|sign in with your google account|use your google account to join/i,
  signInLink: /^sign in$/im,
  ended: /you left the meeting|meeting ended|call ended|you've left the call|you've been removed|you were removed|the call has ended|meeting has ended|everyone left|return to home screen|rejoin/i,
  alone: /you're the only one here|no one else is here/i,
};

const MEET_LINK = /^https:\/\/meet\.google\.com\/([a-z]{3}-[a-z]{4}-[a-z]{3})\/?(?:[?#].*)?$/i;
const TEST_LINK = /^http:\/\/127\.0\.0\.1:\d{1,5}\/(?:\?[^#]*)?$/;

// The only two places that are ever opened: a real Meet code, or the pretend Meet page on this Mac when test is true.
// Returns the clean address. Whatever else stands in the link is dropped.
export function checkLink(link, { test = false } = {}) {
  const s = String(link || '').trim();
  if (test) {
    if (TEST_LINK.test(s)) return s;
  } else {
    const m = s.match(MEET_LINK);
    if (m) return `https://meet.google.com/${m[1].toLowerCase()}`;
  }
  throw problem('link', 'This is not a Meet link that may be opened');
}

async function visible(locator) {
  try { return await locator.first().isVisible({ timeout: 300 }); } catch { return false; }
}
async function bodyText(page) {
  try { return (await page.locator('body').innerText({ timeout: 2000 })).replace(/[\u2018\u2019]/g, "'"); } catch { return ''; }
}
const leaveButton = (page) => page.getByRole('button', { name: RX.leave });
// A dialog can hide the buttons behind it from the accessible names, so the label is asked too.
const inCall = async (page) => (await visible(leaveButton(page))) || visible(page.locator('button[aria-label*="Leave call" i]'));

// Opens the link and gets into the call. Resolves with 'in_call', or throws an error with err.code.
// onStatus(state) gets 'joining', 'waiting' or 'in_call'. signal: an AbortSignal that stops the joining.
export async function joinMeet(page, link, { name = 'AI assistant', test = false, timeoutMs = 10 * 60_000, onStatus = () => {}, signal = null } = {}) {
  const u = new URL(checkLink(link, { test }));
  u.searchParams.set('hl', 'en');
  const stopped = () => {
    if (signal && signal.aborted) throw problem('asked', 'Told to stop while joining');
    if (page.isClosed()) throw problem('closed', 'The Chrome window was closed');
  };
  stopped();
  try { await page.goto(u.toString(), { waitUntil: 'domcontentloaded', timeout: 60_000 }); } catch (e) {
    stopped();
    throw problem('error', 'The Meet page did not open', e);
  }
  const started = Date.now(), end = started + timeoutMs;
  let clicks = 0, lastClick = 0, guestSince = 0, elsewhereSince = 0, lastState = '';
  const state = (s) => { if (s !== lastState) { lastState = s; onStatus(s); } };
  while (Date.now() < end) {
    stopped();
    // Google sent the page somewhere else: to its sign-in page, or to the start page because it does not know the code.
    let at = null;
    try { at = new URL(page.url()); } catch {}
    if (at && at.hostname === 'accounts.google.com') throw problem('signin', 'Google asks for a sign in');
    if (at && (at.hostname !== u.hostname || at.pathname !== u.pathname)) {
      elsewhereSince = elsewhereSince || Date.now();
      if (Date.now() - elsewhereSince > 5000) throw problem('link', 'Meet opened another page');
      await sleep(500);
      continue;
    }
    elsewhereSince = 0;

    const text = await bodyText(page), waiting = RX.waiting.test(text);
    // The waiting screen can have a "Leave call" button too. In the call the People button has a number.
    if (await inCall(page) && (!waiting || (await peopleCount(page)) != null)) {
      state('in_call');
      await dismissAll(page);
      return 'in_call';
    }
    if (waiting) { state('waiting'); await sleep(1000); continue; }
    if (RX.badLink.test(text)) throw problem('link', 'Meet does not know this code');
    if (RX.over.test(text)) throw problem('ended', 'The meeting is over');
    if (RX.noAnswer.test(text)) throw problem('timeout', 'Nobody answered the request to join');
    if (RX.denied.test(text)) throw problem('denied', 'Meet did not let it in');
    // The guest screen is never clicked. It has to be there for 2.5 s, so a page that still loads the account does not count.
    if (await visible(page.getByRole('button', { name: RX.guest }))) {
      guestSince = guestSince || Date.now();
      if (Date.now() - guestSince >= 2500) {
        throw RX.signIn.test(text) ? problem('signin', 'This meeting needs a signed-in account') : problem('guest', 'Meet only offers to go on as a guest');
      }
      await sleep(500);
      continue;
    }
    guestSince = 0;
    await dismissAll(page);
    // The name, if Meet asks for one.
    const box = page.getByRole('textbox', { name: RX.nameBox });
    if (await visible(box)) { const v = await box.first().inputValue().catch(() => ''); if (!v) await box.first().fill(name).catch(() => {}); }
    // The microphone has to be on so it can speak. The camera shows the card that says it is an AI.
    for (const rx of [RX.micOn, RX.camOn]) {
      const b = page.getByRole('button', { name: rx });
      if (await visible(b)) await b.first().click({ timeout: 2000 }).catch(() => {});
    }
    // When the Mac is busy, a click is sometimes lost and the page stays where it is.
    // So click again if the button is still there after 6 s, at most 5 times.
    const btn = page.getByRole('button', { name: RX.join });
    if (await visible(btn)) {
      if (clicks < 5 && Date.now() - lastClick > (clicks ? 6000 : 0)) {
        stopped();
        await btn.first().click({ timeout: 5000 }).catch(() => {});
        clicks++; lastClick = Date.now();
        state('joining');
        await sleep(1000);
        continue;
      }
    } else if (!clicks) {
      if (RX.signIn.test(text)) throw problem('signin', 'This meeting needs a signed-in account');
      // Only a "Sign in" link counts when nothing else came up for 20 s.
      if (RX.signInLink.test(text) && Date.now() - started > 20_000) throw problem('signin', 'Meet shows no way in without a sign in');
    }
    state('joining');
    await sleep(700);
  }
  throw problem('timeout', 'It did not get into the call in time');
}

// Turns the captions of Meet on and starts captions.js. Returns true when they are on.
// The page script tries the button and the key 'c' itself. If Meet ignores those, a real key press and a
// real click are tried from here.
export async function enableCaptions(page, { attempts = 3, tries = 10 } = {}) {
  const pageStart = (n) => page.evaluate((k) => (window.__meetbotCaptions ? window.__meetbotCaptions.start({ tries: k }) : false), n).catch(() => false);
  const isOn = () => page.evaluate(() => !!(window.__meetbotCaptions && window.__meetbotCaptions.isOn())).catch(() => false);
  if (await pageStart(tries)) return true;
  for (let i = 0; i < attempts && !page.isClosed(); i++) {
    await page.keyboard.press('Escape').catch(() => {});
    if (!(await isOn())) await page.keyboard.press('c').catch(() => {});
    await sleep(1500);
    if (!(await isOn())) {
      const b = page.locator('button[aria-label="Captions and translation"][aria-pressed="false"], button[aria-label^="Turn on captions" i]').first();
      if (await b.isVisible({ timeout: 500 }).catch(() => false)) { await b.click({ timeout: 2000 }).catch(() => {}); await sleep(1500); }
    }
    if (await pageStart(1)) return true;
  }
  return false;
}

// Picks the language of the captions in the settings of Meet, for Indian English or Hindi. With English nothing is touched.
// Returns true when it was picked. When Meet looks different, or after the time limit, everything stays as it was.
// It was tried only on a pretend page.
const LANGUAGE = { 'en-IN': /^English \(India\)/i, 'hi-IN': /^Hindi\b/i };
export async function captionLanguage(page, hears, { limitMs = 15_000 } = {}) {
  if (!LANGUAGE[hears]) return false;
  const until = Date.now() + limitMs;
  const press = async (role, name, open = false) => {
    while (Date.now() < until && !page.isClosed()) {
      const b = page.getByRole(role, { name }).first();
      if (await b.isVisible().catch(() => false)) { if (await b.click({ timeout: 2000 }).then(() => true, () => false)) return true; }
      if (open) return false;
      await sleep(300);
    }
    return false;
  };
  const box = /language of the meeting|(?:meeting|spoken|captions?) language/i;
  // The list of languages can stand next to the captions already. If not, it is in the caption settings.
  const listed = await press('combobox', box, true) || (await press('button', /caption settings/i) && await press('combobox', box));
  const done = listed && await press('option', LANGUAGE[hears]);
  // A list and a window of settings can both be open, and they would cover the buttons of the call.
  for (let i = 0; i < 2; i++) await page.keyboard.press('Escape').catch(() => {});
  return done;
}

async function dismissAll(page) {
  for (let i = 0; i < 3; i++) {
    const b = page.getByRole('button', { name: RX.dismiss });
    if (!(await visible(b))) return;
    await b.first().click({ timeout: 1500 }).catch(() => {});
    await sleep(300);
  }
}

// Resolves with a code when the call is over for the assistant: 'closed', 'too_long', 'ended' or 'alone'.
export async function watchCall(page, { aloneMinutes = 3, maxMinutes = 120, pollMs = 4000 } = {}) {
  const start = Date.now();
  let aloneSince = 0;
  for (;;) {
    await sleep(pollMs);
    if (page.isClosed()) return 'closed';
    if (Date.now() - start > maxMinutes * 60_000) return 'too_long';
    if (!(await inCall(page))) {
      if (RX.ended.test(await bodyText(page))) return 'ended';
      await sleep(Math.min(pollMs, 4000)); // Meet draws its buttons again now and then
      if (page.isClosed()) return 'closed';
      if (!(await inCall(page))) return 'ended';
      continue;
    }
    // The number counts first. The text is only asked when there is no number, because captions can hold the same words.
    const n = await peopleCount(page);
    if (n != null ? n <= 1 : RX.alone.test(await bodyText(page))) {
      aloneSince = aloneSince || Date.now();
      if (Date.now() - aloneSince >= aloneMinutes * 60_000) return 'alone';
    } else aloneSince = 0;
  }
}

// How many people are in the call, the assistant included. null when Meet does not show it.
export async function peopleCount(page) {
  try {
    const b = page.locator('button[aria-label^="People"]').first();
    if (!(await b.isVisible({ timeout: 300 }))) return null;
    const m = ((await b.getAttribute('aria-label', { timeout: 1000 })) || '').match(/People.*?(\d+)/);
    return m ? Number(m[1]) : null;
  } catch { return null; }
}

// True when Meet shows that the microphone of the assistant is off.
export async function micIsOff(page) { return visible(page.getByRole('button', { name: RX.micOn })); }

// Meet sometimes mutes people in a large call. Turns the microphone on again. True when it had to.
export async function ensureMicOn(page) {
  const b = page.getByRole('button', { name: RX.micOn });
  if (await visible(b)) { await b.first().click({ timeout: 2000 }).catch(() => {}); await sleep(400); return true; }
  return false;
}

// Waits until at least one other person is in the call.
export async function waitForOthers(page, { timeoutMs = 30 * 60_000, pollMs = 1500 } = {}) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end && !page.isClosed()) {
    const n = await peopleCount(page);
    if (n != null && n > 1) return true;
    await sleep(pollMs);
  }
  return false;
}

export async function leaveMeet(page) {
  if (page.isClosed()) return;
  if (!(await visible(leaveButton(page)))) await dismissAll(page);
  const b = leaveButton(page);
  if (await visible(b)) { await b.first().click({ timeout: 3000 }).catch(() => {}); await sleep(1000); }
}

export const _RX = RX;
