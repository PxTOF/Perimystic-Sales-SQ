// The Terms and Conditions: the window with the text, its links to a section, and Continue, which waits for your tick.
const byId = (id) => document.getElementById(id);
document.addEventListener("click", (event) => {
  const link = event.target.closest?.('.terms a[href^="#s"]');
  if (!link) return;
  event.preventDefault();
  const part = document.querySelector(link.getAttribute("href"));
  part.scrollIntoView();
  part.focus({ preventScroll: true });
});

const sheet = byId("terms-window");
if (sheet) {
  const box = byId("terms"), pages = byId("pages");
  byId("terms-open").addEventListener("click", () => {
    sheet.showModal();
    pages.scrollTop = 0;
    pages.focus({ preventScroll: true });
  });
  for (const id of ["terms-close", "terms-done"]) byId(id).addEventListener("click", () => sheet.close());
  sheet.addEventListener("click", (event) => { if (event.target === sheet) sheet.close(); });  // a click next to the window

  const complain = (on) => {
    byId("terms-error").hidden = !on;
    box.setAttribute("aria-invalid", String(on));
  };
  box.addEventListener("change", () => { if (box.checked) complain(false); });
  byId("start").addEventListener("submit", (event) => {
    if (box.checked) return;
    event.preventDefault();  // the app asks for the tick too, so this is only the quick answer
    complain(true);
    box.focus();
  });
}
