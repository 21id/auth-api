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
  const announce = panel.querySelector("[data-qr-announce]");
  // A visible code renews itself this many times before asking the student to tap again.
  const RENEWALS = 4;

  // Show one code until it is answered or runs out; returns the final poll status.
  async function show() {
    const entry = await post("issue", { challenge: copy.challenge });
    const until = Date.now() + entry.expires_in * 1000;
    image.src = entry.image;
    image.hidden = false;
    image.scrollIntoView({ block: "nearest" });
    announce.textContent = copy.wait;
    let shortcut;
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
    // The ticking text must not be read out every second.
    status.setAttribute("aria-live", "off");
    countdown();
    const timer = setInterval(countdown, 1000);
    try {
      while (Date.now() < until) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        const result = await post("poll", { poll: entry.poll });
        if (result.status === "approved") location.replace(result.redirect);
        if (result.status !== "pending") return result.status;
      }
      return "expired";
    } finally {
      clearInterval(timer);
      shortcut?.remove();
      status.setAttribute("aria-live", "polite");
    }
  }

  button.addEventListener("click", async () => {
    button.disabled = true;
    status.textContent = "";
    let message = copy.error;
    try {
      let result = "expired";
      for (let round = 0; result === "expired" && round <= RENEWALS; round += 1) {
        // Do not keep minting codes for a tab nobody is looking at.
        if (round && document.hidden) break;
        result = await show();
      }
      if (result === "approved") return;
      message = result === "denied" ? copy.denied : copy.expired;
    } catch {
      message = copy.error;
    }
    status.textContent = message;
    image.hidden = true;
    image.removeAttribute("src");
    button.lastChild.textContent = copy.retry;
    button.disabled = false;
  });
})();
