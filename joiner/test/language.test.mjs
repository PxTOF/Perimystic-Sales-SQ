// The language of the captions, with a pretend page. No browser and no Meet.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { captionLanguage } from '../src/meet.mjs';

// A pretend page: each step shows the next buttons, like the settings of Meet.
function page(shows) {
  const p = { clicked: [], keys: [], open: new Set(shows.start) };
  p.isClosed = () => false;
  p.keyboard = { press: async (k) => { p.keys.push(k); } };
  p.getByRole = (role, { name }) => {
    const hit = () => [...p.open].find((x) => x.startsWith(`${role}:`) && name.test(x.slice(role.length + 1)));
    return { first: () => ({ isVisible: async () => !!hit(), click: async () => { const x = hit(); p.clicked.push(x); for (const y of shows[x] || []) p.open.add(y); } }) };
  };
  return p;
}
const LIST = ['option:English', 'option:English (UK)', 'option:English (India)', 'option:Hindi (India)'];

test('it picks Hindi or Indian English, next to the captions or in the settings', async () => {
  const near = page({ start: ['combobox:Meeting language'], 'combobox:Meeting language': LIST });
  assert.equal(await captionLanguage(near, 'hi-IN'), true);
  assert.deepEqual(near.clicked, ['combobox:Meeting language', 'option:Hindi (India)']);
  const deep = page({ start: ['button:Open caption settings'], 'button:Open caption settings': ['combobox:Language of the meeting'], 'combobox:Language of the meeting': LIST });
  assert.equal(await captionLanguage(deep, 'en-IN'), true);
  assert.equal(deep.clicked.at(-1), 'option:English (India)');
  assert.deepEqual(deep.keys, ['Escape', 'Escape'], 'nothing may stay open over the buttons of the call');
});
test('with English nothing is touched, and a page that looks different ends soon', async () => {
  const calm = page({ start: ['combobox:Meeting language'] });
  assert.equal(await captionLanguage(calm, 'en-US'), false);
  assert.deepEqual([calm.clicked, calm.keys], [[], []]);
  const odd = page({ start: ['button:Leave call'] }), from = Date.now();
  assert.equal(await captionLanguage(odd, 'hi-IN', { limitMs: 400 }), false);
  assert.ok(Date.now() - from < 2000 && !odd.clicked.length);
});
