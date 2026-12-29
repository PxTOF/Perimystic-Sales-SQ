// This small script runs before the page is painted. It decides if the page may move at all, and if it comes in from below.
// Nothing here waits, asks or holds back a button. Without it every page works the same and stands still.
(() => {
  const root = document.documentElement, still = root.dataset.motion === "off" || matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (still) { root.classList.add("still"); return; }
  // Only a page that you just opened comes in. A page that renews itself, or that comes back after a button, stands still.
  const last = sessionStorage.getItem("page"), here = location.pathname;
  if (last !== here) root.classList.add("enter");
  sessionStorage.setItem("page", here);
  // While the window is hidden, everything that moves by itself rests.
  const rest = () => root.classList.toggle("asleep", document.hidden);
  document.addEventListener("visibilitychange", rest);
  rest();
})();

// Closed parts that open and close, the mark in the name, and news that comes in.
if (!document.documentElement.classList.contains("still")) {
  const soft = "cubic-bezier(.2,.8,.2,1)";
  document.addEventListener("click", (event) => {
    const part = event.target.closest?.("summary")?.parentElement;
    if (!part || event.defaultPrevented) return;
    if (!part.open) { part.classList.add("moved"); return; }
    if (part.classList.contains("shut")) return;
    event.preventDefault();  // it closes after 160 milliseconds, so you see where it went
    part.classList.add("shut");
    setTimeout(() => { part.open = false; part.classList.remove("shut", "moved"); }, 160);
  });

  document.addEventListener("DOMContentLoaded", () => {
    // The mark turns through all five one time, and goes on turning only while the app works.
    const kinds = ["ast", "eyes", "squig", "bloom", "bolt"], slots = document.querySelectorAll(".slot"), works = () => Boolean(document.querySelector("#prog:not([hidden])"));
    let shown = "ast", timer = 0, first = document.documentElement.classList.contains("enter");
    const show = (next) => {
      if (next === shown) return;
      const last = shown;
      shown = next;
      for (const slot of slots) {
        const from = slot.querySelector(`[data-k=${last}]`);
        from.classList.replace("on", "out");
        setTimeout(() => { for (const x of slot.children) { x.classList.remove("out"); x.classList.toggle("on", x.dataset.k === shown); } }, 175);
      }
    };
    const turn = (ms) => {
      clearTimeout(timer);
      if (document.hidden || !slots.length) return;
      timer = setTimeout(() => {
        if (!first && !works() && shown === "ast") return;
        show(kinds[(kinds.indexOf(shown) + 1) % 5]);
        if (shown === "ast") first = false;
        turn(shown === "ast" ? 2800 : 1150);
      }, ms);
    };
    document.addEventListener("visibilitychange", () => turn(1500));
    for (const link of document.querySelectorAll(".side nav a")) {
      const mark = link.querySelector(".pm");
      if (mark) link.addEventListener("pointerenter", () => { show(mark.dataset.k); turn(1700); });
    }
    turn(900);

    // A bar that shows how far you are fills up from the step before.
    if (first) {
      for (const bar of document.querySelectorAll("progress[value]")) {
        const to = bar.value, from = Math.max(0, to - Math.max(1, bar.max / 12)), at = performance.now();
        const grow = (now) => { const x = Math.min(1, (now - at) / 400); bar.value = from + (to - from) * (1 - (1 - x) ** 3); if (x < 1) requestAnimationFrame(grow); };
        requestAnimationFrame(grow);
      }
    }

    // Words that the app renews by itself come in softly. The lime line goes away when the work on Home is done.
    const line = document.getElementById("prog"), home = document.getElementById("home-now");
    const seen = new MutationObserver((all) => {
      for (const x of new Set(all.map((one) => one.target))) x.animate?.([{ opacity: 0, transform: "translateY(8px)" }, { opacity: 1, transform: "none" }], { duration: 300, easing: soft });
      if (line && home) line.hidden = !home.querySelector(".works");
    });
    for (const x of document.querySelectorAll("#home-now, #working, #live-now [data-piece]")) seen.observe(x, { childList: true });
  });
}
