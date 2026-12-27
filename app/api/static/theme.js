// Loaded before first paint: apply the saved theme, then wire the switch.
(() => {
  const root = document.documentElement;
  // Shared with the student portal, which is served on the same origin.
  const key = "21id:theme";
  root.classList.add("js");
  try {
    const saved = localStorage.getItem(key);
    if (saved === "light" || saved === "dark") root.dataset.theme = saved;
  } catch {
    /* storage blocked: follow the system */
  }
  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-theme-toggle]")) return;
    const dark = root.dataset.theme
      ? root.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    try {
      localStorage.setItem(key, root.dataset.theme);
    } catch {
      /* the choice then lasts for this page only */
    }
  });
})();
