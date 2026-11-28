// Shared map presentation: navigation fades, geographic/treemap crossfades,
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
  const VIEW_MS = 220;
  const NAVIGATION_MS = 220;
  const HANDOFF_MS = 80;
  const MAX_NAVIGATION_HOLD_MS = 750;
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
      if (navigation.camera) navigation.camera.cancel();
      if (navigation.conceal) navigation.conceal.cancel();
      if (navigation.widgets) navigation.widgets.cancel();
      if (navigation.reveals) navigation.reveals.forEach(animation => animation && animation.cancel());
      navigation.observer.disconnect();
      clearTimeout(navigation.timeout);
      if (navigation.frame != null) cancelAnimationFrame(navigation.frame);
      navigation = null;
    }
  }

  function animate(el, frames, duration, fill = "none") {
    if (!el.animate) return;
    const animation = el.animate(frames, { duration, easing: EASE, fill });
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
        const from = byNode.get(el) || byUnit.get(unitKey(el))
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

  function viewChange(svg) {
    cancelEffects();
    const ticket = sequence;
    ghost = snapshot(svg, ticket);
    if (!ghost) return;
    queueMicrotask(() => {
      if (ticket !== sequence || !ghost) return;
      animate(ghost, [{ opacity: 1, transform: "scale(1)" }, { opacity: 0, transform: "scale(1.012)" }], VIEW_MS);
      animate(svg, [{ transform: "scale(0.988)" }, { transform: "scale(1)" }], VIEW_MS);
      viewTimer = setTimeout(() => {
        if (ticket !== sequence) return;
        ghost.remove();
        ghost = null;
      }, VIEW_MS);
    });
  }

  // A lightweight signature of painted map layers, not helper overlays. This
  // detects a same-layer constituency redraw as well as switching countries.
  // Only inspect visible layers and one path per layer; do not walk hidden maps.
  function paintedLayers() {
    const layers = [];
    for (const layer of zoomLayerEl.children) {
      if (layer.tagName.toLowerCase() !== "g" || layer.style.display === "none") continue;
      const cls = layer.getAttribute("class") || "";
      if (SKIP.test(cls) && !/population-tile/i.test(cls)) continue;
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

  function navigationFocus(svg, args, outward, name) {
    if (outward) return null;
    if (clickedShape && svg.contains(clickedShape)) return clickedShape.getBoundingClientRect();
    const id = name === 'showDistrictCounties' ? args[1]
      : args[0] && typeof args[0] === "object" ? args[0].id : args[0];
    if (id == null) return null;
    for (const el of shapes(svg)) {
      const datum = el.__data__;
      const data = datum && (datum.data || datum);
      const key = data && (data.id ?? (data.properties && (data.properties.fips ?? data.properties.id)));
      if (key != null && String(key) === String(id)) return el.getBoundingClientRect();
    }
    return null;
  }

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
    const bounds = svg.getBoundingClientRect();
    const subdivisionChange = name === 'changeSubdivisions';
    const focus = subdivisionChange ? null : navigationFocus(svg, args, outward, name);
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
      before, state: navigationState(), conceal, widgets, pending: 0, geometryPending: 0, nativeZoom: /^zoomInto/.test(name), target: args[0], entered: false };
    const finish = () => {
      intent.frame = null;
      if (ticket !== sequence || !motionAllowed() || !ghost || intent.ready) return;
      if (!intent.cameraStarted) {
        intent.cameraStarted = true;
        const destination = svg.getBoundingClientRect();
        // A stationary viewport mask contains the moving snapshot. Clipping
        // the moving SVG itself would also scale the clip over the sidebars.
        ghostHost = document.createElement("div");
        ghostHost.className = "map-navigation-mask";
        Object.assign(ghostHost.style, { position: "fixed", left: `${destination.left}px`, top: `${destination.top}px`, width: `${destination.width}px`, height: `${destination.height}px`, overflow: "hidden", pointerEvents: "none", zIndex: "4" });
        document.body.appendChild(ghostHost);
        ghostHost.appendChild(copy);
        Object.assign(copy.style, { position: "absolute", left: `${bounds.left - destination.left}px`, top: `${bounds.top - destination.top}px` });
        let transform = subdivisionChange ? "scale(1)" : outward ? "scale(0.975)" : "scale(1.025)";
        if (focus && focus.width > 0 && focus.height > 0) {
          const scale = Math.max(1, Math.min(6, destination.width * .84 / focus.width, destination.height * .84 / focus.height));
          const x = destination.left - bounds.left + destination.width / 2 - (focus.left - bounds.left + focus.width / 2) * scale;
          const y = destination.top - bounds.top + destination.height / 2 - (focus.top - bounds.top + focus.height / 2) * scale;
          copy.style.transformOrigin = "0 0";
          transform = `translate(${x}px,${y}px) scale(${scale})`;
        }
        intent.camera = animate(copy, [{ transform: "translate(0px,0px) scale(1)" }, { transform }], NAVIGATION_MS, "forwards");
        intent.startedAt = performance.now();
      }
      // A native zoom's delayed enter callback belongs to this same gesture.
      // Its intermediate transform is not a destination ready to reveal.
      if (intent.nativeZoom && !intent.entered) return;
      const after = paintedLayers();
      if (!after.length) return;
      if (intent.geometryPending && !outward) return; // a detail outline is not its subdivisions; an already painted parent needs no refresh wait
      // Fresh geometry is usable while its result/sidebar requests finish.
      // The old SVG must not cover an already drawn destination for seconds.
      if (intent.pending && samePaint(before, after) && !intent.redrawn) return;
      if (samePaint(before, after)) {
        if (!intent.redrawn) return;
        if (!readyOnDraw && intent.state === navigationState()) {
          cancelEffects(); // same view redrawn, not a geometric navigation
          return;
        }
      }
      // Geometry and the renderer's final fit/fade must settle behind the
      // source, rather than briefly exposing an intermediate state polygon.
      if (after.some(({ layer }) => layer.__transition || Number(getComputedStyle(layer).opacity) < .999)) {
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
      Object.assign(ghostHost.style, { left: `${destination.left}px`, top: `${destination.top}px`, width: `${destination.width}px`, height: `${destination.height}px` });
      Object.assign(copy.style, { left: `${bounds.left - destination.left}px`, top: `${bounds.top - destination.top}px` });
      const fit = `${destination.left}:${destination.top}:${destination.width}:${destination.height}:`
        + after.map(({ layer, geometry }) => `${layer.getAttribute("transform")}:${geometry}`).join("|");
      if (intent.fit !== fit || performance.now() - intent.startedAt < NAVIGATION_MS - HANDOFF_MS) {
        intent.fit = fit;
        schedule();
        return;
      }
      intent.ready = true;
      intent.observer.disconnect();
      clearTimeout(intent.timeout);
      // Paint the destination before removing the source. Network latency is
      // not part of a fixed fade timer, and render/data fetching is never delayed.
      // One camera movement, then an overlapping opacity handoff. Never
      // start another scale animation on the already fitted destination.
      intent.reveals = [animate(copy, [{ opacity: 1 }, { opacity: 0 }], HANDOFF_MS, "forwards"),
        animate(svg, [{ opacity: 0 }, { opacity: 1 }], HANDOFF_MS, "forwards")];
      if (widgetLayer) intent.reveals.push(animate(widgetLayer, [{ opacity: 0 }, { opacity: 1 }], HANDOFF_MS, "forwards"));
      viewTimer = setTimeout(() => {
        if (ticket !== sequence) return;
        if (intent.conceal) intent.conceal.cancel();
        if (intent.widgets) intent.widgets.cancel();
        intent.reveals.forEach(animation => animation && animation.cancel());
        if (intent.camera) intent.camera.cancel();
        copy.remove();
        ghost = null;
        if (ghostHost) ghostHost.remove();
        ghostHost = null;
        navigation = null;
        // Geometry can arrive before the selected race's result request.
        // Keep the existing bounded fill interpolation for that later redraw.
        if (motionAllowed()) shadeChange(svg, true);
      }, HANDOFF_MS);
    };
    const schedule = () => {
      if (intent.frame == null && !intent.ready) intent.frame = requestAnimationFrame(finish);
    };
    intent.observer = new MutationObserver(records => {
      if (records.some(record => record.type === "childList" || record.attributeName === "d" || record.attributeName === "fill")) intent.redrawn = true;
      schedule();
    });
    intent.observer.observe(zoomLayerEl, { subtree: true, childList: true, attributes: true, attributeFilter: ["d", "fill", "style", "transform", "width"] });
    intent.timeout = setTimeout(() => {
      if (ticket !== sequence) return;
      if (intent.geometryPending) intent.timeout = setTimeout(() => { if (ticket === sequence) cancelEffects(); }, 8000 - MAX_NAVIGATION_HOLD_MS);
      else cancelEffects();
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
    if ((!/^(?:fetch|load)[A-Z].*(?:Geojson|GeoJSON|Geometry|Boundaries|Districts|Counties|Constituencies|Electorates|Municipalities)$/.test(name) && !detailGeometry) || typeof window[name] !== "function") continue;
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
    const button = event.target.closest && event.target.closest("#color-mode-toggle button, #map-type-toggle button, #subdivision-toggle button");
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
    if (button && button.closest("#map-type-toggle")) viewChange(svg);
    else shadeChange(svg, !button);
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
  window.addEventListener("resize", cancelEffects);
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
