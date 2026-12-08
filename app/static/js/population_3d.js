// "3D Population Map" -- the second Map Type on every election and referendum map. Whatever the flat map is drawing -- states, counties, districts, constituencies,
// regions, municipalities, in any country -- stands up as pillars: each area's own outline, in the colour the flat map gives it, as tall as the number of people in
// it. The view reads the flat map's own drawing, so it needs nothing per country: a new map gets it by being drawn.
//
// Heights: U.S. county maps use the states' registered-voter totals when every county has one, and U.S. town maps the Census population of each town; every other map
// uses estimated residents (GHS-POP 2025, European Commission; app/static/data/population/, built by ingestion/build_map_population.py). One map never mixes them.
// An area without a figure, and an inset showing votes from abroad, stays flat. The hover card of an area also states its figure.
//
// The flat map stays underneath, hidden. Hovering or clicking a pillar is passed to the flat map's own shape, so cards, selection and drill-down behave as they do
// there; when the flat map then draws something else, the pillars follow.
//
// Broadcast: the controller describes its view in two attributes of one element inside #map (data-scene: which shapes, their colour and height; data-camera) and
// marks each shape it uses with data-p3d. A display receives both through the ordinary page mirroring and draws the same shapes with its own canvas (the canvas is
// never mirrored). three.js is self-hosted and only downloaded when the view is first opened.
(function () {
  "use strict";

  const PLANE = 1000;                                // the framed map's longer side, in model units
  const FULL_HEIGHT = 380;                           // the most populous area in view; every other pillar is in true proportion to it
  const FLAT_HEIGHT = 3;                             // the thickness every area has, with or without a figure
  const FOV = 32;
  const HOME = { azimuth: 0, polar: 0.76, zoom: 1, x: 0, z: 40 };      // looking from the south, aimed a little low so the whole map sits in view
  const CELL = 10;                                   // degrees: the population figures come in one file per cell
  const THREE_URL = "/static/vendor/three/three.module.min.js";
  const CONTROLS_URL = "/static/vendor/three/OrbitControls.js";
  const NOT_AREAS = /(^|\s)(world-layer|world-lakes-layer|world-borders-layer|cities-layer|timezone-boundary-layer)(\s|$)/;
  const ABROAD = "path.baked-overseas-path";         // a world map inside an inset, standing for votes cast abroad: no population of its own

  let libraries = null;
  let view = null;                                   // the one renderer, moved between host elements when the mirror replaces them
  let localHost = null;                              // the element this browser created itself (a controller or an ordinary visitor)
  let chosen = false;                                // the visitor's choice; kept while moving between maps, dropped on the world map
  let areas = new Map();                             // id -> the area as the flat map draws it (this browser's own page)
  let current = null;                                // the last reading of the flat map
  const camera = { ...HOME };

  const layout = () => document.querySelector(".app-layout");
  const mapElement = () => document.getElementById("map");
  const currentHost = () => document.getElementById("population3d");
  const zoomRoot = () => document.querySelector("#map svg.app-svg > g.zoom-layer");
  const onWorld = () => { try { return Boolean(showingWorld); } catch (_) { return true; } };

  // ---------- reading the flat map ----------

  function geometryOf(datum) {
    if (!datum || typeof datum !== "object") return null;
    const geometry = datum.geometry || datum.feature?.geometry || (datum.coordinates ? datum : datum.data?.geometry);
    return geometry && (geometry.type === "Polygon" || geometry.type === "MultiPolygon") && geometry.coordinates ? geometry : null;
  }

  const boxCache = new WeakMap();
  // The key of the population files: the shape's own longitude/latitude box, to three decimals.
  function boxKey(geometry) {
    let key = boxCache.get(geometry);
    if (key) return key;
    let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
    const walk = (x) => { if (typeof x[0] === "number") { if (x[0] < a) a = x[0]; if (x[0] > c) c = x[0]; if (x[1] < b) b = x[1]; if (x[1] > d) d = x[1]; } else x.forEach(walk); };
    walk(geometry.coordinates);
    const rounded = [a, b, c, d].map((n) => n.toFixed(3));
    const [west, south, east, north] = rounded.map(Number);      // the file is chosen from the rounded figures, as the builder files them
    key = { text: rounded.join(","), cell: `${Math.floor((west + east) / 2 / CELL)}_${Math.floor((south + north) / 2 / CELL)}` };
    boxCache.set(geometry, key);
    return key;
  }

  const tables = new Map();                          // cell -> {key: residents} once fetched, or null where the site holds none
  const tableRequests = new Map();
  function loadTable(cell) {
    if (tables.has(cell)) return Promise.resolve();
    if (!tableRequests.has(cell)) {
      const request = fetch(`/static/data/population/pop_${cell}.json`).then((r) => {
        if (r.status === 404) return null;
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      }).then((table) => { tables.set(cell, table); });
      request.finally(() => tableRequests.delete(cell)).catch(() => {});
      tableRequests.set(cell, request);
    }
    return tableRequests.get(cell);
  }

  // The rings of a drawn path, in the zoom layer's own coordinates. d3 writes only "M x,y L x,y ... Z" for areas.
  const ringCache = new WeakMap();
  function ringsOfPath(path, root, rootInverse) {
    const d = path.getAttribute("d") || "";
    let matrix = null;
    if (path.ownerSVGElement === root.ownerSVGElement) {
      const own = path.getCTM();
      if (own) matrix = rootInverse.multiply(own);
    } else {                                          // an inset drawn in its own small SVG riding on the map
      const own = path.getScreenCTM(), base = root.getScreenCTM();
      if (own && base) matrix = base.inverse().multiply(own);
    }
    if (!matrix) return null;
    const m = [matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f].map((n) => Math.round(n * 1000) / 1000);
    const stamp = `${m.join(",")}|${d.length}|${d.slice(0, 48)}|${d.slice(-48)}`;
    const held = ringCache.get(path);
    if (held?.stamp === stamp) return held;
    const rings = [];
    let ring = null, minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    const command = /([MLZ])\s*([^MLZ]*)/g;
    let match;
    while ((match = command.exec(d))) {
      if (match[1] === "Z") continue;
      const numbers = match[2].split(/[\s,]+/).filter(Boolean).map(Number);
      if (match[1] === "M") { ring = []; rings.push(ring); }
      if (!ring) continue;
      for (let i = 0; i + 1 < numbers.length; i += 2) {
        const x = m[0] * numbers[i] + m[2] * numbers[i + 1] + m[4], y = m[1] * numbers[i] + m[3] * numbers[i + 1] + m[5];
        const last = ring[ring.length - 1];
        if (last && Math.abs(last[0] - x) < 0.02 && Math.abs(last[1] - y) < 0.02) continue;
        ring.push([x, y]);
        if (x < minX) minX = x; if (x > maxX) maxX = x; if (y < minY) minY = y; if (y > maxY) maxY = y;
      }
    }
    const usable = rings.filter((r) => r.length >= 3);
    const out = { stamp, polygons: nest(usable), box: [minX, minY, maxX, maxY], hash: hashText(stamp) };
    ringCache.set(path, out);
    return out;
  }

  const hashText = (text) => { let h = 2166136261; for (let i = 0; i < text.length; i += 1) h = Math.imul(h ^ text.charCodeAt(i), 16777619); return h >>> 0; };
  const signedArea = (ring) => { let sum = 0; for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) sum += (ring[j][0] - ring[i][0]) * (ring[j][1] + ring[i][1]); return sum / 2; };

  // Outer rings with their holes: holes run the opposite way round to the largest ring.
  function nest(rings) {
    if (rings.length < 2) return rings.map((ring) => [ring]);
    const sized = rings.map((ring) => ({ ring, area: signedArea(ring) })).sort((a, b) => Math.abs(b.area) - Math.abs(a.area));
    const way = Math.sign(sized[0].area) || 1;
    const polygons = [];
    for (const { ring, area } of sized) {
      if (Math.sign(area) === way || !area) { polygons.push([ring]); continue; }
      const home = polygons.find(([outer]) => d3.polygonContains(outer, ring[0]));
      if (home) home.push(ring); else polygons.push([ring]);
    }
    return polygons;
  }

  const inside = (polygons, point) => polygons.some(([outer, ...holes]) => d3.polygonContains(outer, point) && !holes.some((hole) => d3.polygonContains(hole, point)));

  function samplePoints(area) {
    const outer = area.polygons[0]?.[0];
    if (!outer) return [];
    const middle = [outer.reduce((s, p) => s + p[0], 0) / outer.length, outer.reduce((s, p) => s + p[1], 0) / outer.length];
    const points = [middle];
    for (let i = 0; i < 8; i += 1) {
      const p = outer[Math.floor((i * outer.length) / 8)];
      points.push([(p[0] * 2 + middle[0]) / 3, (p[1] * 2 + middle[1]) / 3], [(p[0] + middle[0] * 2) / 3, (p[1] + middle[1] * 2) / 3]);
    }
    return points.filter((point) => inside(area.polygons, point));
  }

  // Where one layer's areas lie over another's (a regional map drawn over the national one), only the ones painted on top stand up.
  function topmost(list) {
    if (new Set(list.map((a) => a.layer)).size < 2) return list;
    const kept = [];
    for (let i = list.length - 1; i >= 0; i -= 1) {
      const area = list[i];
      const over = kept.filter((k) => k.layer !== area.layer && k.box[0] < area.box[2] && k.box[2] > area.box[0] && k.box[1] < area.box[3] && k.box[3] > area.box[1]);
      if (over.length) {
        const points = samplePoints(area);
        if (points.length && points.filter((p) => over.some((k) => inside(k.polygons, p))).length * 2 > points.length) continue;
      }
      kept.push(area);
    }
    return kept.reverse();
  }

  const BACKDROP = [238, 241, 245];
  function colorOf(style, path) {
    let fill = style.fill;
    const pattern = /url\(["']?#([^"')]+)/.exec(fill);
    if (pattern) {
      const inner = document.getElementById(pattern[1])?.querySelector("[fill]:not([fill='none'])");
      fill = inner?.getAttribute("fill") || "#bdbdbd";
    }
    const parsed = d3.color(fill);
    if (!parsed) return "#d9d9d9";
    const { r, g, b, opacity } = parsed.rgb();
    let see = opacity * Number(style.fillOpacity || 1);
    for (let element = path; element && element.localName !== "svg"; element = element.parentElement) see *= Number(getComputedStyle(element).opacity || 1);
    const mix = (v, back) => Math.round(v * see + back * (1 - see));
    return see < 0.04 ? null : `#${[mix(r, BACKDROP[0]), mix(g, BACKDROP[1]), mix(b, BACKDROP[2])].map((v) => Math.max(0, Math.min(255, v)).toString(16).padStart(2, "0")).join("")}`;
  }

  function isSelected(path, datum) {
    if ([...path.classList].some((c) => /(^|-)selected$/.test(c))) return true;
    try {
      const fips = datum?.properties?.fips;
      return fips != null && selectedCountyFips.has(String(fips));
    } catch (_) {
      return false;
    }
  }

  const ids = new WeakMap();
  let nextId = 1;
  function idOf(path) {
    let id = ids.get(path);
    if (!id) { id = String(nextId++); ids.set(path, id); }
    return id;
  }

  const countyView = () => { try { return mode === "state" && Boolean(currentStateFips); } catch (_) { return false; } };

  // Whether a layer of the map belongs to the view on screen. Another map's layer can still be drawn for a moment (or be left behind) while the visitor moves between
  // countries; its areas must never stand up with these ones. A state view's areas are in the county layer (the Swing Map has its own); a country's layers carry its name.
  function ownLayer(layer) {
    const classes = layout()?.classList;
    if (!classes) return false;
    if (classes.contains("swing-map-mode")) return layer.classList.contains("swing-map-layer");
    if (classes.contains("state-mode")) return layer.classList.contains("county-layer");
    let country = null;
    try { country = activeCountryMap; } catch (_) { /* no country maps on this page */ }
    return Boolean(country) && [...layer.classList].some((name) => name.startsWith(`${country}-`));
  }

  // Everything the flat map is showing that has an outline and a place on the earth.
  function readAreas() {
    const root = zoomRoot();
    if (!root || onWorld()) return [];
    const rootMatrix = root.getCTM();
    if (!rootMatrix) return [];
    const rootInverse = rootMatrix.inverse();
    const paths = [...root.querySelectorAll("path"), ...document.querySelectorAll("#map-widget-layer svg path")];
    const list = [];
    for (const path of paths) {
      const datum = path.__data__;
      const geometry = geometryOf(datum);
      if (!geometry) continue;
      let layer = path;
      while (layer.parentElement && layer.parentElement !== root && layer.parentElement.id !== "map-widget-layer") layer = layer.parentElement;
      const layerName = layer.getAttribute("class") || layer.id || "";
      if (NOT_AREAS.test(layerName) || path.closest("defs, clipPath, mask, pattern")) continue;
      if (layer.parentElement === root && !ownLayer(layer)) continue;
      if (!path.checkVisibility()) continue;
      const style = getComputedStyle(path);
      if (style.fill === "none") continue;
      const color = colorOf(style, path);
      if (!color) continue;
      const rings = ringsOfPath(path, root, rootInverse);
      if (!rings?.polygons.length) continue;
      list.push({ id: idOf(path), element: path, datum, geometry, layer, color, selected: isSelected(path, datum) ? 1 : 0, abroad: path.matches(ABROAD),
        polygons: rings.polygons, box: rings.box, hash: rings.hash });
    }
    return topmost(list);
  }

  // The part of the map the flat view is showing: the pillars are framed as it is, so a map zoomed into one region stays zoomed into it.
  function frameOf(list) {
    const root = zoomRoot(), svg = root.ownerSVGElement;
    const inverse = root.getCTM().inverse();
    const corner = (x, y) => new DOMPoint(x, y).matrixTransform(inverse);
    const from = corner(0, 0), to = corner(svg.clientWidth || svg.width.baseVal.value, svg.clientHeight || svg.height.baseVal.value);
    const seen = list.filter((a) => !a.abroad && a.box[2] > from.x && a.box[0] < to.x && a.box[3] > from.y && a.box[1] < to.y);
    const use = seen.length ? seen : list;
    let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
    for (const area of list) {
      if (!use.includes(area) && !(area.abroad && area.box[2] > from.x && area.box[0] < to.x)) continue;
      a = Math.min(a, area.box[0]); b = Math.min(b, area.box[1]); c = Math.max(c, area.box[2]); d = Math.max(d, area.box[3]);
    }
    if (seen.length) { a = Math.max(a, from.x); b = Math.max(b, from.y); c = Math.min(c, to.x); d = Math.min(d, to.y); }
    const shown = list.filter((area) => area.box[2] > a && area.box[0] < c && area.box[3] > b && area.box[1] < d);
    return { box: [a, b, c, d], areas: shown };
  }

  // ---------- the figures ----------

  function votersOf(list) {
    if (!countyView() || !list.every((a) => a.layer.classList.contains("county-layer"))) return null;
    try {
      if (houseView === "district-counties") return null;      // a district's slice of a county does not hold the county's voters
      const features = list.map((a) => a.datum);
      mergeVoterRegIntoFeatures(features);
      if (!features.every((f) => Number.isFinite(f.properties?.registered_voters) && f.properties.registered_voters > 0)) return null;
      return list.map((a) => a.datum.properties.registered_voters);
    } catch (_) {
      return null;
    }
  }

  // Whole towns carry their own Census population; clipped portions of towns do not.
  function townsOf(list) {
    const towns = list.map((a) => a.datum.properties || {});
    if (!towns.every((p) => p.unit_type === "municipality" && p.population_describes_shape && Number.isFinite(p.population_estimate) && p.population_estimate >= 0)) return null;
    const years = [...new Set(towns.map((p) => p.population_year).filter(Boolean))].sort();
    return { values: towns.map((p) => p.population_estimate), kind: "towns", years: years.length ? (years.length > 1 ? `${years[0]}–${years[years.length - 1]}` : String(years[0])) : "" };
  }

  // {values, kind} -- or null while a file is still on its way.
  function figures(list) {
    if (countyView()) {
      try {
        if (!voterRegFetchedForState.has(currentStateFips) && !voterAsked.has(currentStateFips)) {
          const state = currentStateFips;
          voterAsked.add(state);
          ensureVoterRegistration(state).finally(() => { voterPending.delete(state); markDirty(); });
          voterPending.add(state);
        }
        if (voterPending.has(currentStateFips)) return null;
      } catch (_) { /* no registration figures on this page */ }
      const voters = votersOf(list);
      if (voters) return { values: voters, kind: "voters" };
      const towns = townsOf(list);
      if (towns) return towns;
    }
    const wanted = new Set(list.filter((a) => !a.abroad).map((a) => boxKey(a.geometry).cell));
    const missing = [...wanted].filter((cell) => !tables.has(cell));
    if (missing.length) {
      Promise.all(missing.map(loadTable)).then(markDirty, () => { failedAt = Date.now(); markDirty(); });
      if (!failedAt) return null;
    }
    const values = list.map((a) => {
      if (a.abroad) return null;
      const key = boxKey(a.geometry);
      const value = tables.get(key.cell)?.[key.text];
      return Number.isFinite(value) ? value : null;
    });
    return { values, kind: "residents", unavailable: missing.length > 0 };
  }
  const voterAsked = new Set(), voterPending = new Set();
  let failedAt = 0;

  function noteText(reading) {
    const { kind, values, areas: list, unavailable } = reading;
    const help = "Drag to turn and tilt, scroll or pinch to zoom, right-drag or two fingers to move.";
    if (unavailable && !values.some(Number.isFinite)) return `Population figures are unavailable right now, so the map is flat. ${help}`;
    let source;
    if (kind === "voters") {
      let when = "";
      try { const asOf = voterRegAsOf[currentStateFips]; if (asOf) when = ` (${new Date(`${asOf}T12:00:00`).toLocaleDateString("en-US", { month: "long", year: "numeric" })})`; } catch (_) { /* undated */ }
      source = `registered voters${when}`;
    } else if (kind === "towns") {
      source = `population, U.S. Census Bureau${reading.years ? ` (${reading.years})` : ""}`;
    } else {
      source = "estimated residents, 2025 (European Commission GHSL)";
    }
    const without = values.filter((v, i) => v == null && !list[i].abroad).length;
    const flat = without ? ` ${without} ${without === 1 ? "area has" : "areas have"} no figure and ${without === 1 ? "is" : "are"} flat.` : "";
    const abroad = list.some((a) => a.abroad) ? " Votes from abroad stay flat." : "";
    return `Pillar height: ${source}.${flat}${abroad} ${help}`;
  }

  // The flat map's city markers, in the same coordinates as its shapes.
  function readCities() {
    const layer = document.querySelector("#map svg.app-svg g.cities-layer");
    if (!layer || !layer.checkVisibility()) return [];
    return [...layer.querySelectorAll("g.city-marker")].map((marker) => {
      const at = /translate\(\s*([-\d.eE+]+)[ ,]+([-\d.eE+]+)/.exec(marker.getAttribute("transform") || "");
      const d = marker.__data__ || {};
      const name = marker.querySelector("text")?.textContent || d.name;
      return at && name ? [Math.round(at[1] * 100) / 100, Math.round(at[2] * 100) / 100, String(name), marker.classList.contains("city-marker-capital") ? 1 : 0,
        Number(d.population) || 0, d.cluster_key && !d.cluster_rep ? 0 : 1] : null;
    }).filter(Boolean);
  }

  // One reading of the flat map: what to draw, how tall, and the words that go with it. null: nothing to draw yet.
  function read() {
    const list = readAreas();
    if (list.filter((a) => !a.abroad).length < 2) return null;
    const framed = frameOf(list);
    const found = figures(framed.areas);
    if (!found) return { waiting: true };
    return { ...found, areas: framed.areas, frame: framed.box };
  }

  function describe(reading) {
    const { values, areas: list, frame } = reading;
    const most = Math.max(1, ...values.map((v) => v || 0));
    const units = {};
    let shapes = 0;
    list.forEach((area, i) => {
      const height = values[i] == null ? FLAT_HEIGHT : FLAT_HEIGHT + (values[i] / most) * FULL_HEIGHT;
      units[area.id] = [area.color, Math.round(height * 10) / 10, area.selected];
      shapes = (shapes + Math.imul(area.hash, Number(area.id) * 2 + 1)) >>> 0;
    });
    return JSON.stringify({ shapes: `${list.length}:${shapes}`, frame: frame.map((n) => Math.round(n * 10) / 10), flat: flatPlace(frame), units, cities: readCities() });
  }

  // Where the flat map has that frame on screen, as shares of #map's width and height: the 3D map opens in the same place.
  function flatPlace([a, b, c, d]) {
    const matrix = zoomRoot()?.getScreenCTM(), box = mapElement()?.getBoundingClientRect();
    if (!matrix || !box?.width || !box.height) return null;
    return [(matrix.a * a + matrix.e - box.left) / box.width, (matrix.d * b + matrix.f - box.top) / box.height,
      (matrix.a * c + matrix.e - box.left) / box.width, (matrix.d * d + matrix.f - box.top) / box.height].map((n) => Math.round(n * 1000) / 1000);
  }

  // ---------- the two attributes, and keeping them true ----------

  let dirty = true;
  let dirtySince = 0, dirtyAt = 0;
  function markDirty() {
    const now = performance.now();
    if (!dirty) dirtySince = now;
    dirty = true;
    dirtyAt = now;
  }

  function ensureHost() {
    const map = mapElement();
    if (localHost?.isConnected) return localHost;
    currentHost()?.remove();
    localHost = document.createElement("div");
    localHost.id = "population3d";
    localHost.className = "population3d-host";
    localHost.setAttribute("data-camera", cameraText());
    localHost.addEventListener("wheel", wheelZoom, { capture: true, passive: false });      // ahead of the controls' own, stepwise zoom
    const note = document.createElement("div");
    note.className = "population3d-note";
    localHost.appendChild(note);
    const svgElement = map.querySelector("svg.app-svg");
    if (svgElement) svgElement.after(localHost);
    else map.prepend(localHost);
    atHome = true;
    return localHost;
  }

  const say = (text) => { const note = localHost?.querySelector(".population3d-note"); if (note && note.textContent !== text) note.textContent = text; };

  function refresh() {
    dirty = false;
    if (!chosen) return;
    const reading = hadTreeMap() ? read() : null;
    if (!reading) {                                    // between two maps, or a view without areas: the flat map shows until there is something to stand up
      if (localHost) hide();
      return;
    }
    ensureHost();
    // Only when absent: adding a class that is already there still counts as a change to the observer below, which would read the whole map again, for ever.
    if (layout() && !layout().classList.contains("population3d-on")) layout().classList.add("population3d-on");
    if (reading.waiting) { say("Loading population figures…"); return; }
    current = reading;
    areas = new Map(reading.areas.map((a) => [a.id, a]));
    for (const area of reading.areas) if (area.element.getAttribute("data-p3d") !== area.id) area.element.setAttribute("data-p3d", area.id);
    say(noteText(reading));
    const scene = describe(reading);
    if (localHost.getAttribute("data-scene") !== scene) { localHost.setAttribute("data-scene", scene); cardHidden(); }
    draw();
  }

  function hide() {
    layout()?.classList.remove("population3d-on");
    localHost?.remove();
    localHost = null;
    current = null;
    leave();
  }

  function choose(on) {
    chosen = on;
    syncButtons();
    if (on) { atHome = true; markDirty(); refresh(); }
    else if (localHost) hide();
  }

  // ---------- the Map Type buttons ----------

  // Written only when this page's own answer changes: a broadcast display, whose own page is elsewhere, keeps what it mirrors from its controller.
  let offered = false;
  function offer(now) {
    if (now === offered || !layout()) return;
    offered = now;
    layout().classList.toggle("has-population3d", now);
  }
  function syncButtons() {
    const wanted = chosen ? "POPULATION3D" : "GEOGRAPHIC";
    document.querySelectorAll("#map-type-toggle button").forEach((b) => { const on = b.dataset.mapType === wanted; if (b.classList.contains("active") !== on) b.classList.toggle("active", on); });
    document.querySelectorAll("[data-swing-view]").forEach((b) => { const on = b.dataset.swingView === wanted; if (b.classList.contains("active") !== on) b.classList.toggle("active", on); });
  }
  // The 3D Population Map stands where the Tree Map stood, and nowhere else: a U.S. state's own county, town, precinct and early-vote views (their renderers mark the areas
  // data-population-view), the Swing Maps, and the country views whose Map Type switch style.css shows.
  function hadTreeMap() {
    const classes = layout()?.classList;
    if (!classes) return false;
    if (classes.contains("swing-map-mode")) return true;
    if (classes.contains("state-mode")) return [...document.querySelectorAll("#map path[data-population-view]")].some((path) => path.checkVisibility());
    const toggle = document.getElementById("map-type-toggle");
    return classes.contains("country-mode") && Boolean(toggle) && getComputedStyle(toggle).display !== "none";
  }
  function canOffer() {
    const root = zoomRoot();
    if (!root || onWorld() || !hadTreeMap()) return false;
    let found = 0;
    for (const path of root.querySelectorAll("path")) {
      if (!geometryOf(path.__data__) || path.matches(ABROAD) || path.closest(".world-layer, .world-lakes-layer, .world-borders-layer, .timezone-boundary-layer") || !path.checkVisibility()) continue;
      if (getComputedStyle(path).fill === "none") continue;
      found += 1;
      if (found > 1) return true;
    }
    return false;
  }

  // ---------- drawing ----------

  async function loadLibraries() {
    if (!libraries) {
      libraries = Promise.all([import(THREE_URL), import(CONTROLS_URL)]).then(([three, controls]) => ({ THREE: three, OrbitControls: controls.OrbitControls }));
      libraries.catch(() => { libraries = null; });
    }
    return libraries;
  }

  function createView(THREE, OrbitControls) {
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "high-performance" });
    renderer.domElement.className = "population3d-canvas";
    const scene = new THREE.Scene();
    scene.add(new THREE.AmbientLight(0xffffff, 1.15));
    const sun = new THREE.DirectionalLight(0xffffff, 1.55);
    sun.position.set(-0.7, 1, 0.55);
    scene.add(sun);
    const eye = new THREE.PerspectiveCamera(FOV, 1, 5, 30000);
    const controls = new OrbitControls(eye, renderer.domElement);
    controls.enableDamping = true;                    // the model glides to a stop instead of halting with the pointer
    controls.dampingFactor = 0.2;
    controls.screenSpacePanning = false;
    controls.maxPolarAngle = 1.42;                    // never under the map
    controls.zoomToCursor = true;
    const made = { THREE, renderer, scene, eye, controls, shapes: null, model: null, pillars: new Map(), sceneText: null, extent: { halfX: PLANE / 2, halfZ: PLANE / 2 }, host: null,
      applying: false, hovered: null, held: false, settling: false, goal: null, goalTime: 70, moved: false, redraw: false, lastFrame: 0 };

    controls.addEventListener("start", () => { made.goal = null; made.held = true; made.settling = true; wake(); });
    controls.addEventListener("end", () => { made.held = false; });
    controls.addEventListener("change", () => {
      if (made.applying || made.host !== localHost || !localHost) return;
      atHome = false;
      made.moved = true;
      wake();
    });
    wirePointer(made);
    new ResizeObserver(() => { if (made.host) { resize(); standAtHome(); place(); paintNow(); } }).observe(renderer.domElement);      // resizing empties the canvas: fill it before it is shown
    return made;
  }

  // The distance at which the whole map fits the canvas, whatever its shape.
  function fitDistance() {
    const half = Math.tan((FOV * Math.PI) / 360);
    const { halfX, halfZ } = view.extent;
    const aspect = view.eye.aspect || 1;
    return Math.max((halfZ * 1.2) / half, (halfX * 1.2) / (half * aspect));
  }

  function resize() {
    const box = view.host.getBoundingClientRect();
    const width = Math.max(1, view.host.clientWidth || box.width);
    const height = Math.max(1, view.host.clientHeight || box.height);
    // Sharp on the glass, never more: a tablet shrinks the page, and beyond about four million pixels each frame starts to lag.
    const sharp = (window.devicePixelRatio || 1) * Math.min(window.visualViewport?.scale || 1, 1);
    view.renderer.setPixelRatio(Math.max(1, Math.min(sharp, 2, Math.sqrt(4e6 / (width * height)))));
    view.renderer.setSize(width, height, false);
    view.eye.aspect = width / height;
    view.eye.updateProjectionMatrix();
  }

  const cameraText = () => [camera.azimuth, camera.polar, camera.zoom, camera.x, camera.z].map((n) => Number(n.toFixed(4))).join(",");

  function parseCamera(text) {
    const parts = String(text || "").split(",").map(Number);
    if (parts.length !== 5 || !parts.every(Number.isFinite)) return null;
    const [azimuth, polar, zoom, x, z] = parts;
    return { azimuth, polar, zoom, x, z };
  }

  const clampZoom = (zoom) => Math.max(0.06, Math.min(6, zoom));      // a flat map that fills little of its box stands far off
  const clampTo = (value, half) => Math.max(-half, Math.min(half, value));

  function place() {
    const { eye, controls } = view;
    view.applying = true;
    controls.enableDamping = false;
    controls.update();                                // spends any glide left over, so that it cannot nudge the new viewpoint
    const distance = fitDistance() * camera.zoom;
    controls.minDistance = fitDistance() * 0.06;
    controls.maxDistance = fitDistance() * 6;
    controls.target.set(camera.x, 20, camera.z);
    eye.position.set(
      camera.x + distance * Math.sin(camera.polar) * Math.sin(camera.azimuth),
      20 + distance * Math.cos(camera.polar),
      camera.z + distance * Math.sin(camera.polar) * Math.cos(camera.azimuth),
    );
    controls.update();
    controls.enableDamping = true;
    eye.updateMatrixWorld();
    view.applying = false;
  }

  // ---------- the home viewpoint ----------
  // Where the flat map stands: the ground under the pillars gets the same centre and width on screen as the flat map's shapes, so that switching between the two moves
  // nothing. Only where a tall pillar or a city pin would leave the top of the map is the model drawn a little smaller, about that same centre. It holds until the
  // visitor moves the map.
  let atHome = true;
  const SMALLEST = 0.7;                              // of the flat map's size

  // The corners of the ground the model covers: whatever the viewpoint, no other point reaches further on screen.
  function groundHull() {
    if (view.hull?.of === view.model) return view.hull.points;
    const ground = [];
    for (const unit of view.pillars.values()) {
      for (const [outline] of unit.polygons) for (const [x, z] of outline) ground.push([clampTo(x, view.extent.halfX), clampTo(z, view.extent.halfZ)]);
    }
    view.hull = { of: view.model, points: d3.polygonHull(ground) || ground };
    return view.hull.points;
  }

  function homeView() {
    if (!view?.model || !view.host) return { ...HOME };
    let flat = null;
    try { flat = JSON.parse(view.sceneText || "{}").flat; } catch (_) { /* no description yet */ }
    if (!flat) return { ...HOME };
    const width = view.host.clientWidth || 1, height = view.host.clientHeight || 1;
    const [left, top, right, bottom] = [flat[0] * width, flat[1] * height, flat[2] * width, flat[3] * height];
    if (!(right - left > 1 && bottom - top > 1)) return { ...HOME };
    const ground = groundHull();
    // what stands up from the ground: [x, y, z, pixels needed above it]
    const standing = [];
    for (const unit of view.pillars.values()) {
      if (unit.height < FULL_HEIGHT / 10) continue;
      for (const [outline] of unit.polygons) for (let i = 0, step = Math.max(1, Math.floor(outline.length / 12)); i < outline.length; i += step) standing.push([outline[i][0], unit.height, outline[i][1], 0]);
    }
    for (const pin of view.pins?.list || []) if (pin.always) standing.push([pin.x, pin.unit ? pin.unit.height : FLAT_HEIGHT, pin.z, PIN.stem + 9]);
    const frame = view.host.getBoundingClientRect(), note = view.host.querySelector(".population3d-note")?.getBoundingClientRect();
    // in sight: below the top of the map, inside its sides (as far as the flat map itself is), and not behind the note that lies along the top
    const clear = ([sx, sy]) => sy >= 2 && sx >= Math.min(2, left) && sx <= Math.max(width - 2, right) && !(note?.height && sx > note.left - frame.left && sx < note.right - frame.left && sy < note.bottom - frame.top && note.top - frame.top < height / 2);
    const point = new view.THREE.Vector3();
    const onScreen = (x, y, z) => { point.set(x, y, z).project(view.eye); return [((point.x + 1) / 2) * width, ((1 - point.y) / 2) * height]; };
    const before = { ...camera };
    Object.assign(camera, HOME);
    // moves and sizes the viewpoint until the ground has the flat map's centre on screen, at this share of its size
    const fit = (share) => {
      for (let round = 0; round < 8; round += 1) {
        place();
        let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
        for (const [x, z] of ground) {
          const [sx, sy] = onScreen(x, FLAT_HEIGHT, z);
          a = Math.min(a, sx); b = Math.min(b, sy); c = Math.max(c, sx); d = Math.max(d, sy);
        }
        const perPixel = (2 * Math.tan((FOV * Math.PI) / 360) * fitDistance() * camera.zoom) / height;
        camera.x += ((a + c - left - right) / 2) * perPixel;
        camera.z += (((b + d - top - bottom) / 2) * perPixel) / Math.cos(camera.polar);
        camera.zoom = clampZoom(camera.zoom * (Math.max((c - a) / (right - left), (d - b) / (bottom - top)) / share));
      }
      place();
    };
    for (let share = 1; share >= SMALLEST; share -= 0.03) {
      fit(share);
      if (standing.every(([x, y, z, above]) => { const [sx, sy] = onScreen(x, y, z); return clear([sx, sy - above]); })) break;
    }
    const found = { ...camera };
    Object.assign(camera, before);
    place();
    return found;
  }

  function standAtHome() {
    if (!atHome || !view?.model || view.host !== localHost || !localHost) return;
    Object.assign(camera, homeView());
    view.goal = null;
    if (localHost.getAttribute("data-camera") !== cameraText()) localHost.setAttribute("data-camera", cameraText());
  }

  // ---------- motion: everything that moves or redraws goes through one animation frame ----------

  let looping = false;
  function wake() {
    if (looping) return;
    looping = true;
    requestAnimationFrame(frame);
  }

  function paint() {
    if (!view) return;
    view.redraw = true;
    wake();
  }

  // Draws at once, for a change that must be on screen in the very frame that is being put together.
  function paintNow() {
    if (!view?.host?.isConnected) return;
    view.redraw = false;
    layoutPins();
    view.renderer.render(view.scene, view.eye);
  }

  function glideTo(goal, time) {
    view.goal = goal;
    view.goalTime = time;
    view.settling = false;
    wake();
  }

  // One step of the way to view.goal, turning the short way round.
  function glide(elapsed) {
    const goal = view.goal;
    const share = 1 - Math.exp(-elapsed / view.goalTime);
    const turn = Math.atan2(Math.sin(goal.azimuth - camera.azimuth), Math.cos(goal.azimuth - camera.azimuth));
    const left = Math.max(Math.abs(turn), Math.abs(goal.polar - camera.polar), Math.abs(goal.zoom - camera.zoom), Math.abs(goal.x - camera.x) / 500, Math.abs(goal.z - camera.z) / 500);
    if (left < 0.002) {
      Object.assign(camera, goal);
      view.goal = null;
    } else {
      camera.azimuth += turn * share;
      for (const key of ["polar", "zoom", "x", "z"]) camera[key] += (goal[key] - camera[key]) * share;
    }
    place();
    if (view.host === localHost) localHost.setAttribute("data-camera", cameraText());
    view.redraw = true;
  }

  function frame(now) {
    if (!view?.host?.isConnected) { looping = false; return; }
    const elapsed = view.lastFrame ? Math.min(64, Math.max(1, now - view.lastFrame)) : 16;
    view.lastFrame = now;
    if (view.goal) glide(elapsed);
    else if (view.settling && view.host === localHost) {
      const stillMoving = view.controls.update();
      if (!stillMoving && !view.held) view.settling = false;
    }
    if (view.moved && view.host === localHost) {        // the pointer or the glide moved the camera: record where it is now
      camera.azimuth = view.controls.getAzimuthalAngle();
      camera.polar = view.controls.getPolarAngle();
      camera.zoom = view.eye.position.distanceTo(view.controls.target) / fitDistance();
      camera.x = clampTo(view.controls.target.x, view.extent.halfX + PLANE);
      camera.z = clampTo(view.controls.target.z, view.extent.halfZ + PLANE);
      localHost.setAttribute("data-camera", cameraText());
      view.redraw = true;
    }
    view.moved = false;
    if (view.redraw) {
      view.redraw = false;
      layoutPins();
      view.renderer.render(view.scene, view.eye);
    }
    if (view.goal || view.settling) requestAnimationFrame(frame);
    else { looping = false; view.lastFrame = 0; }
  }

  // The whole map is three shared buffers (tops, walls, outlines), so a frame is three draw calls however many areas there are; each area knows its stretch of each.
  function build(description, sources) {
    const { THREE, scene, pillars } = view;
    for (const object of view.model ? [view.model.top, view.model.side, view.model.line] : []) {
      scene.remove(object);
      object.geometry.dispose();
      object.material.dispose();
    }
    view.model = null;
    view.hovered = null;
    clearPins();
    pillars.clear();
    const [a, b, c, d] = description.frame;
    const scale = PLANE / Math.max(1e-6, c - a, d - b);
    const cx = (a + c) / 2, cy = (b + d) / 2;
    view.toModel = (x, y) => [(x - cx) * scale, (y - cy) * scale];
    view.extent = { halfX: ((c - a) * scale) / 2, halfZ: ((d - b) * scale) / 2 };
    const tops = [], walls = [], normals = [], lines = [];                // flat x, y, z lists, one unit high
    const made = [];
    for (const [id, polygons] of sources) {
      const unit = { color: "#d9d9d9", selected: 0, height: FLAT_HEIGHT, minX: Infinity, minZ: Infinity, maxX: -Infinity, maxZ: -Infinity,
        top: [tops.length / 3, 0], wall: [walls.length / 3, 0], line: [lines.length / 3, 0], polygons: [] };
      for (const polygon of polygons) {
        const rings = polygon.map((ring) => ring.map(([x, y]) => new THREE.Vector2((x - cx) * scale, (y - cy) * scale)));
        for (const ring of rings) if (ring.length > 3 && ring[0].distanceToSquared(ring[ring.length - 1]) < 1e-6) ring.pop();
        const [outer, ...holes] = rings;
        if (outer.length < 3) continue;
        if (THREE.ShapeUtils.area(outer) < 0) outer.reverse();            // outer rings one way, holes the other: the walls face outward
        for (const hole of holes) if (THREE.ShapeUtils.area(hole) > 0) hole.reverse();
        const faces = THREE.ShapeUtils.triangulateShape(outer, holes);
        const corners = [outer, ...holes].flat();
        for (const face of faces) {
          let [i, j, k] = face;
          const p = corners[i], q = corners[j], r = corners[k];
          if ((q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x) > 0) [j, k] = [k, j];        // facing the sky
          for (const v of [corners[i], corners[j], corners[k]]) tops.push(v.x, 1, v.y);
        }
        for (const ring of rings) {
          for (let n = 0; n < ring.length; n += 1) {
            const p = ring[n], q = ring[(n + 1) % ring.length];
            const length = Math.hypot(q.x - p.x, q.y - p.y) || 1;
            const nx = (q.y - p.y) / length, nz = -(q.x - p.x) / length;
            walls.push(p.x, 0, p.y, q.x, 0, q.y, q.x, 1, q.y, p.x, 0, p.y, q.x, 1, q.y, p.x, 1, p.y);
            for (let k = 0; k < 6; k += 1) normals.push(nx, 0, nz);
            lines.push(p.x, 1, p.y, q.x, 1, q.y);
            unit.minX = Math.min(unit.minX, p.x); unit.maxX = Math.max(unit.maxX, p.x);
            unit.minZ = Math.min(unit.minZ, p.y); unit.maxZ = Math.max(unit.maxZ, p.y);
          }
        }
        unit.polygons.push(rings.map((ring) => ring.map((v) => [v.x, v.y])));      // on the ground, for placing the city pins
      }
      unit.top[1] = tops.length / 3 - unit.top[0];
      unit.wall[1] = walls.length / 3 - unit.wall[0];
      unit.line[1] = lines.length / 3 - unit.line[0];
      made.push([id, unit]);
    }
    const buffer = (positions, colorSize) => {
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
      geometry.setAttribute("color", new THREE.Float32BufferAttribute(new Float32Array((positions.length / 3) * colorSize).fill(1), colorSize));
      return geometry;
    };
    const wallGeometry = buffer(walls, 3);
    wallGeometry.setAttribute("normal", new THREE.Float32BufferAttribute(normals, 3));
    const model = {
      top: new THREE.Mesh(buffer(tops, 3), new THREE.MeshBasicMaterial({ vertexColors: true, toneMapped: false, side: THREE.DoubleSide })),
      side: new THREE.Mesh(wallGeometry, new THREE.MeshLambertMaterial({ vertexColors: true, toneMapped: false, side: THREE.DoubleSide })),
      line: new THREE.LineSegments(buffer(lines, 4), new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, toneMapped: false })),
      wallUp: Uint8Array.from({ length: walls.length / 3 }, (_, v) => (walls[v * 3 + 1] > 0.5 ? 1 : 0)),       // which wall corners are at the top
    };
    for (const object of [model.top, model.side, model.line]) {
      object.frustumCulled = false;                   // heights change after the fact
      scene.add(object);
    }
    view.model = model;
    for (const [id, unit] of made) {
      pillars.set(id, unit);
      raise(unit, FLAT_HEIGHT);
      tint(unit, false);
    }
    view.shapes = description.shapes;
    view.frameText = description.frame.join(",");
  }

  const each = ([start, count], task) => { for (let v = start; v < start + count; v += 1) task(v); };

  function raise(unit, height) {
    const { top, side, line, wallUp } = view.model;
    unit.height = height;
    const tops = top.geometry.attributes.position, walls = side.geometry.attributes.position, lines = line.geometry.attributes.position;
    each(unit.top, (v) => tops.setY(v, height));
    each(unit.wall, (v) => walls.setY(v, wallUp[v] ? height : 0));
    each(unit.line, (v) => lines.setY(v, height + 0.35));
    tops.needsUpdate = walls.needsUpdate = lines.needsUpdate = true;
  }

  function tint(unit, hovered) {
    const { top, side, line } = view.model;
    const color = new view.THREE.Color().setStyle(unit.color);
    if (hovered) color.lerp(new view.THREE.Color(0xffffff), 0.28);
    const edge = new view.THREE.Color(unit.selected ? 0xffc400 : 0xffffff);
    const opacity = unit.selected ? 1 : view.pillars.size > 900 ? 0.4 : 0.75;
    const tops = top.geometry.attributes.color, walls = side.geometry.attributes.color, lines = line.geometry.attributes.color;
    each(unit.top, (v) => tops.setXYZ(v, color.r, color.g, color.b));
    each(unit.wall, (v) => walls.setXYZ(v, color.r, color.g, color.b));
    each(unit.line, (v) => lines.setXYZW(v, edge.r, edge.g, edge.b, opacity));
    tops.needsUpdate = walls.needsUpdate = lines.needsUpdate = true;
  }

  // The outlines a scene names, from this browser's own page: its readings, or on a display the shapes it has mirrored.
  function sourcesFor(host, description) {
    const wanted = Object.keys(description.units);
    if (host === localHost) {
      const found = wanted.map((id) => [id, areas.get(id)?.polygons]);
      return found.every(([, polygons]) => polygons) ? found : null;
    }
    const root = zoomRoot();
    if (!root?.getCTM()) return null;
    const inverse = root.getCTM().inverse();
    const marked = new Map([...document.querySelectorAll("#map [data-p3d]")].map((path) => [path.getAttribute("data-p3d"), path]));
    const found = wanted.map((id) => {
      const path = marked.get(id);
      return [id, path ? ringsOfPath(path, root, inverse)?.polygons : null];
    });
    return found.every(([, polygons]) => polygons) ? found : null;
  }

  function applyScene(host, description) {
    if (view.shapes !== description.shapes || view.frameText !== description.frame.join(",")) {
      const sources = sourcesFor(host, description);
      if (!sources) return false;
      build(description, sources);
    }
    for (const [id, [color, height, selected]] of Object.entries(description.units)) {
      const unit = view.pillars.get(id);
      if (!unit) continue;
      unit.color = String(color);
      unit.selected = selected;
      raise(unit, Math.max(1, Number(height) || 1));
      tint(unit, view.hovered === id);
    }
    const cities = JSON.stringify(description.cities || []);
    if (view.citiesText !== cities) {
      buildPins(description.cities || []);
      view.citiesText = cities;
    }
    return true;
  }

  // ---------- city pins ----------
  // The flat map's cities, each standing on its area's pillar: a white stem and a lit ball in the flat map's colours, with the name beside it. Pins keep one size on screen at any zoom, and one
  // behind a taller area shows through faintly. As on the flat map, a metro area's other cities appear on zooming in, and a city whose name has no free place waits.

  const PIN = { stem: 16, thick: 1.1, ball: 4.2, capital: 5.6, rim: 1.4, text: 11 };      // screen pixels
  const REVEAL_ZOOM = 1 / 2.5;

  function cityLabel(THREE, name, capital) {
    const sharp = 3;
    const canvas = document.createElement("canvas");
    const context = canvas.getContext("2d");
    const font = `${capital ? 700 : 600} ${PIN.text}px ${getComputedStyle(document.body).fontFamily}`;
    context.font = font;
    const width = Math.ceil(context.measureText(name).width) + 8, height = PIN.text + 7;
    canvas.width = width * sharp;
    canvas.height = height * sharp;
    context.scale(sharp, sharp);
    context.font = font;
    context.textBaseline = "middle";
    context.lineJoin = "round";
    context.strokeStyle = "#ffffff";
    context.lineWidth = 3.5;
    context.strokeText(name, 4, height / 2);
    context.fillStyle = "#1a1a2e";
    context.fillText(name, 4, height / 2);
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.generateMipmaps = false;
    texture.minFilter = THREE.LinearFilter;
    const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: texture, transparent: true, depthTest: false, depthWrite: false, toneMapped: false }));
    sprite.renderOrder = 20;
    sprite.frustumCulled = false;
    return { sprite, width, height };
  }

  function unitUnder(x, z) {
    let nearest = null, best = Infinity;
    for (const unit of view.pillars.values()) {
      if (x >= unit.minX && x <= unit.maxX && z >= unit.minZ && z <= unit.maxZ && inside(unit.polygons, [x, z])) return unit;
      const distance = Math.hypot(x - (unit.minX + unit.maxX) / 2, z - (unit.minZ + unit.maxZ) / 2);
      if (distance < best) { best = distance; nearest = unit; }
    }
    return nearest;                                   // a harbour front just off a simplified coastline
  }

  function clearPins() {
    const pins = view.pins;
    view.pins = null;
    view.citiesText = null;
    if (!pins) return;
    for (const mesh of pins.parts) {
      view.scene.remove(mesh);
      mesh.geometry.dispose();
      mesh.material.dispose();
      mesh.dispose();
    }
    for (const { label } of pins.list) {
      view.scene.remove(label.sprite);
      label.sprite.material.map.dispose();
      label.sprite.material.dispose();
    }
  }

  function buildPins(cities) {
    clearPins();
    if (!cities.length) return;
    const { THREE, scene } = view;
    const list = cities.map(([px, py, name, capital, population, always]) => {
      const [x, z] = view.toModel(Number(px), Number(py));
      return { x, z, capital: Boolean(capital), population, always: Boolean(always), unit: unitUnder(x, z), label: cityLabel(THREE, String(name), capital) };
    });
    list.sort((a, b) => (b.capital - a.capital) || (b.population - a.population));        // the capital, then by size: who gets room for a name first
    const stem = new THREE.CylinderGeometry(1, 1, 1, 8).translate(0, 0.5, 0);
    const ball = new THREE.SphereGeometry(1, 20, 14);
    // Each part twice: faint and drawn through everything, then solid where nothing stands in front.
    const part = (geometry, order, ghost, Material, options) => {
      const mesh = new THREE.InstancedMesh(geometry, new Material({ transparent: true, opacity: ghost ? 0.4 : 1, depthTest: !ghost, depthWrite: !ghost, toneMapped: false, ...options }), list.length);
      mesh.renderOrder = order;
      mesh.frustumCulled = false;
      scene.add(mesh);
      return mesh;
    };
    const white = { color: 0xffffff }, rim = { color: 0xffffff, side: THREE.BackSide };
    const parts = [true, false].flatMap((ghost) => {
      const order = ghost ? 9 : 12;
      return [part(stem, order, ghost, THREE.MeshBasicMaterial, white), part(ball, order + 1, ghost, THREE.MeshBasicMaterial, rim), part(ball, order + 2, ghost, THREE.MeshLambertMaterial, {})];
    });
    list.forEach((pin, i) => {
      const color = new THREE.Color(pin.capital ? 0xb2182b : 0x1a1a2e);
      parts[2].setColorAt(i, color);
      parts[5].setColorAt(i, color);
      scene.add(pin.label.sprite);
    });
    view.pins = { list, parts };
  }

  // Run before every drawing: sizes the pins for this viewpoint and finds each name a free place.
  function layoutPins() {
    const pins = view.pins;
    if (!pins || !view.host) return;
    const { THREE, eye } = view;
    const width = view.host.clientWidth || 1, height = view.host.clientHeight || 1;
    eye.updateMatrixWorld();
    const perDistance = (2 * Math.tan((FOV * Math.PI) / 360)) / height;     // model units to one screen pixel, for each unit of distance
    const closeUp = camera.zoom <= REVEAL_ZOOM;
    const names = [], dots = [];
    const hits = (box, taken) => taken.some((other) => box[0] < other[2] && box[2] > other[0] && box[1] < other[3] && box[3] > other[1]);
    const matrix = new THREE.Matrix4(), upright = new THREE.Quaternion(), at = new THREE.Vector3(), size = new THREE.Vector3(), point = new THREE.Vector3();
    const set = (index, i, x, y, z, sx, sy, sz) => {
      matrix.compose(at.set(x, y, z), upright, size.set(sx, sy, sz));
      pins.parts[index].setMatrixAt(i, matrix);
      pins.parts[index + 3].setMatrixAt(i, matrix);
    };
    pins.list.forEach((pin, i) => {
      const base = pin.unit ? pin.unit.height : FLAT_HEIGHT;
      const one = Math.max(1, -point.set(pin.x, base, pin.z).applyMatrix4(eye.matrixWorldInverse).z) * perDistance;
      const top = base + PIN.stem * one;
      const reach = Math.max(1, -point.set(pin.x, top, pin.z).applyMatrix4(eye.matrixWorldInverse).z) * perDistance;
      point.set(pin.x, top, pin.z).project(eye);
      const sx = ((point.x + 1) / 2) * width, sy = ((1 - point.y) / 2) * height;
      const radius = pin.capital ? PIN.capital : PIN.ball;
      const outer = radius + PIN.rim;
      const { sprite, width: w, height: h } = pin.label;
      let place = null;
      if ((pin.always || closeUp) && point.z < 1 && sx > -20 && sx < width + 20 && sy > -20 && sy < height + 20) {
        const dot = [sx - outer, sy - outer, sx + outer, sy + outer];
        if (!hits(dot, names)) {
          place = [[outer, -h / 2], [-outer - w, -h / 2], [-w / 2, -outer - h], [outer - 2, -outer - h + 3], [2 - outer - w, -outer - h + 3], [-w / 2, outer]]
            .find(([dx, dy]) => { const box = [sx + dx, sy + dy, sx + dx + w, sy + dy + h]; return !hits(box, names) && !hits(box, dots); }) || null;
          if (place) {
            dots.push(dot);
            names.push([sx + place[0], sy + place[1], sx + place[0] + w, sy + place[1] + h]);
          }
        }
      }
      sprite.visible = Boolean(place);
      if (!place) {
        for (const index of [0, 1, 2]) set(index, i, 0, 0, 0, 0, 0, 0);
        return;
      }
      sprite.position.set(pin.x, top, pin.z);
      sprite.scale.set(w * reach, h * reach, 1);
      sprite.center.set(-place[0] / w, (place[1] + h) / h);
      set(0, i, pin.x, base, pin.z, PIN.thick * one, top - base, PIN.thick * one);
      set(1, i, pin.x, top, pin.z, outer * reach, outer * reach, outer * reach);
      set(2, i, pin.x, top, pin.z, radius * reach, radius * reach, radius * reach);
    });
    for (const mesh of pins.parts) mesh.instanceMatrix.needsUpdate = true;
  }

  let drawing = false;
  let drawAgain = false;
  async function draw() {
    if (drawing) { drawAgain = true; return; }
    drawing = true;
    try {
      const host = currentHost();
      if (!host?.getAttribute("data-scene")) return;
      const { THREE, OrbitControls } = await loadLibraries();
      if (!host.isConnected) { drawAgain = true; return; }
      // Read after the wait, so that what is drawn and what is recorded as drawn are the same text.
      const text = host.getAttribute("data-scene");
      let description;
      try { description = JSON.parse(text); } catch (_) { return; }
      if (!description?.units) return;
      if (!view) view = createView(THREE, OrbitControls);
      const moved = view.host !== host || view.renderer.domElement.parentElement !== host;
      if (moved) {
        view.host = host;
        host.prepend(view.renderer.domElement);
        view.controls.enabled = host === localHost;
        view.renderer.domElement.style.pointerEvents = host === localHost ? "auto" : "none";
        watchHost(host);
        resize();
      }
      const changed = view.sceneText !== text;
      if (changed) {
        const reframed = view.frameText !== description.frame.join(",");
        if (!applyScene(host, description)) { if (host !== localHost) setTimeout(draw, 120); return; }      // a display still receiving the shapes
        view.sceneText = text;
        if (reframed) atHome = true;                    // the flat map now shows something else: look at it afresh
      }
      if (host !== localHost) { Object.assign(camera, parseCamera(host.getAttribute("data-camera"))); view.goal = null; }
      else if (changed || moved) standAtHome();
      place();
      paint();
    } catch (error) {
      console.error("3D population map failed", error);
      const note = currentHost()?.querySelector(".population3d-note");
      if (note) note.textContent = "The 3D map could not be drawn on this device. Choose Geographic Map instead.";
    } finally {
      drawing = false;
      if (drawAgain) { drawAgain = false; draw(); }
    }
  }

  // A mirrored display gets the controller's viewpoint a frame at a time over the network, unevenly spaced: it glides between them.
  let hostObserver = null;
  function watchHost(host) {
    hostObserver?.disconnect();
    hostObserver = new MutationObserver(() => {
      if (host === localHost) return;
      if (view.sceneText !== host.getAttribute("data-scene")) { draw(); return; }
      const goal = parseCamera(host.getAttribute("data-camera"));
      if (goal) glideTo(goal, 35);
    });
    hostObserver.observe(host, { attributes: true, attributeFilter: ["data-scene", "data-camera"] });
  }

  // ---------- pointer ----------

  function rayFrom(made, event) {
    const box = made.renderer.domElement.getBoundingClientRect();
    const point = new made.THREE.Vector2(((event.clientX - box.left) / box.width) * 2 - 1, -((event.clientY - box.top) / box.height) * 2 + 1);
    const caster = new made.THREE.Raycaster();
    caster.setFromCamera(point, made.eye);
    return caster.ray;
  }

  // The nearest area under the pointer. Only areas whose surrounding box the line of sight crosses are examined, so this stays quick on every pointer move.
  function areaAt(made, event) {
    if (!made.model) return null;
    const { THREE } = made;
    const ray = rayFrom(made, event);
    const box = new THREE.Box3(), a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3(), hit = new THREE.Vector3();
    let found = null, nearest = Infinity;
    for (const [id, unit] of made.pillars) {
      box.min.set(unit.minX, 0, unit.minZ);
      box.max.set(unit.maxX, unit.height, unit.maxZ);
      if (!ray.intersectsBox(box)) continue;
      for (const [mesh, [start, count]] of [[made.model.top, unit.top], [made.model.side, unit.wall]]) {
        const at = mesh.geometry.attributes.position;
        for (let v = start; v < start + count; v += 3) {
          if (!ray.intersectTriangle(a.fromBufferAttribute(at, v), b.fromBufferAttribute(at, v + 1), c.fromBufferAttribute(at, v + 2), false, hit)) continue;
          const distance = hit.distanceToSquared(ray.origin);
          if (distance < nearest) { nearest = distance; found = id; }
        }
      }
    }
    return found;
  }

  function highlight(made, id) {
    if (made.hovered === id) return;
    const before = made.pillars.get(made.hovered);
    made.hovered = id;
    if (before) tint(before, false);
    const after = made.pillars.get(id);
    if (after) tint(after, true);
    paint();
  }

  const NO_RESULTS = /\bno (election )?results\b|\bno votes\b|\bresults? (are |is )?(not available|unavailable)\b/i;
  // The flat map's hover card, once it has filled itself in, also says how many people the pillar stands for.
  function addFigure(id) {
    let card;
    try { card = tooltip; } catch (_) { return; }
    if (!card || card.style.display === "none" || !current) return;
    const index = current.areas.findIndex((a) => a.id === id);
    if (index < 0 || current.areas[index].abroad) return;
    // Read tag by tag: textContent would run the name into the words ("FayetteNo results"), and the card would not be recognised.
    const plain = card.innerHTML.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
    // An area with no election results shows its name and "No results" and nothing else -- no population figure, no estimated votes left (owner, 2026-12-06).
    if (NO_RESULTS.test(plain) && !card.querySelector(".tooltip-candidate") && !card.querySelector(".p3d-none")) {
      const heading = card.querySelector("strong, h4, .tooltip-name");
      const name = (heading?.textContent || "").trim();
      const bare = document.createElement("div");
      bare.className = "p3d-none";
      if (name) { const strong = document.createElement("strong"); strong.textContent = name; bare.append(strong, document.createElement("br")); }
      bare.append("No results");
      card.replaceChildren(bare);
      return;
    }
    if (card.querySelector(".p3d-none")) return;
    const value = current.values[index];
    const words = current.kind === "voters" ? "registered voters" : current.kind === "towns" ? "population (Census)" : "estimated residents";
    const text = value == null ? "No population figure for this area" : `${value.toLocaleString("en-US")} ${words}`;
    let line = card.querySelector(".p3d-figure");
    if (!line) {
      line = document.createElement("div");
      line.className = "tooltip-population p3d-figure";
      card.appendChild(line);
    }
    if (line.textContent !== text) line.textContent = text;
  }

  // Pointer events handed to the flat map's own shape, so that its card, selection and drill-down answer as they would there.
  let touched = null;                                 // the flat shape the pointer is "on"
  function send(element, type, at, bubbles = true) {
    const Kind = type.startsWith("pointer") ? PointerEvent : MouseEvent;
    element.dispatchEvent(new Kind(type, { bubbles, cancelable: true, view: window, clientX: at.clientX, clientY: at.clientY, screenX: at.screenX, screenY: at.screenY,
      shiftKey: at.shiftKey, ctrlKey: at.ctrlKey, metaKey: at.metaKey, altKey: at.altKey }));
  }
  function point(element, at) {
    if (touched !== element) {
      leave(at);
      touched = element;
      if (element) { send(element, "pointerover", at); send(element, "pointerenter", at, false); send(element, "mouseover", at); send(element, "mouseenter", at, false); }
    }
    if (element) { send(element, "pointermove", at); send(element, "mousemove", at); addFigure(idOf(element)); }
  }
  function leave(at = { clientX: 0, clientY: 0 }) {
    const element = touched;
    touched = null;
    if (!element?.isConnected) { if (element) cardHidden(); return; }
    send(element, "pointerout", at); send(element, "pointerleave", at, false); send(element, "mouseout", at); send(element, "mouseleave", at, false);
  }
  function cardHidden() {
    if (touched && !touched.isConnected) { touched = null; try { tooltip.style.display = "none"; } catch (_) { /* no card on this page */ } }
  }

  function wirePointer(made) {
    const canvas = made.renderer.domElement;
    let down = null;
    let waiting = null;                               // the newest hover position, looked at once per frame however fast a mouse or pen reports
    canvas.addEventListener("pointerdown", (event) => {
      down = event.isPrimary ? { x: event.clientX, y: event.clientY, button: event.button } : null;
      waiting = null;
      leave(event);
    });
    canvas.addEventListener("pointerup", (event) => {
      const start = down;
      down = null;
      if (!start || start.button !== 0 || Math.hypot(event.clientX - start.x, event.clientY - start.y) > 7) return;
      const id = areaAt(made, event);
      const element = areas.get(id)?.element;
      if (!element?.isConnected) return;
      const at = { clientX: event.clientX, clientY: event.clientY, screenX: event.screenX, screenY: event.screenY, shiftKey: event.shiftKey, ctrlKey: event.ctrlKey, metaKey: event.metaKey, altKey: event.altKey };
      const click = () => { point(element, at); send(element, "click", at); highlight(made, id); markDirty(); };
      // A finger cannot hover: as on the flat map, a tap also brings up the card. After the browser's own end-of-touch events, which would dismiss it.
      if (event.pointerType === "touch") setTimeout(click, 30);
      else click();
    });
    canvas.addEventListener("pointermove", (event) => {
      if (event.pointerType === "touch" || event.buttons) { if (event.buttons) { waiting = null; leave(event); } return; }
      const first = !waiting;
      waiting = { clientX: event.clientX, clientY: event.clientY, screenX: event.screenX, screenY: event.screenY };
      if (!first) return;
      requestAnimationFrame(() => {
        const at = waiting;
        waiting = null;
        if (!at || !canvas.isConnected) return;
        const id = areaAt(made, at);
        const changed = made.hovered !== id;
        highlight(made, id);
        point(areas.get(id)?.element || null, at);
        if (changed && made === view) paintNow();       // the new highlight and the new card appear in the same frame
      });
    });
    canvas.addEventListener("pointerleave", (event) => {
      if (event.pointerType === "touch") return;
      waiting = null;
      highlight(made, null);
      leave(event);
    });
    document.addEventListener("pointerdown", (event) => { if (touched && event.pointerType === "touch" && event.target !== canvas) { leave(event); highlight(made, null); } }, true);
    canvas.addEventListener("dblclick", (event) => event.stopPropagation());
    canvas.addEventListener("click", (event) => event.stopPropagation());      // the click that counts is the one passed to the flat shape
  }

  // Wheel and trackpad: a smooth zoom toward the point under the pointer.
  function wheelZoom(event) {
    if (!view || view.host !== localHost) return;
    event.preventDefault();
    event.stopPropagation();
    const pixels = event.deltaY * (event.deltaMode === 1 ? 33 : 1) * (event.ctrlKey ? 5 : 1);      // a trackpad pinch arrives as small ctrl+wheel steps
    const from = view.goal || camera;
    const zoom = clampZoom(from.zoom * Math.exp(Math.max(-300, Math.min(300, pixels)) * 0.0016));
    const goal = { ...from, zoom };
    const ray = rayFrom(view, event);
    if (ray.direction.y < -0.01) {
      const at = ray.at((20 - ray.origin.y) / ray.direction.y, new view.THREE.Vector3());
      const share = zoom / from.zoom;
      goal.x = clampTo(at.x + (from.x - at.x) * share, view.extent.halfX + PLANE);
      goal.z = clampTo(at.z + (from.z - at.z) * share, view.extent.halfZ + PLANE);
    }
    leave(event);
    atHome = false;
    glideTo(goal, 70);
  }

  // ---------- the map's own zoom buttons ----------

  function zoomBy(factor) {
    if (!localHost || !view) return false;
    const from = view.goal || camera;
    atHome = false;
    glideTo({ ...from, zoom: clampZoom(from.zoom / factor) }, 70);
    return true;
  }

  function reset() {
    if (!localHost || !view) return false;
    atHome = true;
    glideTo(homeView(), 90);
    return true;
  }

  // ---------- keeping up with the page ----------

  let warmed = false;
  function warm() {                                    // fetch three.js while the page is idle, so that the first click is quick
    if (warmed || !layout()?.classList.contains("has-population3d")) return;
    warmed = true;
    (window.requestIdleCallback || ((task) => setTimeout(task, 400)))(() => { loadLibraries().catch(() => {}); });
  }

  let offerDirty = true;
  function keepUp() {
    if (onWorld()) {
      if (chosen && document.querySelector("#map svg.app-svg")) { chosen = false; syncButtons(); }
      offer(false);
      if (localHost) hide();
      return;
    }
    if (offerDirty) { offerDirty = false; offer(canOffer()); }
    warm();
    if (!chosen) return;
    syncButtons();
    if (failedAt && Date.now() - failedAt > 10000) { failedAt = 0; markDirty(); }
    if (localHost && !localHost.isConnected) markDirty();
    const now = performance.now();
    if (dirty && !looping && (now - dirtyAt > 140 || now - dirtySince > 900)) refresh();      // once the flat map has settled
  }

  function start() {
    const map = mapElement();
    if (!map) return;
    new MutationObserver((records) => {
      for (const record of records) {
        const target = record.target.nodeType === 1 ? record.target : record.target.parentElement;
        if (!target || target.closest("#population3d, #pen-canvas, #pen-cursor-dot")) continue;
        markDirty();
        offerDirty = true;
        break;
      }
    }).observe(map, { childList: true, subtree: true, attributes: true, attributeFilter: ["d", "fill", "style", "class", "display", "transform", "opacity"] });
    // A mirrored display receives the element from its controller; draw whenever one appears.
    new MutationObserver(() => {
      const host = currentHost();
      if (host && host !== localHost && (!view || view.host !== host || view.renderer.domElement.parentElement !== host)) draw();
    }).observe(map, { childList: true });
    map.addEventListener("transitionend", markDirty);      // a fade or colour change made by CSS alters no attribute: look again once it has finished
    const appLayoutElement = layout();
    appLayoutElement?.addEventListener("transitionend", (event) => { if (event.target === appLayoutElement) markDirty(); });
    if (appLayoutElement) new MutationObserver(() => { offerDirty = true; markDirty(); }).observe(appLayoutElement, { attributes: true, attributeFilter: ["class"] });
    document.getElementById("map-type-toggle")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-map-type]");
      if (button) choose(button.dataset.mapType === "POPULATION3D");
    });
    document.getElementById("swing-controls")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-swing-view]");
      if (button) choose(button.dataset.swingView === "POPULATION3D");
    });
    document.addEventListener("pointerup", () => { markDirty(); offerDirty = true; }, true);
    setInterval(keepUp, 120);
  }

  window.Population3D = { zoomBy, reset, choose, get chosen() { return chosen; }, get active() { return Boolean(localHost); } };
  start();
})();
