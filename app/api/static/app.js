(() => {
  document.documentElement.classList.add("js");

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
    // Pointer users must drag the knob to the end; a tap does nothing.
    // Keyboard / screen-reader activation (click with detail 0) submits directly.
    let startX = null;
    let x = 0;
    const max = () => slide.clientWidth - knob.offsetWidth - 10;
    const place = (v) => {
      x = Math.min(Math.max(v, 0), max());
      knob.style.left = `${5 + x}px`;
      fill.style.width = `${56 + x}px`;
    };
    knob.addEventListener("click", (e) => {
      if (e.detail !== 0) e.preventDefault();
    });
    knob.addEventListener("pointerdown", (e) => {
      if (slide.classList.contains("done")) return;
      startX = e.clientX - x;
      knob.setPointerCapture(e.pointerId);
      slide.classList.add("dragging");
    });
    knob.addEventListener("pointermove", (e) => {
      if (startX !== null) place(e.clientX - startX);
    });
    const release = () => {
      if (startX === null) return;
      startX = null;
      slide.classList.remove("dragging");
      if (x >= max() - 4) {
        slide.classList.add("done");
        setTimeout(() => form.requestSubmit(knob), 250);
      } else {
        place(0);
      }
    };
    knob.addEventListener("pointerup", release);
    knob.addEventListener("pointercancel", release);
  }
})();
