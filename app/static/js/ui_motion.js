// Subtle press feedback without delaying actions or changing button layout.
(function () {
  const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
  const active = new Map();
  const pointers = new Map();
  // Never a shape on a map: CSS `scale` on an SVG group is measured from the drawing's corner, so a pressed pin slid out from under the pointer and the click was lost (owner, 2026-12-25).
  const buttonFor = target => {
    const found = target instanceof Element && target.closest('button, [role="button"], input[type="button"], input[type="submit"], #margin-scenario-toggle li, #race-list li, #district-list li');
    return found && !(found instanceof SVGElement) ? found : null;
  };
  function stop(button) {
    const effect = active.get(button);
    if (effect) effect.cancel();
    active.delete(button);
  }
  function play(button, frames, duration, fill = "none") {
    if (!button || button.disabled || button.getAttribute("aria-disabled") === "true" || preference.matches || !button.animate) return;
    stop(button);
    const effect = button.animate(frames, { duration, fill, easing: "cubic-bezier(.22,.61,.36,1)" });
    active.set(button, effect);
    effect.addEventListener("finish", () => {
      if (fill === "none" && active.get(button) === effect) active.delete(button);
    }, { once: true });
  }
  function release(button) {
    if (!button) return;
    const from = active.has(button) ? getComputedStyle(button).scale : "1";
    play(button, [{ scale: from === "none" ? "1" : from }, { scale: "1" }], 140);
  }
  document.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    const button = buttonFor(event.target);
    if (!button) return;
    pointers.set(event.pointerId, button);
    play(button, [{ scale: "1" }, { scale: ".97" }], 70, "forwards");
  }, { capture: true, passive: true });
  for (const type of ["pointerup", "pointercancel"]) document.addEventListener(type, event => {
    release(pointers.get(event.pointerId));
    pointers.delete(event.pointerId);
  }, { capture: true, passive: true });
  document.addEventListener("click", event => {
    if (event.detail !== 0) return; // pointer clicks already have press/release feedback
    play(buttonFor(event.target), [{ scale: ".97" }, { scale: "1" }], 140);
  }, true);
  function clear() {
    active.forEach(effect => effect.cancel());
    active.clear();
    pointers.clear();
  }
  preference.addEventListener("change", clear);
  window.addEventListener("blur", clear);
  window.addEventListener("pagehide", clear);
  document.addEventListener("visibilitychange", () => { if (document.hidden) clear(); });
})();
