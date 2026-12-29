document.addEventListener("submit", (event) => {
  const form = event.target;
  if (event.defaultPrevented) return;  // the page itself said no, so its buttons stay ready
  // A pasted key is saved only by the button next to it. Any other button would lose it.
  const left = [...document.querySelectorAll('input[name="key"]')].find((x) => x.form !== form && x.value.trim());
  if (left && !window.confirm("You pasted a key, but it is not saved yet. Press Cancel, then press Save key next to it. Press OK to go on without this key.")) {
    left.focus();
    return event.preventDefault();
  }
  // Words that you changed in a text are saved only by the button below them. A yes would count for the old words, so it waits.
  const words = unsavedWords(form);
  if (words) {
    const same = words.closest("article") === form.closest("article"), yes = /\/(yes|approve)$/.test(form.getAttribute("action"));
    if (yes && same) window.alert("You changed words but did not save them. Press Save the new words first. Then read the text and say yes.");
    if (yes && same || !window.confirm("You changed words but did not save them. Press Cancel, then press Save the new words. Press OK to go on without them.")) {
      const part = words.closest("details");
      if (part) part.open = true;
      words.focus();
      return event.preventDefault();
    }
  }
  if (form.dataset.ask && !window.confirm(form.dataset.ask)) return event.preventDefault();
  if (form.method === "post") {
    // After the browser has read the form, so a double click cannot send it twice.
    setTimeout(() => form.querySelectorAll("button").forEach((b) => { b.disabled = true; }));
  }
});
window.addEventListener("pageshow", () => document.querySelectorAll("form button:disabled:not([data-off])").forEach((b) => { b.disabled = false; }));

// The document takes the click, because a page can renew the part with the button.
document.addEventListener("click", async (event) => {
  const button = event.target.closest?.("[data-copy]");
  if (!button) return;
  button.dataset.label ||= button.textContent;
  let done = true;
  try { await navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent); } catch { done = false; }
  button.textContent = done ? "Copied" : "Could not copy";
  setTimeout(() => { button.textContent = button.dataset.label; }, 2000);
});
// A CSV file is read here in the page and put in the box, so you see it before you add it.
const file = document.getElementById("csv-file");
if (file) file.addEventListener("change", async () => { document.getElementById("csv-text").value = await file.files[0].text(); });

// While slow work runs, ask for news and open the page again when it is done. A half written form is never lost.
const working = document.getElementById("working");
const changed = (x) => {
  if (x.type === "checkbox") return x.checked !== x.defaultChecked;  // a tick you took off must never come back by itself
  if (x.options) return x.value !== ([...x.options].find((o) => o.defaultSelected) || x.options[0] || x).value;
  return x.value !== x.defaultValue;
};
// A box of another form with words that are not saved: changed ones, or refused ones that the page gave back.
const unsavedWords = (form) => [...document.querySelectorAll("article.mail textarea, article.mail input:not([type=hidden])")]
  .find((x) => x.form !== form && (changed(x) || x.closest("[data-kept]")));
const typed = () => [...document.querySelectorAll("textarea, select, input:not([type=hidden])")].some(changed);
// "kept" are refused words that the page gave back one time. They are gone after a reload.
const unsaved = () => Boolean(working.dataset.kept) || typed();
if (working) {
  const look = async () => {
    try {
      const now = await (await fetch("/busy")).json();
      if (!now.working) {
        if (!unsaved()) { location.reload(); return; }
        working.textContent = "Done. Open this page again to see the result.";
        return;
      }
      // A new company came on the list while you look at it. It is shown at once, but never while you type or stand on a button.
      if (working.dataset.brands && String(now.brands) !== working.dataset.brands && !unsaved() && document.activeElement === document.body) { location.reload(); return; }
      if (now.working !== working.dataset.now) working.textContent = `Working: ${working.dataset.now = now.working}. The page renews itself.`;
    } catch { /* the app may be starting again */ }
    setTimeout(look, 2000);
  };
  setTimeout(look, 1500);
}

// Ready words for an answer: one click puts them in the box, where you can change them.
for (const chip of document.querySelectorAll("[data-for]")) {
  chip.addEventListener("click", () => {
    const box = document.getElementById(chip.dataset.for), words = chip.textContent;
    const lines = box.value.split("\n").map((x) => x.trim()).filter(Boolean);
    if (!chip.dataset.adds) box.value = words;
    else if (!lines.includes(words)) box.value = [...lines, words].join("\n");
    box.focus();
  });
}

// A link to a closed part of Set up opens it.
for (const part of document.querySelectorAll("[data-fold]")) {
  const unfold = () => { if (location.hash === `#${part.id}`) part.querySelector("details").open = true; };
  window.addEventListener("hashchange", unfold);
  unfold();
}

// The window of the Mac app prints by itself. A plain browser has its own way.
for (const button of document.querySelectorAll("[data-print]")) {
  button.addEventListener("click", () => {
    const app = window.webkit?.messageHandlers?.printPage;
    if (app) app.postMessage(""); else window.print();
  });
}

// The Live page asks for news every 2 seconds while you see it. Only a part that changed is put in, and the server has made it safe.
const live = document.getElementById("live-now");
if (live) {
  const line = document.getElementById("live-at"), voice = document.getElementById("live-said");
  let last = live.dataset.at, words = live.dataset.say, told = Date.now(), wait = 2000, timer = 0, asking = false;
  const put = (fresh) => {
    const top = window.scrollY, held = document.activeElement;
    for (const old of live.querySelectorAll("[data-piece]")) {
      const next = [...fresh.querySelectorAll("[data-piece]")].find((x) => x.dataset.piece === old.dataset.piece);
      if (!next || next.innerHTML === old.innerHTML && next.className === old.className) continue;
      const link = old.contains(held) ? held.getAttribute("href") : null;
      old.className = next.className;
      old.replaceChildren(...next.childNodes);
      if (link) ([...old.querySelectorAll("a")].find((a) => a.getAttribute("href") === link) || document.getElementById("main")).focus({ preventScroll: true });
    }
    if (window.scrollY !== top) window.scrollTo(0, top);
  };
  // A screen reader hears one short line, only when it changed, and not more often than every 15 seconds.
  const tell = (now) => {
    if (now === words || Date.now() - told < 15000) return;
    voice.textContent = words = now;
    told = Date.now();
  };
  const show = (text, look) => { line.textContent = text; line.className = look; };
  const look = async () => {
    if (asking || document.hidden) return;
    asking = true;
    const stop = new AbortController(), late = setTimeout(() => stop.abort(), 10000);
    try {
      const got = await fetch("/live/now", { signal: stop.signal, redirect: "error" });
      const fresh = got.ok && new DOMParser().parseFromString(await got.text(), "text/html").getElementById("live-now");
      if (!fresh) throw new Error("No news");
      put(fresh);
      last = fresh.dataset.at;
      wait = 2000;
      show(`Up to date. This page renews itself. Looked at ${last}.`, "soft");
      tell(fresh.dataset.say);
    } catch {
      wait = Math.min(wait * 2, 30000);
      show(`Not up to date. The last news came at ${last}. It tries again by itself. If this stays, open the app again.`, "notice warn");
      tell("This page is not up to date.");
    }
    clearTimeout(late);
    asking = false;
    timer = setTimeout(look, wait);
  };
  document.addEventListener("visibilitychange", () => { clearTimeout(timer); look(); });
  timer = setTimeout(look, wait);
}

// Home asks every 3 seconds what happens now. When something else on Home is old, the page opens itself again, but never while you type,
// while you have a part open or stand on a button, because that place would be lost, or right after a press, because then you still read the answer.
const home = document.getElementById("home");
if (home) {
  const old = document.getElementById("home-old"), line = document.getElementById("home-at"), born = Date.now();
  let now = document.getElementById("home-now"), wait = 3000, timer = 0, asking = false, leaving = false;
  const mark = now.dataset.mark, checks = now.dataset.checks;
  document.addEventListener("submit", (event) => { leaving = !event.defaultPrevented; });
  window.addEventListener("pageshow", () => { leaving = false; });
  const calm = () => !leaving && !home.dataset.kept && !typed() && !home.querySelector("details[open]") && !home.contains(document.activeElement)
    && !String(window.getSelection?.() || "") && !(document.getElementById("said") && Date.now() - born < 12000);
  const look = async () => {
    if (asking || document.hidden || leaving) return;
    asking = true;
    const stop = new AbortController(), late = setTimeout(() => stop.abort(), 10000);
    try {
      const got = await fetch("/home/now", { signal: stop.signal, redirect: "error" });
      const fresh = got.ok && new DOMParser().parseFromString(await got.text(), "text/html").getElementById("home-now");
      if (!fresh) throw new Error("No news");
      if (fresh.innerHTML !== now.innerHTML) now.replaceChildren(...fresh.childNodes);
      line.textContent = "";
      wait = 3000;
      if (fresh.dataset.mark !== mark) {
        if (calm()) {
          document.cookie = "renewed=1; path=/; max-age=5; samesite=strict";  // the app does not count this as your work
          location.reload();
          return;
        }
        old.hidden = Date.now() - born < 12000 && !typed() && fresh.dataset.checks === checks;  // what a check found is said at once
      }
    } catch {
      wait = Math.min(wait * 2, 30000);
      line.textContent = "This is not up to date. It tries again by itself. If this stays, open the app again.";
    } finally {
      clearTimeout(late);
      asking = false;
    }
    timer = setTimeout(look, wait);
  };
  document.addEventListener("visibilitychange", () => { clearTimeout(timer); look(); });
  timer = setTimeout(look, wait);
}

// The card about Perimystic goes away at once and without a new page, so words that you typed on Home stay. The app remembers the day.
const about = document.getElementById("perimystic-card");
if (about) about.querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target, body = new URLSearchParams(new FormData(form)), held = about.contains(document.activeElement);
  about.remove();
  if (held) document.getElementById("main").focus({ preventScroll: true });
  try { await fetch(form.action, { method: "POST", headers: { accept: "application/json" }, body }); } catch { /* then the card comes back with the next page */ }
});

// A call, with the assistant in it (data-join) or with the helper next to it. The page asks for news every 2 seconds. A part is put in only when the server changed it, and never over a box
// with your own words. Buttons work without a new page, so listening goes on. Nothing here sends a word by itself.
const call = document.getElementById("call");
if (call) {
  const id = call.dataset.call, box = document.getElementById("call-line"), state = document.getElementById("call-at"), voice = document.getElementById("call-said");
  const problem = document.getElementById("line-problem"), known = new Map();
  let wait = 2000, timer = 0, asking = false, again = false, over = false, last = "", words = "", told = 0, force = null;
  for (const piece of call.querySelectorAll("[data-piece]")) known.set(piece.dataset.piece, piece.outerHTML);
  if (working) working.dataset.kept = "1";  // other work that ends must not open this page again in the middle of a call

  const mine = (piece) => piece !== force && [...piece.querySelectorAll("textarea")].some((x) => x === document.activeElement || x.value !== x.defaultValue);
  const same = (x, held) => x.tagName === held.tagName && x.name === held.name && x.value === held.value && x.dataset.copy === held.dataset.copy;
  const swap = (old, fresh) => {
    const held = old.contains(document.activeElement) ? document.activeElement : null;
    const open = old.querySelector("details")?.open && old !== force, inner = fresh.querySelector("details");
    if (inner && open) inner.open = true;
    old.replaceWith(fresh);
    if (!held) return;
    const buttons = [...fresh.querySelectorAll("button, a, summary")];
    (buttons.find((x) => same(x, held)) || buttons[0])?.focus({ preventScroll: true });
  };
  const put = (news) => {
    const held = call.contains(document.activeElement) ? document.activeElement : null, top = window.scrollY, at = held?.getBoundingClientRect().top;
    for (const list of call.querySelectorAll("[data-list]")) {
      const next = news.querySelector(`[data-list="${list.dataset.list}"]`);
      if (!next) continue;
      const olds = new Map([...list.children].map((x) => [x.dataset.piece, x]));
      let place = list.firstElementChild;
      for (const fresh of [...next.children]) {
        const key = fresh.dataset.piece, old = olds.get(key), html = fresh.outerHTML;
        let use = old;
        olds.delete(key);
        if (!old || known.get(key) !== html && !mine(old)) {
          use = fresh;
          known.set(key, html);
          if (old) {
            if (place === old) place = fresh;
            swap(old, fresh);
          }
        }
        if (use === place) place = place.nextElementSibling;
        else list.insertBefore(use, place);
      }
      for (const [key, old] of olds) if (!mine(old)) { old.remove(); known.delete(key); }
    }
    // What you look at stays where it is, also when something new stands above it.
    if (held?.isConnected) window.scrollBy(0, held.getBoundingClientRect().top - at);
    else if (window.scrollY !== top) window.scrollTo(0, top);
  };
  const show = (text, look) => { state.textContent = text; state.className = look; };
  const tell = (now) => {
    if (now === words || Date.now() - told < 5000) return;
    voice.textContent = words = now;
    told = Date.now();
  };
  const look = async () => {
    clearTimeout(timer);
    if (over) return;
    if (asking) { again = true; return; }
    asking = true;
    const stop = new AbortController(), late = setTimeout(() => stop.abort(), 10000), forced = force;
    try {
      const got = await fetch(`/meet/now?call=${id}`, { signal: stop.signal, redirect: "error" });
      const news = got.ok && new DOMParser().parseFromString(await got.text(), "text/html").getElementById("call-now");
      if (!news) throw new Error("No news");
      if (news.dataset.over) {
        over = true;
        ear?.stop();
        show("This call is over. Open Meet again to see your notes.", "notice warn");
        if (call.dataset.join && !typed()) location.reload();  // the assistant is out of the call, and this page says how it went
      } else {
        put(news);
        if (force === forced) force = null;  // news from before your button does not count
        ear?.may(Boolean(news.dataset.told));
        last = news.dataset.at;
        wait = 2000;
        show(`Up to date. The suggestions come by themselves. Looked at ${last}.`, "soft");
        tell(news.dataset.say);
      }
    } catch {
      wait = Math.min(wait * 2, 30000);
      show(`Not up to date.${last ? ` The last news came at ${last}.` : ""} It tries again by itself. If this stays, open the app again.`, "notice warn");
    }
    clearTimeout(late);
    asking = false;
    if (over) return;
    if (again) { again = false; look(); } else timer = setTimeout(look, wait);
  };
  // One button or one line. It gives back what the app says, and true when it worked.
  const send = async (to, fields) => {
    try {
      const got = await fetch(to, { method: "POST", headers: { accept: "application/json" }, body: new URLSearchParams(fields), redirect: "error" });
      if (got.ok) return await got.json();
      return { ok: false, say: got.status === 403 ? "This page is out of date. Open Meet again." : "This did not work. Try it again." };
    } catch { return { ok: false, say: "The app does not answer now. Your words still stand here. Try it again." }; }
  };
  const complain = (text) => { problem.textContent = text; problem.hidden = !text; };
  const fieldsOf = (form, button) => {
    const fields = [...new FormData(form)];
    if (button?.name) fields.push([button.name, button.value]);
    return fields;
  };
  document.addEventListener("submit", async (event) => {
    const form = event.target, adds = form.id === "line-form" || form.id === "note-form" || form.id === "say-form";
    if (event.defaultPrevented) return;
    if (ear && form.getAttribute("action") === "/do/meet/end") {  // the words that are still grey belong into the notes
      event.preventDefault();
      show("The last words come in. Then the call ends.", "soft");
      await ear.finish();
      form.submit();
      return;
    }
    if (!adds && !form.matches("[data-live]")) return;
    event.preventDefault();
    const fields = fieldsOf(form, event.submitter), field = adds ? form.elements.text : null, typed = field?.value;
    if (adds) {
      if (!typed.trim()) { field.focus(); setTimeout(() => free(form)); return; }
      field.value = "";  // at once, so you can type on
      field.focus();
      setTimeout(() => free(form));
    }
    const done = await send(form.getAttribute("action"), fields);
    complain(done.ok ? "" : done.say);
    if (adds && !done.ok) field.value = field.value ? `${typed}\n${field.value}` : typed;
    if (!adds) {
      free(form);
      if (done.ok) { force = form.closest("[data-piece]"); voice.textContent = words = done.say; told = Date.now(); }
      else problem.scrollIntoView({ block: "center" });
    }
    look();
  });
  const free = (form) => form.querySelectorAll("button").forEach((b) => { b.disabled = false; });
  box?.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    box.form.requestSubmit();
  });

  // The microphone. Only our own Mac window has it. It writes down what it hears and sends the words here as two events.
  const mac = box && window.webkit?.messageHandlers?.listen;
  const ear = mac && (() => {
    const part = document.getElementById("listen"), go = document.getElementById("listen-go"), says = document.getElementById("listen-say"), grey = document.getElementById("listen-words");
    let on = false, allowed = Boolean(part.dataset.told), queue = Promise.resolve(), off = () => {};
    const stop = () => { if (on) mac.postMessage({ do: "stop" }); };
    document.getElementById("listen-yes").hidden = false;
    document.getElementById("listen-no").hidden = true;
    go.addEventListener("click", () => mac.postMessage({ do: on ? "stop" : "start" }));
    const show = (listens, say) => {
      on = listens;
      go.textContent = on ? "Stop listening" : "Start listening";
      says.textContent = say || (on ? "This Mac listens now." : "");
      says.className = on ? "notice ok" : "soft";
      if (!on) grey.textContent = "";
    };
    document.addEventListener("sales-sq-listen", (event) => {
      show(Boolean(event.detail.on), event.detail.say);
      if (!on) off();
      if (on && (!allowed || over)) stop();
    });
    document.addEventListener("sales-sq-heard", (event) => {
      const text = String(event.detail.text || "").trim();
      grey.textContent = event.detail.done ? "" : text;
      if (!event.detail.done || !text || over || !allowed) return;  // after a no to the helper, nothing is written down
      const fields = [["form_token", box.form.elements.form_token.value], ["call", id], ["who", "heard"], ["text", text]];
      queue = queue.then(async () => {  // one after the other, so the lines keep their order
        const done = await send("/do/meet/line", fields);
        if (!done.ok) says.textContent = done.say;
        look();
      });
    });
    window.addEventListener("pagehide", stop);
    window.addEventListener("pageshow", (event) => { if (event.persisted) show(false); });  // back on this page: the microphone went off
    return {
      stop,
      // Turns the microphone off and waits until its last words are saved, but never for long.
      async finish() {
        if (on) await new Promise((done) => { off = done; setTimeout(done, 3000); stop(); });
        await new Promise((done) => { queue.then(done); setTimeout(done, 5000); });
      },
      may(yes) {
        if (yes === allowed) return;
        allowed = yes;
        go.disabled = !yes;
        document.getElementById("listen-wait").hidden = yes;
        if (!yes) stop();
      },
    };
  })();
  document.addEventListener("visibilitychange", look);
  timer = setTimeout(look, wait);
}
