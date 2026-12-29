// Cuts words into the pieces that the wake word model knows ("hey wake up" -> "▁HE Y ▁WA KE ▁UP").
// It reads the bpe.model of SentencePiece (protobuf) and finds the best pieces with a Viterbi search over their scores.
import { readFileSync } from 'node:fs';

function readVarint(b, p) {
  let r = 0, s = 0, x;
  do { x = b[p.i++]; r += (x & 0x7f) * 2 ** s; s += 7; } while (x & 0x80);
  return r;
}

/** Reads the pieces of a SentencePiece model file: Map(piece -> { score, type }). */
export function loadPieces(file) {
  const b = readFileSync(file); const p = { i: 0 }; const pieces = new Map();
  while (p.i < b.length) {
    const tag = readVarint(b, p); const f = tag >> 3, w = tag & 7;
    if (w === 2) {
      const len = readVarint(b, p); const sub = b.subarray(p.i, p.i + len); p.i += len;
      if (f !== 1) continue;
      const q = { i: 0 }; let piece = null, score = 0, type = 1;
      while (q.i < sub.length) {
        const t = readVarint(sub, q); const ff = t >> 3, ww = t & 7;
        if (ww === 2) { const l = readVarint(sub, q); if (ff === 1) piece = sub.subarray(q.i, q.i + l).toString('utf8'); q.i += l; }
        else if (ww === 5) { if (ff === 2) score = sub.readFloatLE(q.i); q.i += 4; }
        else if (ww === 0) { const v = readVarint(sub, q); if (ff === 3) type = v; }
        else if (ww === 1) q.i += 8;
        else throw new Error('bpe: unexpected wire type ' + ww);
      }
      if (piece !== null) pieces.set(piece, { score, type });
    } else if (w === 0) readVarint(b, p);
    else if (w === 5) p.i += 4;
    else if (w === 1) p.i += 8;
    else throw new Error('bpe: unexpected wire type ' + w);
  }
  return pieces;
}

/** Splits text into pieces (upper-cased, words joined with ▁). Throws if a character has no piece. */
export function encode(pieces, text) {
  const s = [...('▁' + text.toUpperCase().trim().split(/\s+/).join('▁'))];
  const n = s.length, best = new Array(n + 1).fill(-Infinity), back = new Array(n + 1); best[0] = 0;
  for (let e = 1; e <= n; e++) {
    for (let b = Math.max(0, e - 16); b < e; b++) {
      if (best[b] === -Infinity) continue;
      const pc = pieces.get(s.slice(b, e).join(''));
      if (!pc || pc.type !== 1) continue;
      const v = best[b] + pc.score; if (v > best[e]) { best[e] = v; back[e] = b; }
    }
  }
  if (best[n] === -Infinity) throw new Error('bpe: cannot encode ' + JSON.stringify(text));
  const out = []; for (let e = n; e > 0; e = back[e]) out.unshift(s.slice(back[e], e).join(''));
  return out;
}
