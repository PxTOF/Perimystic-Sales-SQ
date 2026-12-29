// A small server for the pretend Meet page. Only on this Mac (127.0.0.1), only for tests.
//
//   const meet = await startFakeMeet({ clipsDir, options });  -> { url, do, close, port }
//   await meet.do('say', { clip: 'hello', text: 'Hello there.' })     runs window.fake.say in the page
//
// options are the same as in the address of the page, see fake-meet.html. The url is always http://127.0.0.1:PORT/.
// Tests in another language start it as a program and send the same orders over HTTP:
//   node fake-meet-server.mjs --clips DIR --options '{"admit":"never"}'
//     prints one line {"url": ...} and runs until its standard input closes or it is stopped
//   POST /do  {"fn":"say","args":[{"text":"Hello there."}]}  ->  {"ok":true,"value":...}
//   POST /options  {...}   new options for the next time the page is opened
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HTML = fileURLToPath(new URL('./fake-meet.html', import.meta.url));

export async function startFakeMeet({ clipsDir = null, options = {}, port = 0 } = {}) {
  let opts = { ...options }, page = null, nextId = 1, closed = false, loudAt = 0;
  const waiting = new Map(), queue = [];
  const body = async (req) => { let s = ''; for await (const c of req) { s += c; if (s.length > 2e7) throw new Error('too long'); } return s ? JSON.parse(s) : {}; };
  const json = (res, code, v) => { res.writeHead(code, { 'content-type': 'application/json' }); res.end(JSON.stringify(v)); };

  // Orders wait until the page is there. Each is sent once.
  function order(fn, args, timeoutMs = 30_000) {
    if (closed) return Promise.reject(new Error('the pretend Meet is closed'));
    return new Promise((resolve, reject) => {
      const id = nextId++;
      const timer = setTimeout(() => { waiting.delete(id); reject(new Error(`the page did not answer: ${fn}`)); }, timeoutMs);
      waiting.set(id, { resolve, reject, timer });
      const line = `data: ${JSON.stringify({ id, fn, args })}\n\n`;
      if (page) page.write(line); else queue.push(line);
    });
  }

  const server = http.createServer(async (req, res) => {
    try {
      const u = new URL(req.url, 'http://127.0.0.1');
      if (req.method === 'GET' && u.pathname === '/') {
        res.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' });
        const safe = JSON.stringify(opts).replace(/</g, '\\u003c');
        return res.end(fs.readFileSync(HTML, 'utf8').replace('<div id="root"></div>', () => `<div id="root"></div><script>window.fakeOptions = ${safe};</script>`));
      }
      if (req.method === 'GET' && u.pathname.startsWith('/clips/') && clipsDir) {
        const f = path.join(clipsDir, path.basename(decodeURIComponent(u.pathname)));
        if (/\.(wav|txt)$/.test(f) && fs.existsSync(f)) { res.writeHead(200, { 'content-type': f.endsWith('.wav') ? 'audio/wav' : 'text/plain; charset=utf-8' }); return res.end(fs.readFileSync(f)); }
      }
      if (req.method === 'GET' && u.pathname === '/events') {
        res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' });
        res.write(':\n\n');
        page = res;
        for (const l of queue.splice(0)) res.write(l);
        res.on('close', () => { if (page === res) page = null; });
        return;
      }
      if (req.method === 'POST' && u.pathname === '/result') {
        const r = await body(req), w = waiting.get(r.id);
        if (w) { waiting.delete(r.id); clearTimeout(w.timer); if (r.ok) w.resolve(r.value); else w.reject(new Error(r.error)); }
        return json(res, 200, {});
      }
      if (req.method === 'POST' && u.pathname === '/loud') { loudAt = Math.max(loudAt, Number((await body(req)).t) || 0); return json(res, 200, {}); }
      if (req.method === 'POST' && u.pathname === '/do') {
        const { fn, args = [] } = await body(req);
        try { return json(res, 200, { ok: true, value: (await order(fn, args)) ?? null }); } catch (e) { return json(res, 200, { ok: false, error: e.message }); }
      }
      if (req.method === 'POST' && u.pathname === '/options') { opts = await body(req); return json(res, 200, { ok: true }); }
      res.writeHead(404); res.end();
    } catch { if (!res.headersSent) res.writeHead(500); res.end(); }
  });
  await new Promise((ok, no) => { server.once('error', no); server.listen(port, '127.0.0.1', ok); });
  const at = server.address().port;
  return {
    url: `http://127.0.0.1:${at}/`, port: at,
    do: (fn, ...args) => order(fn, args),
    loudAt: () => loudAt,   // when the other end last heard a sound of the assistant, also after the page was closed
    setOptions: (v) => { opts = { ...v }; },
    async close() {
      if (closed) return;
      closed = true;
      for (const w of waiting.values()) { clearTimeout(w.timer); w.reject(new Error('the pretend Meet is closed')); }
      waiting.clear();
      server.closeAllConnections();
      await new Promise((r) => server.close(r));
    },
  };
}

// Makes a clip with a voice of this Mac, and the words next to it. Nothing leaves the Mac.
export function makeClip(dir, name, text, { voice = 'Samantha', say = text } = {}) {
  fs.mkdirSync(dir, { recursive: true });
  const f = path.join(dir, `${name}.wav`);
  execFileSync('/usr/bin/say', ['-v', voice, '-o', f, '--data-format=LEI16@16000', '--', say]);
  fs.writeFileSync(path.join(dir, `${name}.txt`), text);
  return f;
}

if (process.argv[1] && fs.realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const arg = (k) => { const i = process.argv.indexOf('--' + k); return i > 0 ? process.argv[i + 1] : null; };
  const meet = await startFakeMeet({ clipsDir: arg('clips'), options: JSON.parse(arg('options') || '{}'), port: Number(arg('port') || 0) });
  console.log(JSON.stringify({ url: meet.url }));
  const stop = () => meet.close().then(() => process.exit(0));
  process.on('SIGTERM', stop); process.on('SIGINT', stop);
  process.stdin.resume(); process.stdin.on('end', stop); process.stdin.on('error', stop);
}
