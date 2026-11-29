// Phones and tablets (layout rules: static/css/mobile.css). Does nothing in a desktop-sized window.
// 1. The top bar can wrap onto a second row on a narrow screen: the page below is offset by its real height, not the desktop's fixed one.
// 2. When the map's box changes size without a window resize (the top bar re-wrapping, a sidebar layout appearing), the map is redrawn to fit.
(function () {
  const compact = window.matchMedia("(max-width: 700px), (max-width: 1366px) and (pointer: coarse)");
  const topbar = document.getElementById("topbar");
  if (!topbar || typeof ResizeObserver !== "function") return;
  const root = document.documentElement;

  function syncTopbar() {
    if (compact.matches) root.style.setProperty("--topbar-height", `${topbar.offsetHeight}px`);
    else root.style.removeProperty("--topbar-height");
  }
  new ResizeObserver(syncTopbar).observe(topbar);
  compact.addEventListener("change", syncTopbar);
  syncTopbar();

  // A hover box placed past the right edge would make a phone zoom the whole page out to fit it: it is moved back inside the screen.
  const watched = new WeakSet();
  function keepOnScreen(tip) {
    if (!compact.matches) return;
    const box = tip.getBoundingClientRect();
    const over = box.right - (root.clientWidth - 4);
    if (!box.width || over <= 0.5 || box.left <= 4) return;
    const left = parseFloat(tip.style.left);
    if (Number.isFinite(left)) tip.style.left = `${left - Math.min(over, box.left - 4)}px`;
  }
  function watchTips() {
    document.querySelectorAll('body > [class*="tooltip"]').forEach((tip) => {
      if (watched.has(tip)) return;
      watched.add(tip);
      new MutationObserver(() => keepOnScreen(tip)).observe(tip, { attributes: true, childList: true, subtree: true });
    });
  }
  new MutationObserver(watchTips).observe(document.body, { childList: true });
  watchTips();

  const map = document.getElementById("map");
  if (!map) return;
  let timer = null;
  function fitMap() {
    const svg = map.querySelector("svg.app-svg");
    if (!compact.matches || !svg || !map.clientWidth || typeof rerenderCurrentView !== "function") return;
    const [, , width, height] = (svg.getAttribute("viewBox") || "").split(/[\s,]+/).map(Number);
    if (!width || (Math.abs(width - map.clientWidth) <= 2 && Math.abs(height - map.clientHeight) <= 2)) return;      // already drawn for this size
    // A zoomed map whose height alone changed a little (the browser's toolbars sliding) is left as the viewer has it: the drawing scales to the box.
    const zoomed = typeof d3 !== "undefined" && d3.zoomTransform(svg).k > 1.001;
    if (zoomed && Math.abs(width - map.clientWidth) <= 2 && Math.abs(height - map.clientHeight) < 140) return;
    rerenderCurrentView();
  }
  new ResizeObserver(() => { clearTimeout(timer); timer = setTimeout(fitMap, 450); }).observe(map);

  // 3. Held upright, a county's (or region's) own results are below the map: when a tap on the map fills them in, scroll just far enough that they show.
  const stacked = window.matchMedia("(max-width: 700px), (max-width: 1100px) and (pointer: coarse) and (orientation: portrait)");
  const detailPanels = () => [...document.querySelectorAll('#race-selector [id$="-detail-panel"]')];
  const shownText = (panel) => (panel.offsetParent ? panel.textContent.trim() : "");
  map.addEventListener("click", (event) => {
    if (!compact.matches || !(event.target instanceof Element) || !event.target.closest("svg.app-svg path, svg.app-svg circle, svg.app-svg rect")) return;
    const before = new Map(detailPanels().map((panel) => [panel, shownText(panel)]));
    setTimeout(() => {
      const filled = detailPanels().find((panel) => shownText(panel).length > 20 && shownText(panel) !== before.get(panel));
      if (!filled) return;
      // Upright, the page scrolls; sideways, the left sidebar does.
      const scroller = document.querySelector(stacked.matches ? "main" : "#race-selector");
      const top = filled.getBoundingClientRect().top;
      const target = stacked.matches ? window.innerHeight * 0.45 : scroller.getBoundingClientRect().top + 8;
      if (top > window.innerHeight * 0.6) scroller.scrollBy({ top: top - target, behavior: "smooth" });
    }, 900);
  }, true);
})();
