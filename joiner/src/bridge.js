// Runs inside the meeting page before the page's own scripts.
// 1. Hears the other people: wraps RTCPeerConnection, mixes every audio track that comes in, makes it
//    16 kHz mono and hands 16-bit chunks (85 ms each) to Node (window.__meetbotAudio). They never leave this Mac.
// 2. Speaks: getUserMedia returns a microphone track that is fed here. Node sends 48 kHz float chunks to
//    __meetbot.enqueue(b64, id). They are played back to back on one running clock, without gaps.
//    clear() silences everything at once. mute(true) does the same and lets nothing more through.
// 3. The camera track is a card. It always says that this is an AI and not a person, whatever the config says.
// No HTML strings are written into the page (Meet uses Trusted Types) and no worklet modules (CSP).
//
// window.__meetbotConfig: { tile: { title, line }, stopPhrase, playbackLatency }
// API on window.__meetbot:
//   enqueue(b64Float32, id, rate = 48000) -> { startsIn, duration, queuedMs }   plan a chunk for the spoken text id
//   clear()        -> { stoppedIds, playedMs }   stop every waiting and playing chunk now (3 ms fade)
//   mute(on)       -> clear() and refuse every new chunk while it is on. Hearing goes on
//   duck(on)       -> loudness to 0.15 (on) or 1 (off), 40 ms ramp
//   isSpeaking()   -> true while anything waits or plays
//   audioInfo()    -> { sampleRate, baseLatency, outputLatency, state, queuedMs, muted }
//   micInfo()      -> what is really going out to the call, one entry per audio track
//   setState(state)        'sleeping' | 'listening' | 'thinking' | 'speaking'
//   setTile({ title, line })   either one may be left out
//   getTile()      -> { state, muted, lines }     what the card shows (for tests)
// Events through window.__meetbotEvent: {type:'playback_started', id}, {type:'playback_done', id, stopped},
//   {type:'remote_track', id}, {type:'gum', audio, video}.
(() => {
  if (window.__meetbot) return;
  const CFG = Object.assign({}, window.__meetbotConfig || {});
  const B = (window.__meetbot = { stats: { chunks: 0, tracks: 0, plays: 0, underruns: 0, clears: 0 } });
  const OUT_RATE = 16000;
  const SR = 48000;

  function emit(ev) { try { window.__meetbotEvent && window.__meetbotEvent(ev); } catch (_) {} }
  function toB64(u8) {
    let s = '';
    for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
    return btoa(s);
  }
  function fromB64(b64) {
    const s = atob(b64), u8 = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++) u8[i] = s.charCodeAt(i);
    return u8;
  }

  // ---------- hearing (its own low-latency context) ----------
  let capCtx = null;
  function getCapCtx() {
    if (!capCtx) capCtx = new AudioContext({ sampleRate: SR, latencyHint: 'interactive' });
    if (capCtx.state === 'suspended') capCtx.resume().catch(() => {});
    return capCtx;
  }
  let mix = null;
  const seen = new Set();
  function ensureCapture() {
    if (mix) return;
    const c = getCapCtx();
    mix = c.createGain();
    const proc = c.createScriptProcessor(4096, 1, 1); // 85 ms at 48 kHz: one message per callback
    const sink = c.createGain();
    sink.gain.value = 0; // keeps the processor running without playing anything
    mix.connect(proc); proc.connect(sink); sink.connect(c.destination);
    let carry = new Float32Array(0);
    proc.onaudioprocess = (e) => {
      const inp = e.inputBuffer.getChannelData(0);
      let x = inp;
      if (carry.length) { x = new Float32Array(carry.length + inp.length); x.set(carry); x.set(inp, carry.length); }
      const r = c.sampleRate / OUT_RATE;
      const n = Math.floor(x.length / r);
      const out = new Int16Array(n);
      for (let i = 0; i < n; i++) {
        const a = Math.floor(i * r), b = Math.max(a + 1, Math.floor((i + 1) * r));
        let s = 0;
        for (let j = a; j < b; j++) s += x[j];
        s /= b - a;
        out[i] = s >= 1 ? 32767 : s <= -1 ? -32768 : Math.round(s * 32767);
      }
      carry = x.slice(Math.floor(n * r)); // keep leftover samples so no audio is dropped between callbacks
      B.stats.chunks++;
      try { window.__meetbotAudio && window.__meetbotAudio(toB64(new Uint8Array(out.buffer))); } catch (_) {}
    };
  }
  function attachTrack(track) {
    if (!track || track.kind !== 'audio' || seen.has(track.id)) return;
    seen.add(track.id);
    B.stats.tracks++;
    ensureCapture();
    const ms = new MediaStream([track]);
    // Chrome only feeds remote WebRTC audio into WebAudio when it is also attached to a media element.
    const el = new Audio(); el.muted = true; el.srcObject = ms; el.play().catch(() => {});
    const src = getCapCtx().createMediaStreamSource(ms);
    src.connect(mix);
    track.addEventListener('ended', () => { try { src.disconnect(); } catch (_) {} seen.delete(track.id); });
    emit({ type: 'remote_track', id: track.id });
  }
  // Keep Meet on the standard audio path.
  try { if (window.RTCRtpReceiver) delete RTCRtpReceiver.prototype.createEncodedStreams; } catch (_) {}
  const pcs = [];
  // What is really leaving for the call: one entry per outgoing audio track.
  B.micInfo = async () => {
    const out = [];
    for (const pc of pcs) {
      if (pc.connectionState === 'closed') continue;
      for (const s of pc.getSenders()) {
        if (!s.track || s.track.kind !== 'audio') continue;
        const st = [...(await s.getStats()).values()];
        const m = st.find((x) => x.type === 'media-source'), o = st.find((x) => x.type === 'outbound-rtp');
        out.push({ on: s.track.enabled, state: s.track.readyState, level: +((m && m.audioLevel) || 0).toFixed(3), bytes: (o && o.bytesSent) || 0, conn: pc.connectionState });
      }
    }
    return out;
  };
  const NativePC = window.RTCPeerConnection;
  if (NativePC) {
    class PC extends NativePC {
      constructor(...a) {
        super(...a);
        pcs.push(this);
        this.addEventListener('track', (e) => attachTrack(e.track));
      }
    }
    window.RTCPeerConnection = PC;
    if (window.webkitRTCPeerConnection) window.webkitRTCPeerConnection = PC;
  }

  // ---------- speaking (its own context, large buffers so a busy CPU does not cause glitches) ----------
  let pCtx = null, micDest = null, duckGain = null, bus = null;
  let nextFrame = 0;            // where the next chunk starts, in frames of the playback clock
  let items = [];               // { src, id, start, end } in seconds
  const ids = new Map();        // id -> { start, end, n, timer }
  let muted = false;            // the owner's Mute: a hard stop here, whatever Node sends
  const LEAD = 0.05;            // a chunk with nothing queued before it starts this far ahead (room for IPC jitter)
  function getPCtx() {
    // 'playback' (default) renders ~21 ms at a time: steadier under CPU load, ~20 ms more delay than 'interactive'.
    if (!pCtx) {
      const opts = { sampleRate: SR, latencyHint: CFG.playbackLatency || 'playback' };
      // No output device: the voice only goes to the call. Tied to the speakers, it is paced by their clock,
      // and speakers set to 44.1 kHz put 10 ms gaps in this 48 kHz audio.
      try { pCtx = new AudioContext({ ...opts, sinkId: { type: 'none' } }); } catch (_) { pCtx = new AudioContext(opts); }
    }
    if (pCtx.state === 'suspended') pCtx.resume().catch(() => {});
    return pCtx;
  }
  function ensureMic() {
    if (micDest) return micDest;
    const c = getPCtx();
    micDest = c.createMediaStreamDestination();
    duckGain = c.createGain();
    duckGain.connect(micDest);
    // A whisper of noise (about -75 dBFS) so Meet never decides the microphone is dead.
    const nb = c.createBuffer(1, c.sampleRate, c.sampleRate), d = nb.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * 0.0002;
    const ns = c.createBufferSource(); ns.buffer = nb; ns.loop = true; ns.connect(micDest); ns.start();
    return micDest;
  }
  function getBus() {
    if (!bus) { bus = getPCtx().createGain(); bus.connect(duckGain); }
    return bus;
  }

  B.enqueue = (b64, id = 'u', rate = SR) => {
    id = String(id);
    if (muted) { emit({ type: 'playback_done', id, stopped: true }); return { startsIn: 0, duration: 0, queuedMs: 0, muted: true }; }
    const c = getPCtx(); ensureMic();
    const u8 = fromB64(b64);
    const f32 = new Float32Array(u8.buffer, u8.byteOffset, u8.byteLength >> 2);
    if (!f32.length) return { startsIn: 0, duration: 0, queuedMs: 0 };
    const buf = c.createBuffer(1, f32.length, rate);
    buf.copyToChannel(f32, 0);
    const src = c.createBufferSource();
    src.buffer = buf; src.connect(getBus());
    const now = c.currentTime;
    const minFrame = Math.ceil((now + LEAD) * c.sampleRate);
    if (nextFrame < minFrame) {
      if (items.length) B.stats.underruns++; // the queue ran dry mid-utterance: a gap
      nextFrame = minFrame;
    }
    const start = nextFrame / c.sampleRate;
    const frames = rate === c.sampleRate ? buf.length : Math.round(buf.duration * c.sampleRate);
    nextFrame += frames;
    const end = nextFrame / c.sampleRate;
    src.start(start);
    const it = { src, id, start, end };
    items.push(it); B.stats.plays++;
    let rec = ids.get(id);
    if (!rec) {
      rec = { start, end, n: 0, timer: 0 };
      ids.set(id, rec);
      rec.timer = setTimeout(() => { rec.timer = 0; emit({ type: 'playback_started', id }); }, Math.max(0, (start - now) * 1000));
    }
    rec.n++; rec.end = end;
    src.onended = () => {
      items = items.filter((x) => x !== it);
      const r = ids.get(id);
      if (r && --r.n <= 0) {
        ids.delete(id);
        if (r.timer) { clearTimeout(r.timer); emit({ type: 'playback_started', id }); }
        emit({ type: 'playback_done', id, stopped: false });
      }
    };
    return { startsIn: start - now, duration: buf.duration, queuedMs: Math.round((end - now) * 1000) };
  };

  B.clear = () => {
    const stoppedIds = [...ids.keys()];
    let playedMs = 0;
    if (pCtx && items.length) {
      const now = pCtx.currentTime;
      for (const r of ids.values()) playedMs += Math.max(0, Math.min(now, r.end) - r.start) * 1000;
      // 3 ms fade on this bus (no click), then stop every source; later chunks go to a fresh bus.
      const old = bus; bus = null;
      if (old) {
        old.gain.cancelScheduledValues(now);
        old.gain.setValueAtTime(1, now);
        old.gain.linearRampToValueAtTime(0, now + 0.003);
        setTimeout(() => { try { old.disconnect(); } catch (_) {} }, 200);
      }
      for (const it of items) { it.src.onended = null; try { it.src.stop(now + 0.004); } catch (_) {} }
    }
    for (const r of ids.values()) if (r.timer) clearTimeout(r.timer);
    items = []; ids.clear(); nextFrame = 0;
    if (stoppedIds.length) B.stats.clears++;
    for (const id of stoppedIds) emit({ type: 'playback_done', id, stopped: true });
    return { stoppedIds, playedMs: Math.round(playedMs) };
  };

  B.mute = (on) => {
    muted = !!on;
    const r = muted ? B.clear() : { stoppedIds: [], playedMs: 0 };
    if (draw) draw();
    return { muted, ...r };
  };

  B.duck = (on) => {
    const c = getPCtx(); ensureMic();
    const g = duckGain.gain, now = c.currentTime, target = on ? 0.15 : 1;
    g.cancelScheduledValues(now);
    g.setValueAtTime(g.value, now);
    g.linearRampToValueAtTime(target, now + 0.04);
    B.ducked = !!on;
    return target;
  };

  B.isSpeaking = () => items.length > 0;
  // For diagnosis: the playback context's buffering ('playback' renders ~21 ms at a time in Chrome on this Mac).
  B.audioInfo = () => {
    const c = getPCtx();
    return { sampleRate: c.sampleRate, baseLatency: c.baseLatency, outputLatency: c.outputLatency, state: c.state, queuedMs: Math.max(0, Math.round((nextFrame / c.sampleRate - c.currentTime) * 1000)), muted };
  };

  // ---------- camera: a card that says plainly who and what this is ----------
  const STATES = ['sleeping', 'listening', 'thinking', 'speaking'];
  const AI_LINE = 'AI assistant \u00b7 not a person'; // always there. No config and no call can change it
  const tileText = (v, max) => String(v == null ? '' : v).replace(/\s+/g, ' ').trim().slice(0, max);
  const first = CFG.tile || {};
  let state = 'sleeping', title = tileText(first.title, 120) || 'AI assistant', line = tileText(first.line, 200);
  function stateLine() {
    if (muted) return 'My sound is off';
    switch (state) {
      case 'listening': return 'Listening\u2026';
      case 'thinking': return 'Thinking\u2026';
      case 'speaking': return 'Speaking. Say \u2018' + (CFG.stopPhrase || 'Stop') + '\u2019 to stop me';
      default: return 'Writing down what is said';
    }
  }
  const COLORS = { sleeping: '#5b6170', listening: '#5aa9ff', thinking: '#f0b44c', speaking: '#7ee08a' };
  let canvas = null, card = null, draw = null;
  function fit(g, text, max) {
    if (g.measureText(text).width <= max) return text;
    while (text.length > 1 && g.measureText(text + '\u2026').width > max) text = text.slice(0, -1);
    return text + '\u2026';
  }
  function cardTrack() {
    if (!canvas) {
      canvas = document.createElement('canvas');
      canvas.width = 640; canvas.height = 360;
      const g = canvas.getContext('2d');
      const font = (w, px) => w + ' ' + px + 'px -apple-system, Helvetica, Arial, sans-serif';
      draw = () => {
        const t = Date.now();
        g.fillStyle = '#16181d'; g.fillRect(0, 0, 640, 360);
        const live = muted ? false : state === 'speaking' ? B.isSpeaking() : state === 'thinking' || state === 'listening';
        const r = 30 + (live ? 4 * Math.sin(t / (state === 'speaking' ? 120 : 300)) : 0);
        const color = muted ? COLORS.sleeping : COLORS[state];
        g.fillStyle = color;
        g.beginPath(); g.arc(320, 105, r, 0, Math.PI * 2); g.fill();
        g.textAlign = 'center';
        g.fillStyle = '#f2f2f2'; g.font = font('bold', 28);
        g.fillText(fit(g, title, 600), 320, 190);
        g.fillStyle = '#f0b44c'; g.font = font('bold', 24);
        g.fillText(AI_LINE, 320, 228);
        g.fillStyle = color === COLORS.sleeping ? '#c9ccd3' : color; g.font = font('', 22);
        g.fillText(fit(g, stateLine(), 600), 320, 272);
        if (line) { g.fillStyle = '#a7adb9'; g.font = font('', 18); g.fillText(fit(g, line, 600), 320, 315); }
      };
      draw();
      setInterval(draw, 125);
      card = canvas.captureStream(8);
    }
    return card.getVideoTracks()[0].clone();
  }
  B.setState = (s) => {
    if (!STATES.includes(s)) return false;
    state = s;
    if (draw) draw();
    return true;
  };
  B.setTile = (t) => {
    const n = typeof t === 'string' ? { line: t } : t || {};
    if (n.title != null) title = tileText(n.title, 120) || 'AI assistant';
    if (n.line != null) line = tileText(n.line, 200);
    if (draw) draw();
    return true;
  };
  B.getTile = () => ({ state, muted, lines: [title, AI_LINE, stateLine()].concat(line ? [line] : []) });

  const md = navigator.mediaDevices;
  if (md && md.getUserMedia) {
    const orig = md.getUserMedia.bind(md);
    md.getUserMedia = async (cons = {}) => {
      if (!cons.audio && !cons.video) return orig(cons);
      const s = new MediaStream();
      if (cons.audio) s.addTrack(ensureMic().stream.getAudioTracks()[0].clone());
      if (cons.video) s.addTrack(cardTrack());
      emit({ type: 'gum', audio: !!cons.audio, video: !!cons.video });
      return s;
    };
  }
  B.ready = true;
})();
