// "3D Margin Map" -- a third Map Type beside Geographic and Tree Map (an experiment, offered only on Texas statewide races for now). Every county is a pillar whose
// base is the county's own shape, coloured exactly like the geographic map (countyColor) and as tall as the winner's margin in percentage points. The model can be
// turned, tilted, moved and zoomed.
//
// The whole view is described by two attributes of one element inside #map: data-scene (colour, height and selection per county) and data-camera. The controller
// writes them and draws from them; a broadcast display receives the same element through the ordinary page mirroring and draws from the same attributes with its own
// canvas (the canvas is never mirrored). three.js is self-hosted and only downloaded when the view is first opened.
(function () {
  "use strict";

  const STATES = new Set(["48"]);                    // Texas first; add FIPS codes here to extend
  const OFFICES = new Set(["SENATE", "SENATE_SPECIAL", "GOVERNOR", "LIEUTENANT_GOVERNOR", "ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "OTHER_STATEWIDE", "BALLOT_MEASURE"]);
  const PLANE = 1000;                                // the state's longer side, in model units
  const FULL_HEIGHT = 220;                           // a 100-point margin
  const FLAT_HEIGHT = 3;                             // a tie, or no figure
  const FOV = 32;
  const HOME = { azimuth: 0, polar: 0.76, zoom: 1, x: 0, z: 60 };      // looking from the south, aimed a little low so the whole state sits in view
  const THREE_URL = "/static/vendor/three/three.module.min.js";
  const CONTROLS_URL = "/static/vendor/three/OrbitControls.js";

  let libraries = null;
  let view = null;                                   // the one renderer, moved between host elements when the mirror replaces them
  let localHost = null;                              // the element this browser created itself (a controller or an ordinary visitor)
  let propsByFips = new Map();
  const shapes = new Map();                          // state fips -> county features with geometry
  let build = null;                                  // {fips, steps} while a state's pillars are being made
  const camera = { ...HOME };

  const layout = () => document.querySelector(".app-layout");
  const mapElement = () => document.getElementById("map");
  const currentHost = () => document.getElementById("margin3d");

  function eligible() {
    try {
      return mode === "state" && STATES.has(currentStateFips) && OFFICES.has(currentOfficeType) && !currentRaceIsHouseType
        && !isHouseType(currentNationalOfficeType) && currentNationalOfficeType !== "EARLY_VOTE" && currentNationalOfficeType !== "STATE_HOUSE"
        && !(typeof sleg !== "undefined" && sleg.active) && !window.SwingMaps?.active && !subdivisionIsMunicipal(currentStateFips);
    } catch (_) {
      return false;
    }
  }

  // ---------- the scene description ----------

  function pillarHeight(props) {
    if (!props.has_results || !Number.isFinite(props.margin)) return FLAT_HEIGHT;
    return FLAT_HEIGHT + Math.min(Math.max(props.margin, 0), 1) * FULL_HEIGHT;
  }

  function describe(features) {
    const counties = {};
    for (const feature of features) {
      const fips = String(feature.properties.fips);
      counties[fips] = [countyColor(feature), Math.round(pillarHeight(feature.properties) * 10) / 10, selectedCountyFips.has(fips) ? 1 : 0];
    }
    return JSON.stringify({ state: currentStateFips, counties });
  }

  const cameraText = () => [camera.azimuth, camera.polar, camera.zoom, camera.x, camera.z].map((n) => Number(n.toFixed(4))).join(",");

  function readCamera(text) {
    const parts = String(text || "").split(",").map(Number);
    if (parts.length !== 5 || !parts.every(Number.isFinite)) return false;
    [camera.azimuth, camera.polar, camera.zoom, camera.x, camera.z] = parts;
    return true;
  }

  // ---------- entry points used by map_app.js ----------

  let lastFeatures = [];

  function show(features) {
    const map = mapElement();
    if (!map) return;
    lastFeatures = features;
    propsByFips = new Map(features.map((f) => [String(f.properties.fips), f.properties]));
    if (features.every((f) => f.geometry)) shapes.set(currentStateFips, features);
    if (!localHost || !localHost.isConnected) {
      currentHost()?.remove();
      localHost = document.createElement("div");
      localHost.id = "margin3d";
      localHost.className = "margin3d-host";
      localHost.setAttribute("data-camera", cameraText());
      const note = document.createElement("div");
      note.className = "margin3d-note";
      note.textContent = "Pillar height: winning margin. Drag to turn and tilt, scroll or pinch to zoom, right-drag or two fingers to move.";
      localHost.appendChild(note);
      const svgElement = map.querySelector("svg.app-svg");
      if (svgElement) svgElement.after(localHost);
      else map.prepend(localHost);
    }
    layout()?.classList.add("margin3d-on");           // mirrored, so a broadcast display drops the city key too
    const scene = describe(features);
    if (localHost.getAttribute("data-scene") !== scene) localHost.setAttribute("data-scene", scene);
    draw();
  }

  function hide() {
    if (!localHost) return;
    layout()?.classList.remove("margin3d-on");
    localHost.remove();
    localHost = null;
    tooltip.style.display = "none";
  }

  function sync(features) {
    syncButton();
    if (eligible() && features.every((f) => f.geometry)) shapes.set(currentStateFips, features);      // what warm() builds from
    if (mapType === "MARGIN3D" && eligible()) show(features);
    else hide();
  }

  // Written only when this page's own answer changes: a broadcast display, whose own page is elsewhere, keeps the class it mirrors from its controller.
  let offered = false;
  function syncButton() {
    const now = eligible();
    if (now === offered || !layout()) return;
    offered = now;
    layout().classList.toggle("has-margin3d", now);
  }

  // ---------- drawing ----------

  async function loadLibraries() {
    if (!libraries) {
      libraries = Promise.all([import(THREE_URL), import(CONTROLS_URL)]).then(([three, controls]) => ({ THREE: three, OrbitControls: controls.OrbitControls }));
      libraries.catch(() => { libraries = null; });
    }
    return libraries;
  }

  const geometryRequests = new Map();
  function countyShapes(fips) {
    if (shapes.has(fips)) return Promise.resolve(shapes.get(fips));
    if (!geometryRequests.has(fips)) {
      const request = fetch(`/api/state/${fips}/counties.geojson`).then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      }).then((geojson) => { shapes.set(fips, geojson.features); return geojson.features; });
      request.catch(() => {}).finally(() => geometryRequests.delete(fips));
      geometryRequests.set(fips, request);
    }
    return geometryRequests.get(fips);
  }

  function createView(THREE, OrbitControls) {
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.domElement.className = "margin3d-canvas";
    const scene = new THREE.Scene();
    scene.add(new THREE.AmbientLight(0xffffff, 1.15));
    const sun = new THREE.DirectionalLight(0xffffff, 1.55);
    sun.position.set(-0.7, 1, 0.55);
    scene.add(sun);
    const eye = new THREE.PerspectiveCamera(FOV, 1, 5, 30000);
    const controls = new OrbitControls(eye, renderer.domElement);
    controls.enableDamping = false;
    controls.screenSpacePanning = false;
    controls.maxPolarAngle = 1.42;                    // never under the map
    controls.zoomToCursor = true;
    const made = { THREE, renderer, scene, eye, controls, state: null, pillars: new Map(), sceneText: null, extent: { radius: PLANE / 2, halfX: PLANE / 2, halfZ: PLANE / 2 }, host: null, applying: false, hovered: null };

    controls.addEventListener("change", () => {
      if (made.applying || made.host !== localHost || !localHost) return;
      const offset = eye.position.clone().sub(controls.target);
      camera.azimuth = controls.getAzimuthalAngle();
      camera.polar = controls.getPolarAngle();
      camera.zoom = offset.length() / fitDistance();
      camera.x = Math.max(-made.extent.halfX, Math.min(made.extent.halfX, controls.target.x));
      camera.z = Math.max(-made.extent.halfZ, Math.min(made.extent.halfZ, controls.target.z));
      localHost.setAttribute("data-camera", cameraText());
      paint();
    });
    wirePointer(made);
    new ResizeObserver(() => { if (made.host) { resize(); place(); paint(); } }).observe(renderer.domElement);
    return made;
  }

  // The distance at which the whole state fits the canvas, whatever its shape.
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
    view.renderer.setSize(width, height, false);
    view.eye.aspect = width / height;
    view.eye.updateProjectionMatrix();
  }

  function place() {
    const { eye, controls } = view;
    view.applying = true;
    const distance = fitDistance() * camera.zoom;
    controls.minDistance = fitDistance() * 0.12;
    controls.maxDistance = fitDistance() * 2.5;
    controls.target.set(camera.x, 40, camera.z);
    eye.position.set(
      camera.x + distance * Math.sin(camera.polar) * Math.sin(camera.azimuth),
      40 + distance * Math.cos(camera.polar),
      camera.z + distance * Math.sin(camera.polar) * Math.cos(camera.azimuth),
    );
    controls.update();
    view.applying = false;
  }

  let paintQueued = false;
  function paint() {
    if (paintQueued) return;
    paintQueued = true;
    requestAnimationFrame(() => {
      paintQueued = false;
      if (view?.host?.isConnected) view.renderer.render(view.scene, view.eye);
    });
  }

  const ringsOf = (geometry) => (geometry.type === "Polygon" ? [geometry.coordinates] : geometry.type === "MultiPolygon" ? geometry.coordinates : []);

  // One county per step, so the model can be made ahead of the first click without holding up the page.
  function* pillarSteps(fips, features) {
    const { THREE, scene, pillars } = view;
    for (const pillar of pillars.values()) {
      scene.remove(pillar.group);
      pillar.group.traverse((node) => node.geometry?.dispose());
      pillar.top.dispose(); pillar.side.dispose(); pillar.line.dispose();
    }
    pillars.clear();
    const mercator = d3.geoMercator().scale(1000).translate([0, 0]);
    const projected = features.map((f) => ringsOf(f.geometry).map((polygon) => polygon.map((ring) => ring.map((point) => mercator(point)))));
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const county of projected) for (const polygon of county) for (const [x, y] of polygon[0]) {
      if (x < minX) minX = x; if (x > maxX) maxX = x; if (y < minY) minY = y; if (y > maxY) maxY = y;
    }
    const scale = PLANE / Math.max(maxX - minX, maxY - minY);
    const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
    view.extent = { halfX: ((maxX - minX) * scale) / 2, halfZ: ((maxY - minY) * scale) / 2 };
    for (const [index, feature] of features.entries()) {
      const id = String(feature.properties.fips);
      const top = new THREE.MeshBasicMaterial({ toneMapped: false });
      const side = new THREE.MeshLambertMaterial({ toneMapped: false });
      const line = new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.75 });
      const group = new THREE.Group();
      for (const polygon of projected[index]) {
        const rings = polygon.map((ring) => ring.map(([x, y]) => new THREE.Vector2((x - cx) * scale, -(y - cy) * scale)));
        if (rings[0].length < 3) continue;
        const shape = new THREE.Shape(rings[0]);
        for (const hole of rings.slice(1)) shape.holes.push(new THREE.Path(hole));
        const solid = new THREE.ExtrudeGeometry(shape, { depth: 1, bevelEnabled: false });
        solid.rotateX(-Math.PI / 2);                  // the county outline lies on the ground, the extrusion points up
        const mesh = new THREE.Mesh(solid, [top, side]);
        mesh.userData.fips = id;
        group.add(mesh);
        for (const ring of rings) {
          const outline = new THREE.BufferGeometry().setFromPoints(ring.map((p) => new THREE.Vector3(p.x, 1.002, -p.y)));
          group.add(new THREE.LineLoop(outline, line));
        }
      }
      scene.add(group);
      pillars.set(id, { group, top, side, line, color: "#d9d9d9", selected: 0 });
      yield;
    }
    view.state = fips;
  }

  function startBuild(fips, features) {
    if (build?.fips === fips || view.state === fips) return;
    view.state = null;
    build = { fips, steps: pillarSteps(fips, features) };
  }

  // Carries the build on until `deadline`; true once nothing is left to make.
  function buildUntil(deadline) {
    while (build) {
      if (build.steps.next().done) build = null;
      else if (performance.now() >= deadline) return false;
    }
    return true;
  }

  function tint(pillar, hovered) {
    const color = new view.THREE.Color().setStyle(pillar.color);
    if (hovered) color.lerp(new view.THREE.Color(0xffffff), 0.28);
    pillar.top.color.copy(color);
    pillar.side.color.copy(color);
    pillar.line.color.set(pillar.selected ? 0xffc400 : 0xffffff);
    pillar.line.opacity = pillar.selected ? 1 : 0.75;
  }

  function applyScene(description) {
    for (const [fips, [color, height, selected]] of Object.entries(description.counties)) {
      const pillar = view.pillars.get(fips);
      if (!pillar) continue;
      pillar.color = String(color);
      pillar.selected = selected;
      pillar.group.scale.y = Math.max(1, Number(height) || 1);
      tint(pillar, view.hovered === fips);
    }
  }

  let drawing = false;
  let drawAgain = false;
  async function draw() {
    if (drawing) { drawAgain = true; return; }
    drawing = true;
    try {
      const host = currentHost();
      if (!host) return;
      let description;
      try { description = JSON.parse(host.getAttribute("data-scene")); } catch (_) { return; }
      if (!description || !STATES.has(description.state)) return;
      const { THREE, OrbitControls } = await loadLibraries();
      const features = await countyShapes(description.state);
      if (!host.isConnected) { drawAgain = true; return; }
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
      if (view.state !== description.state) { startBuild(description.state, features); buildUntil(Infinity); view.sceneText = null; }
      if (host !== localHost) readCamera(host.getAttribute("data-camera"));
      const text = host.getAttribute("data-scene");
      if (view.sceneText !== text) { applyScene(description); view.sceneText = text; }
      place();
      paint();
    } catch (error) {
      console.error("3D margin map failed", error);
      const host = currentHost();
      const note = host?.querySelector(".margin3d-note");
      if (note) note.textContent = "The 3D map could not be drawn on this device. Choose Geographic Map instead.";
    } finally {
      drawing = false;
      if (drawAgain) { drawAgain = false; draw(); }
    }
  }

  // Attribute changes of a mirrored element arrive one frame at a time while the controller turns the model.
  let hostObserver = null;
  function watchHost(host) {
    hostObserver?.disconnect();
    hostObserver = new MutationObserver(() => {
      if (host === localHost) return;
      if (readCamera(host.getAttribute("data-camera")) && view.sceneText === host.getAttribute("data-scene")) { place(); paint(); }
      else draw();
    });
    hostObserver.observe(host, { attributes: true, attributeFilter: ["data-scene", "data-camera"] });
  }

  // ---------- pointer ----------

  function countyAt(made, event) {
    const box = made.renderer.domElement.getBoundingClientRect();
    const point = new made.THREE.Vector2(((event.clientX - box.left) / box.width) * 2 - 1, -((event.clientY - box.top) / box.height) * 2 + 1);
    const ray = new made.THREE.Raycaster();
    ray.setFromCamera(point, made.eye);
    const hit = ray.intersectObjects(made.scene.children, true).find((h) => h.object.isMesh);
    return hit ? hit.object.userData.fips : null;
  }

  function hover(made, fips) {
    if (made.hovered === fips) return;
    const before = made.pillars.get(made.hovered);
    made.hovered = fips;
    if (before) tint(before, false);
    const after = made.pillars.get(fips);
    if (after) tint(after, true);
    paint();
  }

  function wirePointer(made) {
    const canvas = made.renderer.domElement;
    let down = null;
    canvas.addEventListener("pointerdown", (event) => { down = event.isPrimary ? { x: event.clientX, y: event.clientY, button: event.button } : null; tooltip.style.display = "none"; });
    canvas.addEventListener("pointerup", (event) => {
      const start = down;
      down = null;
      if (!start || start.button !== 0 || Math.hypot(event.clientX - start.x, event.clientY - start.y) > 7) return;
      const fips = countyAt(made, event);
      const props = propsByFips.get(fips);
      if (!props) return;
      if (countySelectMode === "multi") toggleCountySelection(fips);
      else showCountyDetail(fips, props.name, props);
      if (localHost) show(lastFeatures);
    });
    canvas.addEventListener("pointermove", (event) => {
      if (event.pointerType === "touch" || event.buttons) { tooltip.style.display = "none"; return; }
      const fips = countyAt(made, event);
      hover(made, fips);
      const props = propsByFips.get(fips);
      hoveredCountyFips = props ? fips : null;
      if (!props) { tooltip.style.display = "none"; return; }
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = countyTooltipHtml(props);
    });
    canvas.addEventListener("pointerleave", () => { hover(made, null); hoveredCountyFips = null; tooltip.style.display = "none"; });
    canvas.addEventListener("wheel", (event) => event.stopPropagation(), { passive: true });
    canvas.addEventListener("dblclick", (event) => event.stopPropagation());
  }

  // ---------- the map's own zoom buttons ----------

  function zoomBy(factor) {
    if (!localHost || !view) return false;
    camera.zoom = Math.max(0.12, Math.min(2.5, camera.zoom / factor));
    localHost.setAttribute("data-camera", cameraText());
    place();
    paint();
    return true;
  }

  function reset() {
    if (!localHost || !view) return false;
    Object.assign(camera, HOME);
    localHost.setAttribute("data-camera", cameraText());
    place();
    paint();
    return true;
  }

  // ---------- keeping up with the page ----------

  // Once the button is offered, get ready for the first click while the page is idle: fetch three.js, make the pillars a few counties at a time and draw them once unseen.
  // A broadcast display does the same, or it would start only after the controller's click.
  const later = (task) => (window.requestIdleCallback ? requestIdleCallback(task, { timeout: 1500 }) : setTimeout(task, 200));

  let warmed = false;
  function warm() {
    if (warmed || !layout()?.classList.contains("has-margin3d")) return;
    const own = eligible();
    const fips = own ? currentStateFips : STATES.size === 1 ? [...STATES][0] : null;       // a display cannot tell which state while only one is offered
    if (own && !shapes.has(fips)) return;                                                  // the page's own shapes arrive with its map
    warmed = true;
    later(async () => {
      try {
        const { THREE, OrbitControls } = await loadLibraries();
        if (!fips) return;
        const features = await countyShapes(fips);
        if (view?.host) return;                                                            // already opened
        if (!view) view = createView(THREE, OrbitControls);
        startBuild(fips, features);
        prepare();
      } catch (_) { /* the click itself tries again and says so if it cannot */ }
    });
  }

  function prepare() {
    if (!view || view.host) return;
    if (!buildUntil(performance.now() + 12)) { later(prepare); return; }
    view.eye.position.set(0, 2200, 1);                 // everything in sight, so every shader and shape reaches the graphics card now
    view.eye.lookAt(0, 0, 0);
    view.renderer.render(view.scene, view.eye);
  }

  function keepUp() {
    syncButton();
    warm();
    let wanted = false;
    try {
      // Leaving the state ends the 3D view; another view of the same state (a House district, say) only sets it aside.
      if (mapType === "MARGIN3D" && !(mode === "state" && STATES.has(currentStateFips))) {
        mapType = "GEOGRAPHIC";
        document.querySelectorAll("#map-type-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.mapType === "GEOGRAPHIC"));
      }
      wanted = mapType === "MARGIN3D" && eligible();
    } catch (_) { /* the page's own scripts are not ready */ }
    if (!localHost) return;
    if (!wanted) { hide(); return; }
    if (localHost.isConnected && describe(lastFeatures) !== localHost.getAttribute("data-scene")) show(lastFeatures);      // selection hotkeys change no map data
  }

  function start() {
    const map = mapElement();
    if (!map) return;
    // A mirrored display receives the element from its controller; draw whenever one appears.
    new MutationObserver(() => {
      const host = currentHost();
      if (host && (!view || view.host !== host || view.renderer.domElement.parentElement !== host)) draw();
    }).observe(map, { childList: true });
    setInterval(keepUp, 300);
  }

  window.Margin3D = { sync, zoomBy, reset, eligible, get active() { return Boolean(localHost); } };
  start();
})();
