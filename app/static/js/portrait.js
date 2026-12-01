// Phones and tablets held upright (layout rules: "phones and tablets held upright" in static/css/style.css). Does nothing in a computer's window.
// 1. The top bar may take a second row: the page below is offset by its real height.
// 2. Says which sidebars the view has, so they can share the space under the map.
// 3. Redraws the map when its box changes size without the window doing so (sidebars appearing or leaving).
// 4. A county's or region's results fill in under the map: the panel they are in is scrolled to them.
(function () {
  const upright = window.matchMedia("(pointer: coarse) and (orientation: portrait)");
  const touch = window.matchMedia("(pointer: coarse)");
  const root = document.documentElement;
  const topbar = document.getElementById("topbar");

  function syncTopbar() {
    if (upright.matches && topbar) root.style.setProperty("--topbar-height", `${topbar.offsetHeight}px`);
    else root.style.removeProperty("--topbar-height");
  }
  if (topbar && typeof ResizeObserver === "function") new ResizeObserver(syncTopbar).observe(topbar);
  upright.addEventListener("change", syncTopbar);
  syncTopbar();

  const layout = document.getElementById("app-layout");
  const map = document.getElementById("map");
  const left = document.getElementById("race-selector");
  const right = document.getElementById("county-panel");
  if (!layout || !map || !left || !right) return;

  function syncSidebars() {
    for (const [name, panel] of [["upright-left", left], ["upright-right", right]]) {
      const shown = upright.matches && getComputedStyle(panel).display !== "none";
      if (layout.classList.contains(name) !== shown) layout.classList.toggle(name, shown);
    }
  }
  new MutationObserver(syncSidebars).observe(layout, { attributes: true, attributeFilter: ["class"] });
  upright.addEventListener("change", syncSidebars);
  syncSidebars();

  if (typeof ResizeObserver === "function") {
    let timer = null;
    const fitMap = () => {
      const svg = map.querySelector("svg.app-svg");
      if (!touch.matches || !svg || !map.clientWidth || typeof rerenderCurrentView !== "function") return;
      const [, , width, height] = (svg.getAttribute("viewBox") || "").split(/[\s,]+/).map(Number);
      if (!width || (Math.abs(width - map.clientWidth) <= 2 && Math.abs(height - map.clientHeight) <= 2)) return;      // already drawn for this size
      // A zoomed map whose height alone changed a little (the browser's toolbars sliding) is left as the viewer has it: the drawing scales to the box.
      const zoomed = typeof d3 !== "undefined" && d3.zoomTransform(svg).k > 1.001;
      if (zoomed && Math.abs(width - map.clientWidth) <= 2 && Math.abs(height - map.clientHeight) < 140) return;
      rerenderCurrentView();
    };
    new ResizeObserver(() => { clearTimeout(timer); timer = setTimeout(fitMap, 450); }).observe(map);
  }

  const detailPanels = () => [...left.querySelectorAll('[id$="-detail-panel"]'), ...right.querySelectorAll('[id$="-detail-panel"]')];
  const shownText = (panel) => (panel.offsetParent ? panel.textContent.trim() : "");
  map.addEventListener("click", (event) => {
    if (!upright.matches || !(event.target instanceof Element) || !event.target.closest("svg.app-svg path, svg.app-svg circle, svg.app-svg rect")) return;
    const before = new Map(detailPanels().map((panel) => [panel, shownText(panel)]));
    setTimeout(() => {
      const filled = detailPanels().find((panel) => shownText(panel).length > 20 && shownText(panel) !== before.get(panel));
      const column = filled && filled.closest(".race-selector, .county-panel");
      if (column) column.scrollBy({ top: filled.getBoundingClientRect().top - column.getBoundingClientRect().top - 8, behavior: "smooth" });
    }, 900);
  }, true);
})();
