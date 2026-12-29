// Starts the assistant's own window of Google Chrome (the normal Chrome, with its own profile folder)
// and puts the page scripts into it. Both scripts report through window.__meetbotEvent -> onEvent.
// captions.js sends { type: 'caption', speaker, text, blockKey, t } once it is started (meet.mjs, enableCaptions).
import fs from 'node:fs';
import { chromium } from 'playwright-core';
import { problem } from './meet.mjs';

const bridgeSrc = fs.readFileSync(new URL('./bridge.js', import.meta.url), 'utf8');
const captionsSrc = fs.readFileSync(new URL('./captions.js', import.meta.url), 'utf8');

// botConfig: { tile: { title, line }, stopPhrase, playbackLatency }. The card always says that it is an AI.
// test: true never touches the macOS Keychain. Only the tests and the pretend Meet page use it.
export async function launchBrowser({ profileDir, headless = false, mute = true, test = false, botConfig = {}, onAudio, onEvent, size = { width: 1000, height: 720 } }) {
  fs.mkdirSync(profileDir, { recursive: true, mode: 0o700 });
  const args = [
    '--autoplay-policy=no-user-gesture-required',
    '--use-fake-ui-for-media-stream',            // never stop at a question about the microphone or camera
    '--disable-blink-features=AutomationControlled',
    '--no-first-run', '--no-default-browser-check', '--lang=en-US',
    '--disable-features=Translate,MediaRouter',
    '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows',
  ];
  // The call is not played out of the speakers. Without the second switch Chrome times all sound by the speakers, and
  // macOS stops those when the screen is locked: the assistant would go deaf and silent in the middle of a call.
  if (mute) args.push('--mute-audio', '--disable-audio-output');
  const ignoreDefaultArgs = ['--enable-automation'];
  // By default Playwright hides the Keychain from Chrome. Then a profile that was signed in with the normal Chrome looks signed out.
  if (!test) ignoreDefaultArgs.push('--use-mock-keychain', '--password-store=basic');
  if (!mute) ignoreDefaultArgs.push('--mute-audio');
  let context;
  try {
    context = await chromium.launchPersistentContext(profileDir, {
      channel: 'chrome', headless, args, ignoreDefaultArgs,
      // The joiner leaves the call by itself when it is told to stop. Playwright must not race it.
      handleSIGINT: false, handleSIGTERM: false, handleSIGHUP: false,
      viewport: size, bypassCSP: true, permissions: ['microphone', 'camera'],
    });
  } catch (e) {
    // No Chrome on this Mac, or the sign-in window still has this profile open.
    throw problem('chrome', 'Google Chrome did not start', e);
  }
  try {
    await context.exposeBinding('__meetbotAudio', (_src, b64) => onAudio && onAudio(b64));
    await context.exposeBinding('__meetbotEvent', (_src, ev) => onEvent && onEvent(ev));
    await context.addInitScript({ content: `window.__meetbotConfig = ${JSON.stringify(botConfig)};\n${bridgeSrc}` });
    await context.addInitScript({ content: captionsSrc });
    const page = context.pages()[0] || (await context.newPage());
    return { context, page };
  } catch (e) {
    await context.close().catch(() => {});
    throw problem('chrome', 'Google Chrome closed while it was starting', e);
  }
}
