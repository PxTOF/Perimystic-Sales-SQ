# Parts made by others

The call assistant uses free parts that other people made. None of them is in this folder when you download the app. `setup.sh` gets them from the addresses below, checks each one against a checksum, and keeps them in this folder. Each part has its own licence.

## Programs

| Name | Version | Licence | What it does | Source |
|---|---|---|---|---|
| Node.js, with npm | 26.15.1 | MIT, and Artistic-2.0 for npm | Runs the part that joins the call | https://nodejs.org |
| Google Chrome | yours | Terms of Google | Opens the call. You install it yourself | https://www.google.com/chrome |

The voice and the spare transcriber belong to macOS. The small helper in `native/meetspeech` only asks macOS for them. It is part of this app and has the licence of this app.

## Models

They run on your Mac.

| Name | Version | Licence | What it does | Source |
|---|---|---|---|---|
| sherpa-onnx-kws-zipformer-gigaspeech-3.3M | 2024-01-01 | Apache-2.0 | Hears the wake words and "stop" | https://github.com/k2-fsa/sherpa-onnx/releases/tag/kws-models |
| Silero VAD | file with the checksum in `setup.sh` | MIT | Hears if somebody speaks | https://github.com/snakers4/silero-vad, file from https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models |
| Smart Turn | 3.2, for the processor | BSD-2-Clause | Hears if a sentence is finished | https://huggingface.co/pipecat-ai/smart-turn-v3 |

## Packages that the app uses itself

They come from https://registry.npmjs.org.

| Name | Version | Licence | What it does | Source |
|---|---|---|---|---|
| playwright-core | 1.66.1 | Apache-2.0 | Opens and steers Google Chrome | https://github.com/microsoft/playwright |
| sherpa-onnx-node | 2.0.4 | Apache-2.0 | Runs the model that hears words like "stop", and the one that hears speech | https://github.com/k2-fsa/sherpa-onnx |
| @micdrop/smart-turn | 0.4.0 | MIT | Tells if somebody has finished a sentence | https://www.npmjs.com/package/@micdrop/smart-turn |
| onnxruntime-node | 1.21.0 | MIT | Runs the model for that | https://github.com/microsoft/onnxruntime |

## Packages that come with them

The packages for Linux and Windows stand in the lock file, but they are not put on a Mac.

| Name | Version | Licence |
|---|---|---|
| @isaacs/fs-minipass | 4.0.1 | ISC |
| @micdrop/core | 0.1.0 | MIT |
| boolean | 3.2.0 | MIT |
| chownr | 3.0.0 | BlueOak-1.0.0 |
| define-data-property | 1.1.4 | MIT |
| define-properties | 1.2.1 | MIT |
| detect-node | 2.1.0 | MIT |
| es-define-property | 1.0.1 | MIT |
| es-errors | 1.3.0 | MIT |
| es6-error | 4.1.1 | MIT |
| escape-string-regexp | 4.0.0 | MIT |
| eventemitter3 | 5.0.4 | MIT |
| global-agent | 3.0.0 | BSD-3-Clause |
| globalthis | 1.0.4 | MIT |
| gopd | 1.2.0 | MIT |
| has-property-descriptors | 1.0.2 | MIT |
| json-stringify-safe | 5.0.1 | ISC |
| matcher | 3.0.0 | MIT |
| minipass | 7.1.3 | BlueOak-1.0.0 |
| minizlib | 3.1.0 | MIT |
| object-keys | 1.1.1 | MIT |
| onnxruntime-common | 1.21.0 | MIT |
| roarr | 2.15.4 | BSD-3-Clause |
| semver | 7.8.6 | ISC |
| semver-compare | 1.0.0 | MIT |
| serialize-error | 7.0.1 | MIT |
| sherpa-onnx-darwin-arm64 | 2.0.4 | Apache-2.0 |
| sherpa-onnx-darwin-x64 | 2.0.4 | Apache-2.0 |
| sherpa-onnx-linux-arm64 | 2.0.4 | Apache-2.0 |
| sherpa-onnx-linux-x64 | 2.0.4 | Apache-2.0 |
| sherpa-onnx-win-arm64 | 2.0.4 | Apache-2.0 |
| sherpa-onnx-win-ia32 | 2.0.4 | Apache-2.0 |
| sherpa-onnx-win-x64 | 2.0.4 | Apache-2.0 |
| sprintf-js | 1.1.3 | BSD-3-Clause |
| tar | 7.5.24 | BlueOak-1.0.0 |
| type-fest | 0.13.1 | (MIT OR CC0-1.0) |
| yallist | 5.0.0 | BlueOak-1.0.0 |
