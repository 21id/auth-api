"use strict";
{
  const { root, copy, copied, nothing } = document.body.dataset;

  document.getElementById("theme").addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("21id-docs-theme", next); } catch { /* not remembered */ }
  });

  const menu = document.getElementById("menu");
  menu.addEventListener("click", () => {
    menu.setAttribute("aria-expanded", String(menu.getAttribute("aria-expanded") !== "true"));
  });

  // One delegated handler also serves code blocks that other scripts render later.
  function addCopyButtons(scope) {
    for (const pre of scope.querySelectorAll("pre")) {
      if (pre.parentElement.classList.contains("code")) continue;
      const box = document.createElement("div");
      box.className = "code";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "copy";
      button.textContent = copy;
      pre.replaceWith(box);
      box.append(button, pre);
    }
  }
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("button.copy");
    if (!button) return;
    try {
      await navigator.clipboard.writeText(button.nextElementSibling.textContent);
    } catch {
      return;
    }
    button.textContent = copied;
    setTimeout(() => { button.textContent = copy; }, 1500);
  });
  window.addCopyButtons = addCopyButtons;
  addCopyButtons(document);

  const input = document.getElementById("search");
  const list = document.getElementById("search-results");
  let index;
  async function search() {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) {
      list.hidden = true;
      return;
    }
    index ??= fetch(`${root}search-${document.documentElement.lang}.json`)
      .then((response) => (response.ok ? response.json() : []))
      .catch(() => []);
    const rows = await index;
    const hits = rows
      .map((row) => {
        const title = row.title.toLowerCase();
        const text = row.text.toLowerCase();
        if (!words.every((word) => title.includes(word) || text.includes(word))) return null;
        const at = Math.max(0, text.indexOf(words[0]) - 30);
        return { row, at, score: words.filter((word) => title.includes(word)).length };
      })
      .filter(Boolean)
      .sort((a, b) => b.score - a.score)
      .slice(0, 8);
    list.replaceChildren(...hits.map(({ row, at }) => {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = root + row.url;
      const title = document.createElement("strong");
      title.textContent = row.title;
      const snippet = document.createElement("span");
      snippet.textContent = row.text.slice(at, at + 90);
      link.append(title, snippet);
      item.append(link);
      return item;
    }));
    if (!hits.length) {
      const item = document.createElement("li");
      item.textContent = nothing;
      list.append(item);
    }
    list.hidden = false;
  }
  input.addEventListener("input", search);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") list.hidden = true;
    if (event.key === "Enter") list.querySelector("a")?.click();
  });
  list.addEventListener("click", () => { list.hidden = true; });
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".search")) list.hidden = true;
  });
}
