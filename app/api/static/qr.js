(() => {
  const panel = document.querySelector("[data-qr-login]");
  if (!panel) return;
  const button = panel.querySelector("[data-qr-start]");
  const image = panel.querySelector("[data-qr-image]");
  const status = panel.querySelector("[data-qr-status]");
  const copy = panel.dataset;
  async function post(action, fields) {
    const response = await fetch("/auth/qr/" + action, {
      method: "POST", credentials: "same-origin", redirect: "error",
      body: new URLSearchParams({ csrf_token: copy.csrf, ...fields }),
    });
    if (!response.ok) throw new Error("QR request failed");
    return response.json();
  }
  button.addEventListener("click", async () => {
    button.disabled = true;
    status.textContent = "";
    let timer, shortcut;
    try {
      const entry = await post("issue", { challenge: copy.challenge });
      const until = Date.now() + entry.expires_in * 1000;
      image.src = entry.image;
      image.hidden = false;
      if (["http://localhost:8765", "http://127.0.0.1:8765"].includes(location.origin) && entry.demo_link) {
        shortcut = document.createElement("a");
        shortcut.href = entry.demo_link;
        shortcut.textContent = "Demo · Approve in a second tab ↗";
        shortcut.target = "_blank";
        shortcut.rel = "noopener noreferrer";
        image.after(shortcut);
      }
      const countdown = () => {
        const left = Math.max(0, Math.ceil((until - Date.now()) / 1000));
        status.textContent = copy.wait + " · " + Math.floor(left/60) + ":" + String(left%60).padStart(2,"0");
      };
      countdown();
      timer = setInterval(countdown, 1000);
      while (Date.now() < until) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        const result = await post("poll", { poll: entry.poll });
        if (result.status === "approved") {
          location.replace(result.redirect);
          return;
        }
        if (result.status === "denied") {
          status.textContent = copy.denied;
          return;
        }
        if (result.status !== "pending") break;
      }
      status.textContent = copy.expired;
    } catch {
      status.textContent = copy.error;
    } finally {
      clearInterval(timer);
      shortcut?.remove();
      image.hidden = true;
      image.removeAttribute("src");
      button.disabled = false;
    }
  });
})();
