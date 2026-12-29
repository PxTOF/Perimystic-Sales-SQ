// The last step of joiner/setup.sh: loads every part one time. No page is opened and no sound is played.
//   node check-parts.mjs <models> <speech helper>
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { chromium } from 'playwright-core';
import sherpa from 'sherpa-onnx-node';
import { SmartTurn } from '@micdrop/smart-turn';
import { NodeSmartTurnModel } from '@micdrop/smart-turn/node';
import { createAppleSpeech, bestVoice, listVoices } from '../src/apple.mjs';

const [models, helper] = process.argv.slice(2);
const kws = path.join(models, 'kws/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01');
const end = 'epoch-12-avg-2-chunk-16-left-64.int8.onnx';

if (!chromium) throw new Error('playwright-core did not load');

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'check-parts-'));
process.once('exit', () => fs.rmSync(tmp, { recursive: true, force: true }));
fs.writeFileSync(path.join(tmp, 'words.txt'), '▁HE LL O ▁WORLD\n');
new sherpa.KeywordSpotter({
  featConfig: { sampleRate: 16000, featureDim: 80 },
  modelConfig: {
    transducer: { encoder: path.join(kws, `encoder-${end}`), decoder: path.join(kws, `decoder-${end}`), joiner: path.join(kws, `joiner-${end}`) },
    tokens: path.join(kws, 'tokens.txt'), numThreads: 1, provider: 'cpu', debug: 0,
  },
  maxActivePaths: 4, numTrailingBlanks: 1, keywordsScore: 1, keywordsThreshold: 0.25,
  keywordsFile: path.join(tmp, 'words.txt'),
});
new sherpa.Vad({ sileroVad: { model: path.join(models, 'vad/silero_vad.onnx'), threshold: 0.5, windowSize: 512 }, sampleRate: 16000, numThreads: 1, provider: 'cpu', debug: 0 }, 5);

const model = new NodeSmartTurnModel({ model: path.join(models, 'turn/smart-turn-v3.2-cpu.onnx'), threads: 1 });
await new SmartTurn({ model, threshold: 0.5 }).load();

if (!(await bestVoice({ binPath: helper }))) { console.log('no voice'); process.exit(1); }
const apple = createAppleSpeech({ binPath: helper });
const pcm = await apple.tts.synth('Hello.');
if (pcm.length < 2000) throw new Error('the voice made no sound');
const why = await apple.whyNoTranscriber();
await apple.close();
const [voice] = await listVoices({ binPath: helper });
console.log(`The voice is ${voice.name} (${voice.lang}). ${why ? `The spare transcriber is off: ${why}` : 'The spare transcriber works too.'}`);
process.exit(0);
