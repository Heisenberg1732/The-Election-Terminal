// Shared map presentation: navigation fades
// and fill interpolation when shading or election choices redraw the map.
// Existing renderers still set every final colour, shape, handler and zoom;
// this layer only animates their presentation, including asynchronous draws.
(function () {
  const zoomLayerEl = document.querySelector("#map svg g.zoom-layer") || document.querySelector("svg g.zoom-layer");
  if (!zoomLayerEl || typeof MutationObserver === "undefined") return;
  if (window.__mapTransitionsInstalled) return;
  window.__mapTransitionsInstalled = true;
  const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)");
  const motionAllowed = () => !(reducedMotion && reducedMotion.matches) && !document.hidden;

  // Overlays/helpers that are toggled as part of a map, not maps of their own.
  const SKIP = /(cities|timezone|population|lakes|borders|inset|marker|label|pen|draw)/i;
  const DURATION_MS = 240;
  const lastHidden = new WeakMap();
  const COLOR_MS = 600; // Matches refreshIsraelView's party/coalition colour interpolation.
  const ELECTION_COLOR_MS = 240;
  // The camera between two views (see "one continuous movement" below).
  const CAMERA_MIN_MS = 440;
  const CAMERA_MAX_MS = 600;
  const SPRING = 6;                  // starts from rest, answers at once, lands softly
  const STEPS = 36;                  // keyframes along the path: the compositor plays them, so a busy page does not stutter it
  const AIM = 0.72;                  // of the frame, where the camera heads on a first visit: most finished maps are a little larger, so the last leg carries on inward
  const CREEP = 1.07;                // while the new map's figures are on their way the camera drifts this much further, so it never stands still
  const CREEP_MS = 500;
  const CREEP_FOR_MS = 1500;
  const ARRIVAL_MIN_MS = 420;        // the least time the new map gets to move into place when it is ready late
  const DISSOLVE_MS = 300;           // the old picture gives way to the new map over at least this long, so a late arrival never looks like a cut
  const FINISH_MS = 110;             // the photograph of the new map gives way to the map itself
  const REFRAME_MS = 360;            // sidebars easing in
  const SETTLE_QUIET_MS = 50;        // late pieces (seat dots, inset maps, labels): wait until the drawing has been still this long,
  const SETTLE_MAX_MS = 400;         // but never longer than this after its shapes first appear
  const MAX_NAVIGATION_HOLD_MS = 1500;
  const EASE = "cubic-bezier(0.22, 0.61, 0.36, 1)";
  const effects = new Set();
  let ghost = null;
  let ghostHost = null;
  let shadeObserver = null;
  let shadeTimer = null;
  let shadeFrame = null;
  let viewTimer = null;
  let sequence = 0;
  let navigation = null;
  let navigationDepth = 0;
  let clickedShape = null;
  let subdivisionMotion = null;
  const trail = [];                  // the shape each view was entered by and where it stood, so Back can shrink it into its place
  const arrivals = new Map();        // where each view's map ended up last time, as shares of the frame: the next flight there aims exactly

  function cancelEffects() {
    sequence += 1;
    if (subdivisionMotion) {
      subdivisionMotion.observer.disconnect();
      clearTimeout(subdivisionMotion.timeout);
      subdivisionMotion.copy.remove();
      subdivisionMotion = null;
    }
    effects.forEach((animation) => animation.cancel());
    effects.clear();
    if (ghost) ghost.remove();
    ghost = null;
    if (ghostHost) ghostHost.remove();
    ghostHost = null;
    if (shadeObserver) shadeObserver.disconnect();
    shadeObserver = null;
    clearTimeout(shadeTimer);
    clearTimeout(viewTimer);
    if (shadeFrame != null) cancelAnimationFrame(shadeFrame);
    shadeFrame = null;
    if (navigation) {
      navigation.animations.forEach(animation => animation && animation.cancel());
      navigation.curtains.forEach(curtain => curtain.remove());
      navigation.observer.disconnect();
      clearTimeout(navigation.timeout);
      if (navigation.frame != null) cancelAnimationFrame(navigation.frame);
      navigation = null;
    }
  }

  function animate(el, frames, duration, fill = "none", options = null) {
    if (!el.animate) return;
    const animation = el.animate(frames, { duration, easing: EASE, fill, ...options });
    effects.add(animation);
    const release = () => effects.delete(animation);
    animation.addEventListener("finish", release, { once: true });
    animation.addEventListener("cancel", release, { once: true });
    return animation;
  }

  // Skip hidden country layers before visiting their (potentially thousands
  // of) paths. Definitions are needed by a snapshot, not recoloured as units.
  function shapes(root) {
    const result = [];
    function visit(el) {
      if (el.matches("defs, clipPath, mask, .map-view-ghost")) return;
      if (el.style.display === "none") return;
      if (el.tagName.toLowerCase() === "g") {
        const style = getComputedStyle(el);
        if (style.display === "none" || style.visibility === "hidden") return;
      }
      if (el.matches("path[fill], rect[fill]")) result.push(el);
      for (const child of el.children) visit(child);
    }
    visit(root);
    return result;
  }

  function unitKey(el) {
    const datum = el.__data__;
    const data = datum && (datum.data || datum);
    const id = data && (data.id ?? (data.properties && (data.properties.fips ?? data.properties.id)));
    return id == null ? null : `${el.tagName}:${el.classList[0] || ""}:${id}`;
  }

  function shadeChange(svg, electionChange = false) {
    const byNode = new Map(), byUnit = new Map(), targets = new WeakMap();
    for (const el of shapes(svg)) {
      const color = getComputedStyle(el).fill; // Includes an interrupted animation's current colour.
      byNode.set(el, color);
      const key = unitKey(el);
      if (key != null) byUnit.set(key, color);
    }
    cancelEffects();
    const ticket = sequence;
    const apply = () => {
      shadeFrame = null;
      if (ticket !== sequence || !motionAllowed()) return;
      for (const el of shapes(svg)) {
        const from = targets.get(el) || byNode.get(el) || byUnit.get(unitKey(el))      // already repainted once: carry on from that colour, never back to the first
          || (electionChange ? NO_RESULT_COLOR : null);
        const to = el.getAttribute("fill");
        if (!from || !to || from === "none" || to === "none" || targets.get(el) === to) continue;
        targets.set(el, to);
        // Comparing computed colours avoids animating equivalent hex/rgb forms.
        if (from !== to && getComputedStyle(el).fill !== from) animate(el, [{ fill: from }, { fill: to }], electionChange ? ELECTION_COLOR_MS : COLOR_MS);
      }
    };
    const schedule = () => {
      if (shadeFrame == null) shadeFrame = requestAnimationFrame(apply);
    };
    // Race choices fetch results before redrawing; keep that bounded intent
    // alive longer than a cached shading toggle. No rendering/data is delayed,
    // and animations themselves add no per-frame broadcast DOM mutations.
    shadeObserver = new MutationObserver(schedule);
    shadeObserver.observe(svg, { subtree: true, childList: true, attributes: true, attributeFilter: ["fill"] });
    shadeTimer = setTimeout(() => {
      if (shadeObserver) shadeObserver.disconnect();
      shadeObserver = null;
      byNode.clear();
      byUnit.clear();
    }, electionChange ? 15000 : 1200);
    schedule();
  }

  function visibleClone(el) {
    if (el.style.display === "none" || el.style.visibility === "hidden" || el.classList.contains('hidden')) return null;
    if (el.tagName.toLowerCase() === "g" && (el === zoomLayerEl || el.parentNode === zoomLayerEl)) {
      const style = getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden") return null;
    }
    if (el.matches("defs, clipPath, mask")) return el.cloneNode(true);
    const clone = el.cloneNode(false);
    clone.classList.remove("map-fade-in");
    if (el.childNodes.length) {
      for (const child of el.childNodes) {
        const copy = child.nodeType === 1 ? visibleClone(child) : child.cloneNode(true);
        if (copy) clone.appendChild(copy);
      }
    } else clone.textContent = el.textContent;
    return clone;
  }

  function snapshot(svg, ticket) {
    const bounds = svg.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return null;
    const copy = visibleClone(svg);
    copy.removeAttribute("id");
    copy.classList.add("map-view-ghost");
    copy.style.willChange = "transform, opacity";
    copy.setAttribute("aria-hidden", "true");
    copy.setAttribute("focusable", "false");
    Object.assign(copy.style, { left: `${bounds.left}px`, top: `${bounds.top}px`, width: `${bounds.width}px`, height: `${bounds.height}px` });
    // Prefix clip/gradient IDs: a second SVG must not shadow the real tiles'
    // definitions or break their labels during a rapid return to geography.
    const ids = new Map();
    copy.querySelectorAll("[id]").forEach((el) => {
      const old = el.id;
      el.id = `map-transition-${ticket}-${old}`;
      ids.set(old, el.id);
    });
    copy.querySelectorAll("*").forEach((el) => {
      for (const attr of [...el.attributes]) {
        const value = attr.value.replace(/url\(#([^)]*)\)/g, (all, id) => ids.has(id) ? `url(#${ids.get(id)})` : all);
        if (value !== attr.value) el.setAttribute(attr.name, value);
        if ((attr.name === "href" || attr.name === "xlink:href") && ids.has(attr.value.slice(1))) el.setAttribute(attr.name, `#${ids.get(attr.value.slice(1))}`);
      }
    });
    // Outside #map, so broadcast snapshots never transmit a temporary copy.
    // The app enters fullscreen on documentElement, which includes this host.
    document.body.appendChild(copy);
    return copy;
  }

  // A lightweight signature of painted map layers, not helper overlays. This
  // detects a same-layer constituency redraw as well as switching countries.
  // Only inspect visible layers and one path per layer; do not walk hidden maps.
  function paintedLayers() {
    const layers = [];
    for (const layer of zoomLayerEl.children) {
      if (layer.tagName.toLowerCase() !== "g" || layer.style.display === "none") continue;
      const cls = layer.getAttribute("class") || "";
      if (SKIP.test(cls)) continue;
      const style = getComputedStyle(layer);
      if (style.display === "none" || style.visibility === "hidden") continue;
      // Usually the first path is enough. Do not allocate a list of every
      // township/district on every animation frame.
      let shape = layer.querySelector("path[d], rect[width]");
      if (shape && (shape.style.display === "none" || !shape.getBoundingClientRect().width)) {
        shape = Array.from(layer.querySelectorAll("path[d], rect[width]")).find(el => el.style.display !== "none" && el.getBoundingClientRect().width > 0);
      }
      if (shape) layers.push({ layer, shape, geometry: shape.getAttribute("d") || `${shape.getAttribute("x")}:${shape.getAttribute("y")}:${shape.getAttribute("width")}` });
    }
    return layers;
  }

  function samePaint(a, b) {
    return a.length === b.length && a.every((v, i) => v.layer === b[i].layer && v.shape === b[i].shape && v.geometry === b[i].geometry);
  }

  function navigationState() {
    return [location.pathname, location.search, document.title, typeof mode === "undefined" ? "" : mode,
      typeof activeCountryMap === "undefined" ? "" : activeCountryMap,
      typeof currentStateFips === "undefined" ? "" : currentStateFips,
      typeof currentDistrictFips === "undefined" ? "" : currentDistrictFips,
      typeof houseView === "undefined" ? "" : houseView,
      typeof currentOfficeType === "undefined" ? "" : currentOfficeType,
      typeof currentNationalOfficeType === "undefined" ? "" : currentNationalOfficeType,
      typeof selectedRaceId === "undefined" ? "" : selectedRaceId,
      typeof sleg === "undefined" ? "" : `${sleg.chamber}:${sleg.districtId}`,
      typeof appLayout === "undefined" ? "" : appLayout.className].join("|");
  }

  // ---------- one continuous movement between two views ----------
  // Into a country, state or constituency the camera flies from the clicked shape to where the new map draws it; Back flies the other way. The old map (photographed at the click) and the new one
  // (photographed once it is drawn, dots and insets included) travel the same path and cross-fade on the way, so there is no cut, no jump at the hand-over and no second movement.
  const clamp = (v, low, high) => Math.min(high, Math.max(low, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const spring = (t) => t >= 1 ? 1 : (1 - (1 + SPRING * t) * Math.exp(-SPRING * t)) / (1 - (1 + SPRING) * Math.exp(-SPRING));
  const smooth = (t) => t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t);
  // The old map is a picture taken once: it washes out as it grows large, before its enlargement shows as blocks (a late new map can leave it on screen a while).
  const washed = (s) => 1 - 0.6 * smooth(Math.log(s / 2.5) / Math.log(4));        // full strength to 2.5 times its size, 40% from 10 times
  const centreOf = (r) => [r.left + r.width / 2, r.top + r.height / 2];
  const usable = (r) => !!r && r.width > 1 && r.height > 1;

  function idOf(el) {
    const datum = el && el.__data__;
    const data = datum && (datum.data || datum);
    const id = data && (data.id ?? (data.properties && (data.properties.fips ?? data.properties.id)));
    return id == null ? null : String(id);
  }

  // Where a shape's main body is on screen: far-off islands and territories must not steer the camera.
  function mainBox(el) {
    const d = el.getAttribute("d"), matrix = el.getScreenCTM && el.getScreenCTM();
    if (!d || !matrix) return el.getBoundingClientRect();
    const parts = [];
    for (const piece of d.split("M")) {
      const n = piece.match(/-?\d+(?:\.\d+)?(?:e-?\d+)?/g);
      if (!n || n.length < 6) continue;
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (let i = 0; i + 1 < n.length; i += 2) {
        const x = +n[i], y = +n[i + 1];
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        if (y > y1) y1 = y;
      }
      parts.push([x0, y0, x1, y1]);
    }
    if (!parts.length) return el.getBoundingClientRect();
    const area = (p) => (p[2] - p[0]) * (p[3] - p[1]);
    parts.sort((a, b) => area(b) - area(a));
    const main = parts[0], box = main.slice(), reach = 0.5 * Math.max(main[2] - main[0], main[3] - main[1]);
    for (const p of parts) {
      const gap = Math.max(p[0] - main[2], main[0] - p[2], p[1] - main[3], main[1] - p[3], 0);
      if (gap > reach || area(p) < area(main) * 0.02) continue;
      box[0] = Math.min(box[0], p[0]); box[1] = Math.min(box[1], p[1]); box[2] = Math.max(box[2], p[2]); box[3] = Math.max(box[3], p[3]);
    }
    return { left: matrix.a * box[0] + matrix.e, top: matrix.d * box[1] + matrix.f, width: matrix.a * (box[2] - box[0]), height: matrix.d * (box[3] - box[1]) };
  }

  // A speck (Andorra on the world map) is given a little size about its own centre, so the camera still has somewhere to fly from.
  function atLeast(r, size) {
    const most = Math.max(r.width, r.height);
    if (!most || most >= size) return r;
    const [x, y] = centreOf(r), k = size / most;
    return { left: x - r.width * k / 2, top: y - r.height * k / 2, width: r.width * k, height: r.height * k };
  }

  // Where the map itself is on screen: every unit of the painted layers, not the inset boxes, dots or pins around it.
  function contentBox(layers) {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const { layer } of layers) {
      for (const el of layer.querySelectorAll("path[d], rect[width]")) {
        if (el.closest(".baked-inset-layer, .seat-dots-layer, .cities-layer")) continue;
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height) continue;
        x0 = Math.min(x0, r.left); y0 = Math.min(y0, r.top); x1 = Math.max(x1, r.right); y1 = Math.max(y1, r.bottom);
      }
    }
    return x1 > x0 ? { left: x0, top: y0, width: x1 - x0, height: y1 - y0 } : null;
  }

  function shapeById(svg, id) {
    return id == null ? null : shapes(svg).find((el) => el.tagName.toLowerCase() === "path" && idOf(el) === id) || null;
  }

  function navigationFocus(svg, args, name) {
    if (clickedShape && svg.contains(clickedShape)) return clickedShape;
    const id = name === 'showDistrictCounties' ? args[1]
      : args[0] && typeof args[0] === "object" ? args[0].id : args[0];
    return shapeById(svg, id == null ? null : String(id));
  }

  // One zoom that carries box `a` onto box `b`: at(e) is the scale and the place of a's centre, e from 0 to 1. Exponential about a fixed point, so it feels even at any size.
  function cameraPath(a, b) {
    const S = clamp(Math.min(b.width / a.width, b.height / a.height), 1 / 90, 90);     // (a small country is some 60 times smaller on the world map)
    const from = centreOf(a), to = centreOf(b);
    const at = (e) => {
      const s = Math.pow(S, e), u = Math.abs(S - 1) < 1e-3 ? e : (s - 1) / (S - 1);
      return { s, x: lerp(from[0], to[0], u), y: lerp(from[1], to[1], u) };
    };
    return { at, from, S };
  }

  // The CSS transform (origin at the element's own corner) that shows the screen point `anchor` at scale s and place (x, y).
  function placed(anchor, at, origin) {
    return `translate(${(at.x - origin.left - at.s * (anchor[0] - origin.left)).toFixed(2)}px,${(at.y - origin.top - at.s * (anchor[1] - origin.top)).toFixed(2)}px) scale(${at.s.toFixed(5)})`;
  }

  const timelineNow = () => (document.timeline && document.timeline.currentTime) ?? performance.now();

  function beginNavigation(name, args, readyOnDraw = false) {
    const svg = document.querySelector("#map svg.app-svg");
    if (!svg || !svg.animate || !motionAllowed()) { cancelEffects(); return; }
    // Stop a camera's old end callback from entering a superseded view after
    // Back/a second navigation. Never interrupt per-path live result colours.
    if (window.d3) for (const layer of zoomLayerEl.children) {
      if (layer.__transition) d3.select(layer).interrupt();
    }
    const before = paintedLayers();
    if (!before.length) {
      if (navigation) cancelEffects();
      return; // retain the initial deep-link shading observer while data loads
    }
    const outward = /^(backTo|zoomOut|slegBack|slegReturnToChamberMap)/.test(name);
    const crossfadeOnly = /^(selectElection|setWorldYear|switchNationalYear)$/.test(name);     // the same place in other colours: nothing moves
    const bounds = svg.getBoundingClientRect();
    const subdivisionChange = name === 'changeSubdivisions';
    const focusShape = subdivisionChange || crossfadeOnly || outward ? null : navigationFocus(svg, args, name);
    const fromBox = subdivisionChange || crossfadeOnly ? null : outward ? contentBox(before) : focusShape && atLeast(mainBox(focusShape), 8);
    const fromWorld = typeof showingWorld !== "undefined" && showingWorld;
    const returning = outward ? trail[trail.length - 1] || null : null;
    const entering = !outward && usable(fromBox) && focusShape ? { id: idOf(focusShape), box: fromBox } : null;
    cancelEffects();
    const ticket = sequence;
    ghost = snapshot(svg, ticket);
    if (!ghost) return;
    ghost.classList.add("map-navigation-ghost");
    // City pins belong to the source view, not the destination. Do not carry
    // their frozen labels across another state's map during the handoff.
    ghost.querySelectorAll('.cities-layer').forEach(layer => layer.remove());
    ghost.dataset.navigation = name;
    const copy = ghost;
    // Keep the renderer invisible while it resets projections/layers. A
    // transparent outgoing SVG cannot mask the destination on its own.
    // WAAPI holds do not put hidden styles into broadcast DOM snapshots.
    const conceal = animate(svg, [{ opacity: 0 }, { opacity: 0 }], 1, "forwards");
    const widgetLayer = document.getElementById("map-widget-layer");
    const widgets = widgetLayer && animate(widgetLayer, [{ opacity: 0 }, { opacity: 0 }], 1, "forwards");
    const intent = { observer: null, timeout: null, frame: null, ready: false, cameraStarted: false, redrawn: false,
      before, state: navigationState(), pending: 0, geometryPending: 0, nativeZoom: /^zoomInto/.test(name), target: args[0], entered: false,
      animations: [conceal, widgets], curtains: [], changedAt: performance.now(), paintedAt: 0, force: false };
    const play = (el, frames, duration, fill, options) => {
      const animation = animate(el, frames, duration, fill, options);
      intent.animations.push(animation);
      return animation;
    };

    // The map's frame changes size when sidebars (beside it, or under it on a phone) come or go, which can happen at the click or a moment later. The mask over the window takes the new frame
    // at once (a mask animated by the page would stall, over the sidebars, while the page is busy drawing), and the room the sidebars take fades in from the map's own background.
    const inset = (r) => `inset(${r.top}px ${innerWidth - r.left - r.width}px ${innerHeight - r.top - r.height}px ${r.left}px)`;
    const reframe = () => {
      const old = intent.frame_, now = svg.getBoundingClientRect();
      if (!old || (Math.abs(old.left - now.left) <= 2 && Math.abs(old.top - now.top) <= 2 && Math.abs(old.width - now.width) <= 2 && Math.abs(old.height - now.height) <= 2)) return;
      intent.frame_ = now;
      ghostHost.style.clipPath = inset(now);
      const paper = [document.getElementById("map"), document.body].map((el) => el && getComputedStyle(el).backgroundColor).find((c) => c && c !== "rgba(0, 0, 0, 0)" && c !== "transparent") || "#fff";
      const strips = [
        { left: old.left, top: old.top, width: now.left - old.left, height: old.height },                               // left of the new frame
        { left: now.right, top: old.top, width: old.right - now.right, height: old.height },                            // right of it
        { left: now.left, top: old.top, width: now.width, height: now.top - old.top },                                  // above
        { left: now.left, top: now.bottom, width: now.width, height: old.bottom - now.bottom },                         // below
      ];
      for (const r of strips) {
        if (r.width < 8 || r.height < 8) continue;
        const curtain = document.createElement("div");
        curtain.className = "map-navigation-curtain";
        Object.assign(curtain.style, { position: "fixed", left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`, background: paper, pointerEvents: "none", zIndex: "4" });
        document.body.appendChild(curtain);
        intent.curtains.push(curtain);
        play(curtain, [{ opacity: 1 }, { opacity: 0 }], REFRAME_MS, "forwards", { easing: "ease-in-out" });
      }
    };

    const startCamera = () => {
      intent.cameraStarted = true;
      // Remembered only once the view really is changing: a Back button may first call a "back" that has nothing to do.
      if (outward) trail.pop();
      else if (entering) {
        if (fromWorld) trail.length = 0;
        trail.push(entering);
      }
      const destination = svg.getBoundingClientRect();
      // A stationary mask over the window contains the moving snapshots. Clipping
      // a moving SVG itself would also scale the clip over the sidebars.
      ghostHost = document.createElement("div");
      ghostHost.className = "map-navigation-mask";
      Object.assign(ghostHost.style, { position: "fixed", left: "0", top: "0", width: "100%", height: "100%", overflow: "hidden", pointerEvents: "none", zIndex: "4", clipPath: inset(bounds) });
      document.body.appendChild(ghostHost);
      ghostHost.appendChild(copy);
      Object.assign(copy.style, { position: "absolute", left: `${bounds.left}px`, top: `${bounds.top}px`, transformOrigin: "0 0" });
      intent.frame_ = bounds;

      let from = usable(fromBox) ? fromBox : null, to = null;
      if (from && outward) to = returning && returning.box;
      else if (from) {
        const known = entering && arrivals.get(`${name}:${entering.id}`);
        if (known) to = { left: destination.left + known[0] * destination.width, top: destination.top + known[1] * destination.height, width: known[2] * destination.width, height: known[3] * destination.height };
        else {
          const scale = Math.min(destination.width * AIM / from.width, destination.height * AIM / from.height);
          to = { width: from.width * scale, height: from.height * scale };
          to.left = destination.left + (destination.width - to.width) / 2;
          to.top = destination.top + (destination.height - to.height) / 2;
        }
      }
      intent.from = from;
      intent.to = to;
      intent.startedAt = timelineNow();
      if (from && usable(to)) {
        intent.path = cameraPath(from, to);
        intent.duration = clamp(CAMERA_MIN_MS + 70 * Math.abs(Math.log(intent.path.S)), CAMERA_MIN_MS, CAMERA_MAX_MS);
        // How far along the path the camera is, `t` ms after it set off. Zooming in, it then drifts on until the new map is ready (arrive() follows the same line).
        const drift = intent.path.S > 1.5 ? Math.log(CREEP) / Math.log(intent.path.S) : 0, flight = intent.duration;
        intent.progress = (t) => t <= flight ? spring(t / flight) : 1 + drift * (1 - Math.exp(-(t - flight) / CREEP_MS));
        const total = flight + (drift ? CREEP_FOR_MS : 0), times = [];
        for (let i = 0; i <= STEPS; i += 1) times.push(flight * i / STEPS);
        for (let i = 1; drift && i <= 12; i += 1) times.push(flight + CREEP_FOR_MS * i / 12);
        const frames = times.map((t) => {
          const along = intent.path.at(intent.progress(t));
          return { offset: Math.min(1, t / total), transform: placed(intent.path.from, along, bounds), opacity: washed(along.s) };
        });
        // No start time is set: the browser starts the clock with the first frame it actually paints. Set at the click, the page's own drawing swallowed the first third of the flight.
        intent.camera = play(copy, frames, total, "forwards", { easing: "linear" });
      } else {
        intent.duration = CAMERA_MIN_MS;
        const grow = crossfadeOnly || subdivisionChange ? 1 : outward ? 0.96 : 1.05;
        const middle = centreOf(bounds);
        play(copy, [{ transform: placed(middle, { s: 1, x: middle[0], y: middle[1] }, bounds) },
          { transform: placed(middle, { s: grow, x: middle[0], y: middle[1] }, bounds) }], intent.duration, "forwards");
      }
      reframe();
    };

    // The new map is drawn: photograph it, set it where the old one shows the same ground, and let the two finish the journey together.
    const arrive = () => {
      intent.ready = true;
      intent.observer.disconnect();
      clearTimeout(intent.timeout);
      if (typeof SeatDots !== "undefined") SeatDots.draw();       // now, not after its own short delay: the dots travel with their map
      const destination = svg.getBoundingClientRect();
      const arrival = snapshot(svg, `${ticket}-arrival`);
      if (!arrival) { cancelEffects(); return; }
      arrival.classList.add("map-navigation-arrival");
      Object.assign(arrival.style, { position: "absolute", left: `${destination.left}px`, top: `${destination.top}px`, transformOrigin: "0 0", willChange: "opacity", opacity: "0.001" });
      ghostHost.appendChild(arrival);
      // Two frames, so the photograph is painted (unseen) before the clock of the cross-fade starts: painting a heavy map takes a while, and would otherwise swallow the fade.
      requestAnimationFrame(() => requestAnimationFrame(() => { if (ticket === sequence) land(arrival, destination); }));
    };
    const land = (arrival, destination) => {
      const after = paintedLayers();

      if (intent.camera && typeof intent.camera.startTime === "number") intent.startedAt = intent.camera.startTime;
      else if (intent.camera) intent.startedAt = timelineNow();     // not painted yet: the flight has not begun
      const reached = Math.max(0, timelineNow() - intent.startedAt);
      const end = Math.max(intent.duration, reached + ARRIVAL_MIN_MS);
      const span = end - reached;
      let target = null;
      if (intent.path) {
        const back = outward && returning && shapeById(svg, returning.id);
        target = outward ? (back ? atLeast(mainBox(back), 8) : intent.to) : contentBox(after);
        if (!outward && entering && usable(target)) arrivals.set(`${name}:${entering.id}`, [(target.left - destination.left) / destination.width, (target.top - destination.top) / destination.height,
          target.width / destination.width, target.height / destination.height]);
      }
      const frames = [], leaving = [];
      if (usable(target)) {
        const here = centreOf(target), natural = clamp(Math.min(target.width / intent.from.width, target.height / intent.from.height), 1 / 90, 90);
        for (let i = 0; i <= STEPS; i += 1) {
          const along = intent.path.at(intent.progress(reached + span * i / STEPS)), w = smooth(i / STEPS);
          const s = Math.pow(along.s / natural, 1 - w), x = lerp(along.x, here[0], w), y = lerp(along.y, here[1], w);
          frames.push({ transform: placed(here, { s, x, y }, destination) });
          leaving.push({ transform: placed(intent.path.from, { s: s * natural, x, y }, bounds) });     // the old map steers to the same spot, so the two stay on top of each other
        }
        if (natural < 1) arrival.style.willChange = "transform, opacity";     // drawn once at its own size and scaled: never re-drawn huge
      } else {
        const middle = centreOf(destination), grow = crossfadeOnly || subdivisionChange ? 1 : outward ? 1.05 : 0.96;
        for (const s of [grow, 1]) frames.push({ transform: placed(middle, { s, x: middle[0], y: middle[1] }, destination) });
      }
      const move = play(arrival, frames, span, "both", { easing: usable(target) ? "linear" : EASE });
      const strength = intent.path ? washed(intent.path.at(intent.progress(reached)).s) : 1;     // carry on from where the wash has got to
      if (leaving.length) {
        if (intent.camera) intent.camera.cancel();
        play(copy, leaving, span, "both", { easing: "linear" });
      }
      const dissolve = Math.max(span * 0.5, Math.min(span * 0.75, DISSOLVE_MS));
      const appear = play(arrival, [{ opacity: 0 }, { opacity: 1 }], dissolve, "both", { easing: "ease-in-out" });
      const leave = play(copy, [{ opacity: strength }, { opacity: 0 }], dissolve, "forwards", { easing: "ease-in-out" });
      if (widgetLayer) {
        play(widgetLayer, [{ opacity: 0 }, { opacity: 1 }], span * 0.8, "both", { easing: "ease-in" });      // with the map, faint while it is still large
      }
      // No start times are set above: the landing, like the flight, begins with its first painted frame, so painting a heavy map cannot swallow it.
      const landed = () => {
        if (ticket !== sequence) return;
        // The map itself, identical beneath its photograph; the photograph then fades, covering any small difference.
        if (conceal) conceal.cancel();
        if (widgets) widgets.cancel();
        copy.remove();
        intent.curtains.forEach((curtain) => curtain.remove());
        const fade = play(arrival, [{ opacity: 1 }, { opacity: 0 }], FINISH_MS, "forwards");
        viewTimer = setTimeout(() => {
          if (ticket !== sequence) return;
          cancelEffects();
          // Geometry can arrive before the selected race's result request.
          // Keep the existing bounded fill interpolation for that later redraw.
          if (motionAllowed()) shadeChange(svg, true);
        }, fade ? FINISH_MS : 0);
      };
      const wait = () => { if (ticket === sequence) viewTimer = setTimeout(landed, span + 20); };
      if (move) move.ready.then(wait, () => {}); else wait();      // cancelled before it began: nothing left to finish
    };

    const finish = () => {
      intent.frame = null;
      if (ticket !== sequence || !motionAllowed() || !ghost || intent.ready) return;
      if (!intent.cameraStarted) startCamera();
      else reframe();
      // Let the camera paint its first frame before the work of photographing the new map: once under way it is carried by the compositor, which that work does not stop.
      if (!intent.force && intent.camera && intent.camera.startTime === null) { schedule(); return; }
      // A native zoom's delayed enter callback belongs to this same gesture.
      // Its intermediate transform is not a destination ready to reveal.
      if (intent.nativeZoom && !intent.entered) return;
      const after = paintedLayers();
      if (!after.length) return;
      if (intent.geometryPending && !outward) return; // a detail outline is not its subdivisions; an already painted parent needs no refresh wait
      // Fresh geometry is usable while its result/sidebar requests finish.
      // The old SVG must not cover an already drawn destination for seconds.
      if (!intent.force && intent.pending && samePaint(before, after) && !intent.redrawn) return;
      if (samePaint(before, after)) {
        if (!intent.redrawn) return;
        if (!readyOnDraw && intent.state === navigationState()) {
          cancelEffects(); // same view redrawn, not a geometric navigation
          return;
        }
      }
      if (!intent.paintedAt) intent.paintedAt = performance.now();
      // Geometry and the renderer's final fit/fade must settle behind the
      // source, rather than briefly exposing an intermediate state polygon.
      if (!intent.force && after.some(({ layer }) => layer.__transition || Number(getComputedStyle(layer).opacity) < .999)) {
        schedule();
        return;
      }
      if (typeof appLayout !== "undefined" && appLayout.getAnimations
        && appLayout.getAnimations().some(animation => animation.transitionProperty === "grid-template-columns" && animation.playState === "running")) {
        schedule();
        return;
      }
      const destination = svg.getBoundingClientRect();
      // Sidebar layout can finish after the renderer's first fit. Correct
      // the projection behind the snapshot, not visibly after the reveal.
      const size = `${Math.round(destination.width)}:${Math.round(destination.height)}`;
      if ((Math.abs(Number(svg.getAttribute("width")) - destination.width) > 1
        || Math.abs(Number(svg.getAttribute("height")) - destination.height) > 1)
        && intent.refit !== size && typeof rerenderCurrentView === "function") {
        intent.refit = size;
        rerenderCurrentView();
        schedule();
        return;
      }
      const fit = `${destination.left}:${destination.top}:${destination.width}:${destination.height}:`
        + after.map(({ layer, geometry }) => `${layer.getAttribute("transform")}:${geometry}`).join("|");
      const now = performance.now();
      const stirring = (now - intent.changedAt < SETTLE_QUIET_MS || intent.pending > 0) && now - intent.paintedAt < SETTLE_MAX_MS;
      if (!intent.force && (intent.fit !== fit || stirring)) {
        intent.fit = fit;
        schedule();
        return;
      }
      arrive();
    };
    const schedule = () => {
      if (intent.frame == null && !intent.ready) intent.frame = requestAnimationFrame(finish);
    };
    // Taking too long: show what is drawn, or let the old map fade away. Never a hard cut.
    const giveUp = () => {
      if (ticket !== sequence || intent.ready) return;
      const after = paintedLayers();
      if (after.length && !samePaint(before, after)) { intent.force = true; finish(); if (intent.ready) return; }
      intent.ready = true;
      intent.observer.disconnect();
      if (conceal) conceal.cancel();
      if (widgets) widgets.cancel();
      play(svg, [{ opacity: 0 }, { opacity: 1 }], 220, "none");
      const fade = play(copy, [{ opacity: 1 }, { opacity: 0 }], 220, "forwards");
      viewTimer = setTimeout(() => { if (ticket === sequence) cancelEffects(); }, fade ? 230 : 0);
    };
    intent.observer = new MutationObserver(records => {
      if (records.some(record => record.type === "childList" || record.attributeName === "d" || record.attributeName === "fill")) {
        intent.redrawn = true;
        intent.changedAt = performance.now();
      }
      schedule();
    });
    intent.observer.observe(zoomLayerEl, { subtree: true, childList: true, attributes: true, attributeFilter: ["d", "fill", "style", "transform", "width"] });
    intent.timeout = setTimeout(() => {
      if (ticket !== sequence) return;
      if (intent.geometryPending) intent.timeout = setTimeout(giveUp, 8000 - MAX_NAVIGATION_HOLD_MS);
      else giveUp();
    }, MAX_NAVIGATION_HOLD_MS);
    navigation = intent;
    intent.schedule = schedule;
    schedule();
  }

  // All existing country/region/constituency entry points share this lifecycle.
  // Calls execute immediately and retain their return values. Wrapping the
  // established naming convention also covers history/tablet/programmatic entry,
  // and newly added countries, without changing each renderer or its public API.
  const NAVIGATION_NAME = /^(?:enter[A-Z].*|backTo[A-Z].*|zoomInto[A-Z].*|showDistrictCounties|zoomOutToNational|setWorldYear|switchNationalYear|sleg(?:SelectChamber|SelectDistrict|ReturnToChamberMap|Back|EnterFromUrl))$/;
  const navigationWrappers = new Map();
  for (const name of Object.getOwnPropertyNames(window)) {
    if (!NAVIGATION_NAME.test(name) || typeof window[name] !== "function") continue;
    const original = window[name];
    const source = Function.prototype.toString.call(original);
    const mayRenderLater = original.constructor.name === "AsyncFunction" || /\.then\s*\(|\bawait\b|\.on\(["']end["']/.test(source);
    const yearGuard = source.match(/if\s*\(\s*!worldCountryEntryAllowed\(["']([A-Z]{3})["']\)\s*\)\s*return/);
    window[name] = function (...args) {
      const outer = navigationDepth === 0;
      const handoff = navigation && navigation.nativeZoom && !navigation.entered && /^enter/.test(name) && String(args[0]) === String(navigation.target);
      if (handoff) navigation.entered = true;
      // A country's existing year guard must remain a visual no-op too.
      if (outer && yearGuard && !worldCountryEntryAllowed(yearGuard[1])) cancelEffects();
      else if (outer && !handoff) beginNavigation(name, args, /^(setWorldYear|switchNationalYear)$/.test(name));
      const intent = navigation;
      navigationDepth += 1;
      try { return original.apply(this, args); }
      finally {
        navigationDepth -= 1;
        if (handoff && navigation === intent) intent.schedule();
        if (outer && intent && navigation === intent && intent.nativeZoom && !intent.entered
          && ![...zoomLayerEl.children].some(layer => layer.__transition)) cancelEffects();
        if (outer && !handoff && !mayRenderLater && intent && navigation === intent && intent.state === navigationState() && samePaint(intent.before, paintedLayers())) {
          cancelEffects(); // guarded/no-op entry, not an eight-second old-map overlay
        }
      }
    };
    Object.defineProperty(window[name], "name", { value: original.name, configurable: true });
    Object.defineProperty(window[name], "length", { value: original.length, configurable: true });
    window[name].__mapNavigationMotion = true;
    navigationWrappers.set(original, window[name]);
  }
  // A few manifest entries saved a function reference before this script
  // loaded (for example), rather than calling it by its global name.
  const registries = [];
  if (typeof WORLD_2026_SHELLS !== "undefined") registries.push(WORLD_2026_SHELLS);
  if (typeof WORLD_YEAR_COUNTRIES !== "undefined") registries.push(...Object.values(WORLD_YEAR_COUNTRIES));
  for (const registry of registries) for (const entry of Object.values(registry)) {
    if (entry && navigationWrappers.has(entry.enter)) entry.enter = navigationWrappers.get(entry.enter);
  }

  // Detail renderers often draw an outline, then fetch their real sub-units.
  // Follow those existing promises so the outline is not mistaken for the
  // finished map. Do not replace fetch, consume responses, add requests, or
  // change the loaders' returned promises and cache/deduplication behavior.
  for (const name of Object.getOwnPropertyNames(window)) {
    const detailGeometry = /^(?:fetchDenmarkOpstillingskredse|fetchDenmarkOverseasData)$/.test(name);
    const inset = name === "renderBakedInsets";          // inset maps belong to the picture the camera lands on
    if ((!/^(?:fetch|load)[A-Z].*(?:Geojson|GeoJSON|Geometry|Boundaries|Districts|Counties|Constituencies|Electorates|Municipalities)$/.test(name) && !detailGeometry && !inset) || typeof window[name] !== "function") continue;
    // Optional overlays must not hide ready geometry behind the old map.
    if (/(?:Cities|Places|TimezoneBoundary|TimezoneLines)$/.test(name) || /^(?:loadRaces|fetchAndCacheRaces)$/.test(name)) continue;
    const original = window[name];
    const tracked = function (...args) {
      const intent = navigation;
      const result = original.apply(this, args);
      if (intent && navigation === intent && !intent.ready && result && typeof result.then === "function") {
        intent.pending += 1;
        const geometryOnly = detailGeometry || /(?:Geojson|GeoJSON|Geometry|Boundaries|Municipalities)$/.test(name);
        if (geometryOnly) intent.geometryPending += 1;
        const settled = () => {
          intent.pending -= 1;
          if (geometryOnly) intent.geometryPending -= 1;
          if (navigation === intent) intent.schedule();
        };
        result.then(settled, settled);
      }
      return result;
    };
    Object.defineProperty(tracked, "name", { value: original.name, configurable: true });
    Object.defineProperty(tracked, "length", { value: original.length, configurable: true });
    window[name] = tracked;
  }

  // Capture before the existing handlers draw, including keyboard/programmatic
  // clicks. No country's renderer, data, event handlers or zoom is replaced.
  function changeSubdivision(target) {
    cancelEffects();
    const layer = typeof countyLayer !== 'undefined' && countyLayer.node();
    if (!layer || !layer.children.length || !motionAllowed()) return;
    // Clone only the outgoing subdivisions, not the whole SVG/country/widget
    // tree. The camera and map stay visible while the destination is fetched.
    const sourceSvg = layer.ownerSVGElement;
    const bounds = sourceSvg.getBoundingClientRect();
    const copy = sourceSvg.cloneNode(false);
    copy.removeAttribute('id');
    copy.classList.add('map-view-ghost', 'subdivision-transition-ghost');
    copy.setAttribute('aria-hidden', 'true');
    Object.assign(copy.style, { pointerEvents: 'none', position: 'fixed', left: `${bounds.left}px`,
      top: `${bounds.top}px`, width: `${bounds.width}px`, height: `${bounds.height}px`,
      background: 'transparent', overflow: 'hidden', zIndex: '4' });
    const camera = zoomLayerEl.cloneNode(false);
    camera.removeAttribute('id');
    camera.appendChild(layer.cloneNode(true));
    copy.appendChild(camera);
    for (const el of copy.querySelectorAll('[id]')) el.removeAttribute('id');
    // Outside #map: broadcast snapshots must not transmit a temporary
    // duplicate of thousands of municipality paths during this fade.
    document.body.appendChild(copy);
    const ticket = sequence;
    const intent = { copy, observer: null, timeout: null };
    const release = () => {
      intent.observer.disconnect();
      clearTimeout(intent.timeout);
      copy.remove();
      if (subdivisionMotion === intent) subdivisionMotion = null;
    };
    intent.observer = new MutationObserver(() => {
      if (ticket !== sequence) return release();
      if (layer.getAttribute('data-subdivision') !== target) return;
      intent.observer.disconnect();
      clearTimeout(intent.timeout);
      // Final geometry/shading has already been painted. These compositor
      // fades add no timer before the new map becomes usable.
      animate(layer, [{ opacity: .3 }, { opacity: 1 }], 160);
      const fade = animate(copy, [{ opacity: 1 }, { opacity: 0 }], 160);
      if (fade) fade.addEventListener('finish', release, { once: true });
      else release();
    });
    intent.observer.observe(layer, { attributes: true, attributeFilter: ['data-subdivision'] });
    intent.timeout = setTimeout(release, 10000);
    subdivisionMotion = intent;
  }

  document.addEventListener("click", (event) => {
    const shape = event.target.closest && event.target.closest("#map svg.app-svg path, #map svg.app-svg rect");
    clickedShape = shape || null;
    const button = event.target.closest && event.target.closest("#color-mode-toggle button, #subdivision-toggle button");
    const electionChoice = event.target.closest && event.target.closest("#race-selector, #map svg.app-svg, button[data-office], #national-office-toggle [data-office], .election-type-toggle button");
    if (!button && !electionChoice) {
      cancelEffects();
      return;
    }
    if (button && (button.disabled || button.classList.contains("active"))) return;
    if (!motionAllowed()) { cancelEffects(); return; }
    const svg = document.querySelector("#map svg.app-svg");
    if (!svg || !svg.animate) return;
    if (button && button.closest('#subdivision-toggle')) {
      changeSubdivision(button.dataset.subdivision === 'MUNICIPALITY' ? 'municipal' : 'county');
      return;
    }
    const office = event.target.closest && event.target.closest("button[data-office], #national-office-toggle [data-office]");
    if (office && !button) {
      if (office.disabled || office.classList.contains("active")) return;
      // A map that keeps its layout for every election (the countries with insets) only changes colour: no movement, no cross-fade.
      if (typeof electionChoiceKeepsMap === "function" && electionChoiceKeepsMap()) { shadeChange(svg, true); return; }
      beginNavigation("selectElection", [], true);
      return;
    }
    // loadRaces selects the initial race with .click(). That selection and
    // its results request belong to the ongoing navigation, not a new fade.
    if (navigation && !event.isTrusted && !button && event.target.closest("#race-selector")) return;
    // Geometry entry points own their entire gesture, including the old D3
    // zoom's asynchronous enter callback. Do not cancel them to shade a click.
    if (!button && shape) return;
    shadeChange(svg, !button);
  }, true);
  document.addEventListener("change", (event) => {
    if (!event.target.closest("#race-selector select")) return;
    const svg = document.querySelector("#map svg.app-svg");
    if (svg && svg.animate && motionAllowed()) shadeChange(svg, true);
  }, true);
  if (reducedMotion) {
    if (reducedMotion.addEventListener) reducedMotion.addEventListener("change", cancelEffects);
    else reducedMotion.addListener(cancelEffects);
  }
  window.addEventListener("resize", () => { trail.length = 0; cancelEffects(); });       // the places remembered for Back were of the old size
  window.addEventListener("pagehide", cancelEffects);
  document.addEventListener("visibilitychange", () => { if (document.hidden) cancelEffects(); });

  function isHidden(el) {
    return el.style.display === "none";
  }

  const observer = new MutationObserver((records) => {
    for (const rec of records) {
      const el = rec.target;
      if (el.parentNode !== zoomLayerEl || el.tagName.toLowerCase() !== "g") continue;
      if (SKIP.test(el.getAttribute("class") || "")) continue;
      const hidden = isHidden(el);
      const was = lastHidden.get(el);
      lastHidden.set(el, hidden);
      if (was === true && hidden === false) fadeIn(el);
    }
  });

  function fadeIn(el) {
    if (!motionAllowed() || ghost) return;
    // A layer that already runs its own d3 fade (state/district layers do) must not get a second one on top.
    if (el.__transition) return;
    // Restart the CSS animation without forcing a synchronous layout read: drop the class now, re-add it next frame.
    el.classList.remove("map-fade-in");
    requestAnimationFrame(() => el.classList.add("map-fade-in"));
    el.dataset.fadeCount = String((Number(el.dataset.fadeCount) || 0) + 1);
    setTimeout(() => el.classList.remove("map-fade-in"), DURATION_MS + 60);
  }

  Array.from(zoomLayerEl.children).forEach((el) => lastHidden.set(el, isHidden(el)));
  observer.observe(zoomLayerEl, { attributes: true, attributeFilter: ["style"], subtree: true });
  // Direct links (for example /state/48?race=...) render asynchronously too,
  // without a click to start an intent in this document.
  const initialSvg = document.querySelector("#map svg.app-svg");
  if (initialSvg && initialSvg.animate && motionAllowed()) shadeChange(initialSvg, true);
})();
