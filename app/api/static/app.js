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
  if (form) {
    const slide = form.querySelector("[data-slide]");
    const knob = slide.querySelector(".knob");
    const fill = slide.querySelector(".slide-fill");
    let startX = null;
    let x = 0;
    let dragged = false;
    const max = () => Math.max(0, slide.clientWidth - knob.offsetWidth - 10);
    const place = (v) => {
      x = Math.min(Math.max(v, 0), max());
      knob.style.left = `${5 + x}px`;
      fill.style.width = `${knob.offsetWidth + x}px`;
    };
    knob.addEventListener("click", (e) => {
      if (dragged && e.detail !== 0) e.preventDefault();
    });
    knob.addEventListener("pointerdown", (e) => {
      if (!e.isPrimary || e.button !== 0 || slide.classList.contains("done")) return;
      dragged = false;
      startX = e.clientX - x;
      knob.setPointerCapture(e.pointerId);
      slide.classList.add("dragging");
    });
    knob.addEventListener("pointermove", (e) => {
      if (!e.isPrimary || startX === null) return;
      if (Math.abs(e.clientX - startX) > 4) dragged = true;
      place(e.clientX - startX);
    });
    const release = (e) => {
      if (!e.isPrimary || startX === null) return;
      startX = null;
      slide.classList.remove("dragging");
      if (e.type === "pointerup" && dragged && x >= max() - 4) {
        slide.classList.add("done");
        const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        setTimeout(() => form.requestSubmit(knob), reduceMotion ? 0 : 180);
      } else {
        place(0);
      }
    };
    knob.addEventListener("pointerup", release);
    knob.addEventListener("pointercancel", release);
  }
})();
