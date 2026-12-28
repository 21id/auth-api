(() => {
  document.documentElement.classList.add("js");

  for (const image of document.querySelectorAll("[data-optional-image]")) {
    const show = () => { image.hidden = !image.naturalWidth; };
    image.addEventListener("load", show);
    if (image.complete) show();
  }

  // On a phone the keyboard would cover the other ways to sign in.
  const login = document.querySelector("[data-desktop-focus]");
  if (login && matchMedia("(hover: hover) and (pointer: fine)").matches) login.focus();

  // A typed nickname follows to the chosen method in the fragment, which no server sees.
  for (const link of document.querySelectorAll("[data-carry-nickname]")) {
    link.addEventListener("click", () => {
      const nickname = login?.value.trim() ?? "";
      link.hash = nickname && "nickname=" + encodeURIComponent(nickname);
    });
  }

  const back = document.querySelector("[data-back]");
  if (back && history.length > 1) {
    back.hidden = false;
    back.addEventListener("click", () => history.back());
  }

  const pollEl = document.querySelector("[data-poll]");
  if (pollEl) {
    const id = pollEl.dataset.poll;
    const tick = async () => {
      try {
        const res = await fetch(`/auth/v1/attempts/${encodeURIComponent(id)}`, {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
        });
        if (res.ok && (await res.json()).status !== "pending") {
          location.reload();
          return;
        }
      } catch {
        /* transient network error: keep polling */
      }
      setTimeout(tick, 1500);
    };
    setTimeout(tick, 1500);
  }

  const countdown = document.querySelector("[data-countdown]");
  if (countdown) {
    let left = Number(countdown.dataset.countdown);
    const timer = setInterval(() => {
      left -= 1;
      countdown.textContent = String(Math.max(left, 0));
      if (left <= 0) {
        clearInterval(timer);
        location.reload();
      }
    }, 1000);
  }

  const auto = document.querySelector("form[data-autosubmit]");
  if (auto) auto.submit();

  const form = document.querySelector("form[data-slide-form]");
  if (form && window.bind21Slide) {
    window.bind21Slide(form.querySelector("[data-slide]"), knob => form.requestSubmit(knob));
  }
})();
