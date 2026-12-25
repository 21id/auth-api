// Runs before first paint so a saved theme never flashes.
"use strict";
try {
  const saved = localStorage.getItem("21id-docs-theme");
  if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
} catch { /* storage blocked: follow the system theme */ }
