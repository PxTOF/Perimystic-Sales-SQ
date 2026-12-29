// Small audio helpers shared by the pipeline and tests.
export function wavBytes(samples, rate) {
  // samples: Int16Array or Float32Array (-1..1); returns a 16-bit mono WAV Buffer.
  const pcm = samples instanceof Int16Array ? samples : floatToInt16(samples);
  const b = Buffer.alloc(44 + pcm.length * 2);
  b.write('RIFF', 0); b.writeUInt32LE(36 + pcm.length * 2, 4); b.write('WAVE', 8);
  b.write('fmt ', 12); b.writeUInt32LE(16, 16); b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22);
  b.writeUInt32LE(rate, 24); b.writeUInt32LE(rate * 2, 28); b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34);
  b.write('data', 36); b.writeUInt32LE(pcm.length * 2, 40);
  Buffer.from(pcm.buffer, pcm.byteOffset, pcm.byteLength).copy(b, 44);
  return b;
}
export function floatToInt16(f) {
  const o = new Int16Array(f.length);
  for (let i = 0; i < f.length; i++) { const s = Math.max(-1, Math.min(1, f[i])); o[i] = Math.round(s * 32767); }
  return o;
}
export function int16ToFloat(p) {
  const o = new Float32Array(p.length);
  for (let i = 0; i < p.length; i++) o[i] = p[i] / 32768;
  return o;
}
export function b64ToInt16(b64) {
  const buf = Buffer.from(b64, 'base64');
  return new Int16Array(buf.buffer.slice(buf.byteOffset, buf.byteOffset + (buf.byteLength & ~1)));
}
export function float32ToB64(f) {
  return Buffer.from(f.buffer, f.byteOffset, f.byteLength).toString('base64');
}
export function readWav(buf) {
  // Minimal PCM16 / float32 WAV reader -> { rate, samples: Float32Array (mono, first channel) }
  let p = 12, rate = 16000, ch = 1, bits = 16, fmt = 1, data = null;
  while (p + 8 <= buf.length) {
    const id = buf.toString('ascii', p, p + 4), len = buf.readUInt32LE(p + 4);
    if (id === 'fmt ') { fmt = buf.readUInt16LE(p + 8); ch = buf.readUInt16LE(p + 10); rate = buf.readUInt32LE(p + 12); bits = buf.readUInt16LE(p + 22); }
    if (id === 'data') { data = buf.subarray(p + 8, p + 8 + len); break; }
    p += 8 + len + (len & 1);
  }
  if (!data) throw new Error('no data chunk');
  const n = Math.floor(data.length / (bits / 8) / ch), out = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const o = i * ch * (bits / 8);
    out[i] = (fmt === 3 || bits === 32) ? data.readFloatLE(o) : data.readInt16LE(o) / 32768;
  }
  return { rate, samples: out };
}
export function resample(f, from, to) {
  if (from === to) return f;
  const n = Math.round(f.length * to / from), o = new Float32Array(n), r = from / to;
  for (let i = 0; i < n; i++) {
    const x = i * r, a = Math.floor(x), t = x - a;
    o[i] = (f[a] ?? 0) * (1 - t) + (f[a + 1] ?? f[a] ?? 0) * t;
  }
  return o;
}

// ---- High-quality resampler (polyphase windowed sinc, Kaiser window).
// Rational ratio out/in = L/M; one filter per output phase, cached per rate pair.
// 48 taps, Kaiser beta 8.6: ~90 dB SNR on tones, flat to ~0.85 of the lower Nyquist (9.4 kHz for 22.05 kHz input).
// 22.05 kHz -> 48 kHz: a 6 s sentence takes ~35 ms.
const sincCache = new Map();
function gcd(a, b) { while (b) [a, b] = [b, a % b]; return a; }
function besselI0(x) {
  let s = 1, t = 1;
  for (let k = 1; k < 50; k++) { t *= (x / (2 * k)) * (x / (2 * k)); s += t; if (t < 1e-12 * s) break; }
  return s;
}
function sincTable(from, to) {
  const key = from + ':' + to;
  if (sincCache.has(key)) return sincCache.get(key);
  const g = gcd(from, to), L = to / g, M = from / g;
  if (L > 4096) return null; // odd rate pair: the table would be huge
  const fc = 0.95 * Math.min(1, to / from);         // cutoff as a fraction of the input Nyquist
  const half = Math.ceil(24 / Math.min(1, to / from)); // taps on each side, in input samples
  const taps = 2 * half, beta = 8.6, i0b = besselI0(beta);
  const table = new Float32Array(L * taps);
  for (let p = 0; p < L; p++) {
    const frac = p / L;                               // output position between input samples
    let sum = 0;
    for (let k = 0; k < taps; k++) {
      const x = k - half + 1 - frac;                   // distance from input sample (ip - half + 1 + k)
      const w = Math.abs(x) >= half ? 0 : besselI0(beta * Math.sqrt(1 - (x / half) ** 2)) / i0b;
      const s = x === 0 ? 1 : Math.sin(Math.PI * fc * x) / (Math.PI * fc * x);
      table[p * taps + k] = fc * s * w; sum += fc * s * w;
    }
    for (let k = 0; k < taps; k++) table[p * taps + k] /= sum; // unity DC gain per phase
  }
  const t = { L, M, half, taps, table };
  sincCache.set(key, t);
  return t;
}
export function resampleSinc(input, from, to) {
  const x = input instanceof Float32Array ? input : int16ToFloat(input);
  if (from === to) return x === input ? new Float32Array(x) : x;
  const tab = sincTable(Math.round(from), Math.round(to));
  if (!tab) return resample(x, from, to);
  const { L, M, half, taps, table } = tab;
  const n = Math.floor(x.length * L / M), out = new Float32Array(n), last = x.length - 1;
  for (let i = 0; i < n; i++) {
    const pos = i * M, ip = Math.floor(pos / L), p = pos - ip * L, base = p * taps, s0 = ip - half + 1;
    let acc = 0;
    if (s0 >= 0 && s0 + taps - 1 <= last) {
      for (let k = 0; k < taps; k++) acc += table[base + k] * x[s0 + k];
    } else {
      for (let k = 0; k < taps; k++) { const j = s0 + k; if (j >= 0 && j <= last) acc += table[base + k] * x[j]; }
    }
    out[i] = acc;
  }
  return out;
}
// Int16Array (or Float32Array in -1..1) at any rate -> Float32Array at 48 kHz, for the page's player.
export function resampleTo48k(samples, fromRate) { return resampleSinc(samples, fromRate, 48000); }
