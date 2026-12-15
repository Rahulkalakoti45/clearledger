// Light / dark theme. Loaded in <head> (not deferred) so the saved theme is applied
// before the first paint: no flash of the wrong theme.
// Choice order: what the visitor picked last time, else their OS setting.
(function () {
  const KEY = "clearledger-theme";
  const root = document.documentElement;
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch (_) { /* private mode */ }
  const prefersLight = matchMedia("(prefers-color-scheme: light)").matches;
  root.dataset.theme = saved || (prefersLight ? "light" : "dark");

  window.ClearLedgerTheme = {
    get: () => root.dataset.theme,
    set(theme) {
      root.classList.add("theme-anim"); // cross-fade colours, only while switching
      root.dataset.theme = theme;
      try { localStorage.setItem(KEY, theme); } catch (_) { /* ignore */ }
      setTimeout(() => root.classList.remove("theme-anim"), 450);
      for (const b of document.querySelectorAll("[data-theme-toggle]")) sync(b);
    },
    toggle() { this.set(this.get() === "light" ? "dark" : "light"); },
  };

  function sync(button) {
    const light = root.dataset.theme === "light";
    button.setAttribute("aria-label", light ? "Switch to dark theme" : "Switch to light theme");
    button.title = button.getAttribute("aria-label");
    button.setAttribute("aria-pressed", String(light));
  }

  document.addEventListener("DOMContentLoaded", () => {
    for (const b of document.querySelectorAll("[data-theme-toggle]")) {
      sync(b);
      b.addEventListener("click", () => window.ClearLedgerTheme.toggle());
    }
  });
})();
