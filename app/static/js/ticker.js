// Site-wide news ticker: fetches /api/ticker, renders a seamless
// right-to-left scrolling marquee, and listens on /ws/live for a
// "ticker_interrupt" push (a marquee/key race just got called) to refresh
// immediately and flash that item rather than waiting for the next poll.
(function () {
  const FETCH_INTERVAL_MS = 25000;
  const PX_PER_SECOND = 70;
  const INTERRUPT_FLASH_MS = 6000;

  const track = document.getElementById("ticker-track");
  if (!track) return;

  let lastIds = null;

  function renderItems(items) {
    if (!items.length) {
      track.innerHTML = "";
      track.style.animation = "none";
      lastIds = [];
      return;
    }
    // Rendered twice back-to-back so translateX(-50%) loops seamlessly —
    // one visible copy scrolls off exactly as the next begins.
    const html = items
      .map((item) => `<span class="ticker-item${item.is_key ? " key" : ""}" data-item-id="${item.id}">${escapeHtml(item.text)}</span>`)
      .join("");
    track.innerHTML = html + html;

    // Restart the animation from position zero, then set its duration from
    // the freshly-rendered width so scroll speed (px/sec) stays constant
    // regardless of how much content is in the loop. -50% only travels one
    // copy's width, so duration is based on half of scrollWidth, not all of it.
    track.style.animation = "none";
    void track.offsetWidth; // force reflow so the animation restart takes effect
    const oneCopyWidth = track.scrollWidth / 2;
    const duration = Math.max(oneCopyWidth / PX_PER_SECOND, 8);
    track.style.animation = `ticker-scroll ${duration}s linear infinite`;
  }

  function escapeHtml(s) {
    const div = document.createElement("div");
    div.textContent = s;
    return div.innerHTML;
  }

  function flashItem(id) {
    document.querySelectorAll(`[data-item-id="${CSS.escape(id)}"]`).forEach((el) => {
      el.classList.add("interrupt");
      setTimeout(() => el.classList.remove("interrupt"), INTERRUPT_FLASH_MS);
    });
  }

  function fetchTicker(onNewCalledItem) {
    fetch("/api/ticker")
      .then((r) => r.json())
      .then((data) => {
        const items = data.items || [];
        const ids = items.map((i) => i.id);
        const idsChanged = !lastIds || ids.length !== lastIds.length || ids.some((id, i) => id !== lastIds[i]);
        if (!idsChanged) return;

        const previousIds = new Set(lastIds || []);
        lastIds = ids;
        renderItems(items);

        if (onNewCalledItem) {
          const freshInterrupts = items.filter((i) => i.interrupt && !previousIds.has(i.id));
          freshInterrupts.forEach((i) => flashItem(i.id));
        }
      })
      .catch(() => {
        // Transient fetch failure — leave whatever's currently scrolling in
        // place rather than clearing the ticker; the next interval retries.
      });
  }

  fetchTicker();
  setInterval(() => fetchTicker(), FETCH_INTERVAL_MS);

  const wsProto = window.location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${wsProto}://${window.location.host}/ws/live`);
  ws.onmessage = (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (msg.type === "ticker_interrupt") {
      fetchTicker(true);
    }
  };
})();
