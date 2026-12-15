(() => {
  document.documentElement.classList.add("js");

  for (const image of document.querySelectorAll("[data-optional-image]")) {
    const show = () => { image.hidden = !image.naturalWidth; };
    image.addEventListener("load", show);
    if (image.complete) show();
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
