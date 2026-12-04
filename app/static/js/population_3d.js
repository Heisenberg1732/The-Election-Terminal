// "3D Population Map" -- a third Map Type beside Geographic and Tree Map (an experiment, offered only on Texas statewide races for now). Every county is a pillar whose
// base is the county's own shape, coloured exactly like the geographic map (countyColor), so it shows how the county voted, and as tall as its number of registered
// voters (the figures that size the Tree Map). The model can be turned, tilted, moved and zoomed.
//
// The whole view is described by two attributes of one element inside #map: data-scene (colour, height and selection per county) and data-camera. The controller
// writes them and draws from them; a broadcast display receives the same element through the ordinary page mirroring and draws from the same attributes with its own
// canvas (the canvas is never mirrored). three.js is self-hosted and only downloaded when the view is first opened.
(function () {
  "use strict";

  const STATES = new Set(["48"]);                    // Texas first; add FIPS codes here to extend
  const OFFICES = new Set(["SENATE", "SENATE_SPECIAL", "GOVERNOR", "LIEUTENANT_GOVERNOR", "ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "OTHER_STATEWIDE", "BALLOT_MEASURE"]);
  const PLANE = 1000;                                // the state's longer side, in model units
  const FULL_HEIGHT = 380;                           // the state's most populous county; every other pillar is in true proportion to it
  const FLAT_HEIGHT = 3;                             // the thickness every county has, with or without a figure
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
  const currentHost = () => document.getElementById("population3d");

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

  const votersOf = (props) => (Number.isFinite(props.registered_voters) && props.registered_voters > 0 ? props.registered_voters : null);

  function pillarHeight(props, most) {
    const voters = votersOf(props);
    return voters == null ? FLAT_HEIGHT : FLAT_HEIGHT + (voters / most) * FULL_HEIGHT;
  }

  function describe(features) {
    const most = Math.max(1, ...features.map((f) => votersOf(f.properties) || 0));
    const counties = {};
    for (const feature of features) {
      const fips = String(feature.properties.fips);
      counties[fips] = [countyColor(feature), Math.round(pillarHeight(feature.properties, most) * 10) / 10, selectedCountyFips.has(fips) ? 1 : 0];
    }
    return JSON.stringify({ state: currentStateFips, counties });
  }

  const cameraText = () => [camera.azimuth, camera.polar, camera.zoom, camera.x, camera.z].map((n) => Number(n.toFixed(4))).join(",");

  function parseCamera(text) {
    const parts = String(text || "").split(",").map(Number);
    if (parts.length !== 5 || !parts.every(Number.isFinite)) return null;
    const [azimuth, polar, zoom, x, z] = parts;
    return { azimuth, polar, zoom, x, z };
  }

  const clampZoom = (zoom) => Math.max(0.12, Math.min(2.5, zoom));
  const clampTo = (value, half) => Math.max(-half, Math.min(half, value));

  // ---------- entry points used by map_app.js ----------

  let lastFeatures = [];
  let wantedFeatures = null;                         // the newest map handed over, for when the voter figures arrive after it

  function noteText() {
    if (!voterRegFetchedForState.has(currentStateFips)) return "Registered-voter figures are unavailable right now, so the counties are flat.";
    const asOf = voterRegAsOf[currentStateFips];
    const when = asOf ? ` (${new Date(`${asOf}T12:00:00`).toLocaleDateString("en-US", { month: "long", year: "numeric" })})` : "";
    return `Pillar height: registered voters${when}. Drag to turn and tilt, scroll or pinch to zoom, right-drag or two fingers to move.`;
  }

  function show(features) {
    const map = mapElement();
    if (!map) return;
    lastFeatures = features;
    mergeVoterRegIntoFeatures(features);
    propsByFips = new Map(features.map((f) => [String(f.properties.fips), f.properties]));
    if (features.every((f) => f.geometry)) shapes.set(currentStateFips, features);
    if (!localHost || !localHost.isConnected) {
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
    }
    const note = localHost.querySelector(".population3d-note");
    const text = noteText();
    if (note && note.textContent !== text) note.textContent = text;
    layout()?.classList.add("population3d-on");       // mirrored, so a broadcast display drops the city key too
    cardFor = null;                                   // the figures may have changed under the pointer
    const scene = describe(features);
    if (localHost.getAttribute("data-scene") !== scene) localHost.setAttribute("data-scene", scene);
    draw();
  }

  function hide() {
    if (!localHost) return;
    layout()?.classList.remove("population3d-on");
    localHost.remove();
    localHost = null;
    hideCard();
  }

  function sync(features) {
    syncButton();
    wantedFeatures = features;
    if (eligible() && features.every((f) => f.geometry)) shapes.set(currentStateFips, features);      // what warm() builds from
    if (!(mapType === "POPULATION3D" && eligible())) { hide(); return; }
    const state = currentStateFips;
    if (voterRegFetchedForState.has(state)) { show(features); return; }
    ensureVoterRegForCartogram(state).then(() => {   // a failed request still draws the map, and says the figures are unavailable
      if (wantedFeatures === features && mapType === "POPULATION3D" && eligible() && currentStateFips === state) show(features);
    });
  }

  // Written only when this page's own answer changes: a broadcast display, whose own page is elsewhere, keeps the class it mirrors from its controller.
  let offered = false;
  function syncButton() {
    const now = eligible();
    if (now === offered || !layout()) return;
    offered = now;
    layout().classList.toggle("has-population3d", now);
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
    const made = { THREE, renderer, scene, eye, controls, state: null, model: null, pillars: new Map(), sceneText: null, extent: { halfX: PLANE / 2, halfZ: PLANE / 2 }, host: null,
      applying: false, hovered: null, held: false, settling: false, goal: null, goalTime: 70, moved: false, redraw: false, lastFrame: 0 };

    controls.addEventListener("start", () => { made.goal = null; made.held = true; made.settling = true; wake(); });
    controls.addEventListener("end", () => { made.held = false; });
    controls.addEventListener("change", () => {
      if (made.applying || made.host !== localHost || !localHost) return;
      made.moved = true;
      wake();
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
    // Sharp on the glass, never more: a tablet shrinks the page, and beyond about four million pixels each frame starts to lag.
    const sharp = (window.devicePixelRatio || 1) * Math.min(window.visualViewport?.scale || 1, 1);
    view.renderer.setPixelRatio(Math.max(1, Math.min(sharp, 2, Math.sqrt(4e6 / (width * height)))));
    view.renderer.setSize(width, height, false);
    view.eye.aspect = width / height;
    view.eye.updateProjectionMatrix();
  }

  function place() {
    const { eye, controls } = view;
    view.applying = true;
    controls.enableDamping = false;
    controls.update();                                // spends any glide left over, so that it cannot nudge the new viewpoint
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
    controls.enableDamping = true;
    eye.updateMatrixWorld();
    view.applying = false;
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
      camera.x = clampTo(view.controls.target.x, view.extent.halfX);
      camera.z = clampTo(view.controls.target.z, view.extent.halfZ);
      localHost.setAttribute("data-camera", cameraText());
      view.redraw = true;
    }
    view.moved = false;
    if (view.redraw) {
      view.redraw = false;
      view.renderer.render(view.scene, view.eye);
    }
    if (view.goal || view.settling) requestAnimationFrame(frame);
    else { looping = false; view.lastFrame = 0; }
  }

  const ringsOf = (geometry) => (geometry.type === "Polygon" ? [geometry.coordinates] : geometry.type === "MultiPolygon" ? geometry.coordinates : []);

  // The whole state is three shared buffers (tops, walls, outlines), so a frame is three draw calls however many counties there are; each county knows its stretch of each.
  // One county per step, so the model can be made ahead of the first click without holding up the page.
  function* pillarSteps(fips, features) {
    const { THREE, scene, pillars } = view;
    for (const object of view.model ? [view.model.top, view.model.side, view.model.line] : []) {
      scene.remove(object);
      object.geometry.dispose();
      object.material.dispose();
    }
    view.model = null;
    view.hovered = null;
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
    const tops = [], walls = [], normals = [], lines = [];                // flat x, y, z lists, one unit high
    const made = [];
    for (const [index, feature] of features.entries()) {
      const county = { color: "#d9d9d9", selected: 0, height: FLAT_HEIGHT, minX: Infinity, minZ: Infinity, maxX: -Infinity, maxZ: -Infinity,
        top: [tops.length / 3, 0], wall: [walls.length / 3, 0], line: [lines.length / 3, 0] };
      for (const polygon of projected[index]) {
        const rings = polygon.map((ring) => ring.map(([x, y]) => new THREE.Vector2((x - cx) * scale, -(y - cy) * scale)));
        if (rings[0].length < 3) continue;
        const shape = new THREE.Shape(rings[0]);
        for (const hole of rings.slice(1)) shape.holes.push(new THREE.Path(hole));
        const solid = new THREE.ExtrudeGeometry(shape, { depth: 1, bevelEnabled: false });
        solid.rotateX(-Math.PI / 2);                  // the county outline lies on the ground, the extrusion points up
        const at = solid.attributes.position.array, normal = solid.attributes.normal.array;
        for (const group of solid.groups) {
          for (let v = group.start; v < group.start + group.count; v += 3) {
            const triangle = at.subarray(v * 3, v * 3 + 9);
            if (group.materialIndex === 0) {          // the two caps: only the upper one is ever seen
              if (triangle[1] > 0.5 && triangle[4] > 0.5 && triangle[7] > 0.5) tops.push(...triangle);
            } else {
              walls.push(...triangle);
              normals.push(...normal.subarray(v * 3, v * 3 + 9));
            }
          }
        }
        solid.dispose();
        for (const ring of rings) {
          ring.forEach((a, i) => {
            const b = ring[(i + 1) % ring.length];
            lines.push(a.x, 1, -a.y, b.x, 1, -b.y);
            county.minX = Math.min(county.minX, a.x); county.maxX = Math.max(county.maxX, a.x);
            county.minZ = Math.min(county.minZ, -a.y); county.maxZ = Math.max(county.maxZ, -a.y);
          });
        }
      }
      county.top[1] = tops.length / 3 - county.top[0];
      county.wall[1] = walls.length / 3 - county.wall[0];
      county.line[1] = lines.length / 3 - county.line[0];
      made.push([String(feature.properties.fips), county]);
      yield;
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
      top: new THREE.Mesh(buffer(tops, 3), new THREE.MeshBasicMaterial({ vertexColors: true, toneMapped: false })),
      side: new THREE.Mesh(wallGeometry, new THREE.MeshLambertMaterial({ vertexColors: true, toneMapped: false })),
      line: new THREE.LineSegments(buffer(lines, 4), new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, toneMapped: false })),
      wallUp: Uint8Array.from({ length: walls.length / 3 }, (_, v) => (walls[v * 3 + 1] > 0.5 ? 1 : 0)),       // which wall corners are at the top
    };
    for (const object of [model.top, model.side, model.line]) {
      object.frustumCulled = false;                   // heights change after the fact
      scene.add(object);
    }
    view.model = model;
    for (const [id, county] of made) {
      pillars.set(id, county);
      raise(county, FLAT_HEIGHT);
      tint(county, false);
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

  const each = ([start, count], task) => { for (let v = start; v < start + count; v += 1) task(v); };

  function raise(county, height) {
    const { top, side, line, wallUp } = view.model;
    county.height = height;
    const tops = top.geometry.attributes.position, walls = side.geometry.attributes.position, lines = line.geometry.attributes.position;
    each(county.top, (v) => tops.setY(v, height));
    each(county.wall, (v) => walls.setY(v, wallUp[v] ? height : 0));
    each(county.line, (v) => lines.setY(v, height + 0.35));
    tops.needsUpdate = walls.needsUpdate = lines.needsUpdate = true;
  }

  function tint(county, hovered) {
    const { top, side, line } = view.model;
    const color = new view.THREE.Color().setStyle(county.color);
    if (hovered) color.lerp(new view.THREE.Color(0xffffff), 0.28);
    const edge = new view.THREE.Color(county.selected ? 0xffc400 : 0xffffff);
    const opacity = county.selected ? 1 : 0.75;
    const tops = top.geometry.attributes.color, walls = side.geometry.attributes.color, lines = line.geometry.attributes.color;
    each(county.top, (v) => tops.setXYZ(v, color.r, color.g, color.b));
    each(county.wall, (v) => walls.setXYZ(v, color.r, color.g, color.b));
    each(county.line, (v) => lines.setXYZW(v, edge.r, edge.g, edge.b, opacity));
    tops.needsUpdate = walls.needsUpdate = lines.needsUpdate = true;
  }

  function applyScene(description) {
    for (const [fips, [color, height, selected]] of Object.entries(description.counties)) {
      const county = view.pillars.get(fips);
      if (!county) continue;
      county.color = String(color);
      county.selected = selected;
      raise(county, Math.max(1, Number(height) || 1));
      tint(county, view.hovered === fips);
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
      if (host !== localHost) { Object.assign(camera, parseCamera(host.getAttribute("data-camera"))); view.goal = null; }
      const text = host.getAttribute("data-scene");
      if (view.sceneText !== text) { applyScene(description); view.sceneText = text; }
      place();
      paint();
    } catch (error) {
      console.error("3D population map failed", error);
      const host = currentHost();
      const note = host?.querySelector(".population3d-note");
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

  // The nearest county under the pointer. Only counties whose surrounding box the line of sight crosses are examined, so this stays quick on every pointer move.
  function countyAt(made, event) {
    if (!made.model) return null;
    const { THREE } = made;
    const ray = rayFrom(made, event);
    const box = new THREE.Box3(), a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3(), hit = new THREE.Vector3();
    let found = null, nearest = Infinity;
    for (const [fips, county] of made.pillars) {
      box.min.set(county.minX, 0, county.minZ);
      box.max.set(county.maxX, county.height, county.maxZ);
      if (!ray.intersectsBox(box)) continue;
      for (const [mesh, [start, count]] of [[made.model.top, county.top], [made.model.side, county.wall]]) {
        const at = mesh.geometry.attributes.position;
        for (let v = start; v < start + count; v += 3) {
          if (!ray.intersectTriangle(a.fromBufferAttribute(at, v), b.fromBufferAttribute(at, v + 1), c.fromBufferAttribute(at, v + 2), false, hit)) continue;
          const distance = hit.distanceToSquared(ray.origin);
          if (distance < nearest) { nearest = distance; found = fips; }
        }
      }
    }
    return found;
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

  // The same card as on the flat map. Its contents are rebuilt only when the county changes; otherwise it just follows the pointer.
  let cardFor = null;
  let cardSize = [0, 0];
  let tapCard = false;
  function showCard(fips, pageX, pageY) {
    const props = propsByFips.get(fips);
    hoveredCountyFips = props ? fips : null;
    if (!props) { hideCard(); return; }
    if (cardFor !== fips || tooltip.style.display === "none") {
      tooltip.style.left = `${scrollX}px`;            // measured with room around it, or a card near the right edge reads narrower than it is
      tooltip.style.top = `${scrollY}px`;
      tooltip.style.display = "block";
      tooltip.innerHTML = countyTooltipHtml(props);
      cardSize = [tooltip.offsetWidth, tooltip.offsetHeight];
      cardFor = fips;
    }
    const fit = (at, scrolled, room, size) => Math.max(scrolled + 8, Math.min(at + 12, scrolled + room - size - 8));       // always wholly on screen
    tooltip.style.left = `${fit(pageX, scrollX, innerWidth, cardSize[0])}px`;
    tooltip.style.top = `${fit(pageY, scrollY, innerHeight, cardSize[1])}px`;
  }

  function hideCard() {
    cardFor = null;
    tapCard = false;
    tooltip.style.display = "none";
  }

  function wirePointer(made) {
    const canvas = made.renderer.domElement;
    let down = null;
    let waiting = null;                               // the newest hover position, looked at once per frame however fast a mouse or pen reports
    canvas.addEventListener("pointerdown", (event) => {
      down = event.isPrimary ? { x: event.clientX, y: event.clientY, button: event.button } : null;
      waiting = null;
      hideCard();
    });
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
      if (event.pointerType !== "touch") return;
      // A finger cannot hover: as on the flat map, a tap also brings up the card. After the browser's own end-of-touch events, which would dismiss it.
      const { clientX, clientY, pageX, pageY } = event;
      setTimeout(() => {
        canvas.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, view: window, clientX, clientY }));      // places the card on a broadcast display
        showCard(fips, pageX, pageY);
        tapCard = true;
        hover(made, fips);
      }, 30);
    });
    canvas.addEventListener("pointermove", (event) => {
      if (event.pointerType === "touch" || event.buttons) { if (event.buttons) { waiting = null; hideCard(); } return; }
      const first = !waiting;
      waiting = { clientX: event.clientX, clientY: event.clientY, pageX: event.pageX, pageY: event.pageY };
      if (!first) return;
      requestAnimationFrame(() => {
        const at = waiting;
        waiting = null;
        if (!at || !canvas.isConnected) return;
        const fips = countyAt(made, at);
        hover(made, fips);
        showCard(fips, at.pageX, at.pageY);
      });
    });
    canvas.addEventListener("pointerleave", (event) => {
      if (event.pointerType === "touch") return;
      waiting = null;
      hover(made, null);
      hoveredCountyFips = null;
      hideCard();
    });
    document.addEventListener("pointerdown", (event) => { if (tapCard && event.target !== canvas) { hideCard(); hover(made, null); } }, true);
    canvas.addEventListener("dblclick", (event) => event.stopPropagation());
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
      const point = ray.at((40 - ray.origin.y) / ray.direction.y, new view.THREE.Vector3());
      const share = zoom / from.zoom;
      goal.x = clampTo(point.x + (from.x - point.x) * share, view.extent.halfX);
      goal.z = clampTo(point.z + (from.z - point.z) * share, view.extent.halfZ);
    }
    hideCard();
    glideTo(goal, 70);
  }

  // ---------- the map's own zoom buttons ----------

  function zoomBy(factor) {
    if (!localHost || !view) return false;
    const from = view.goal || camera;
    glideTo({ ...from, zoom: clampZoom(from.zoom / factor) }, 70);
    return true;
  }

  function reset() {
    if (!localHost || !view) return false;
    glideTo({ ...HOME }, 90);
    return true;
  }

  // ---------- keeping up with the page ----------

  // Once the button is offered, get ready for the first click while the page is idle: fetch three.js, make the pillars a few counties at a time and draw them once unseen.
  // A broadcast display does the same, or it would start only after the controller's click.
  const later = (task) => (window.requestIdleCallback ? requestIdleCallback(task, { timeout: 1500 }) : setTimeout(task, 200));

  let warmed = false;
  function warm() {
    if (warmed || !layout()?.classList.contains("has-population3d")) return;
    const own = eligible();
    const fips = own ? currentStateFips : STATES.size === 1 ? [...STATES][0] : null;       // a display cannot tell which state while only one is offered
    if (own && !shapes.has(fips)) return;                                                  // the page's own shapes arrive with its map
    warmed = true;
    if (own) ensureVoterRegForCartogram(fips);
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
      if (mapType === "POPULATION3D" && !(mode === "state" && STATES.has(currentStateFips))) {
        mapType = "GEOGRAPHIC";
        document.querySelectorAll("#map-type-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.mapType === "GEOGRAPHIC"));
      }
      wanted = mapType === "POPULATION3D" && eligible();
    } catch (_) { /* the page's own scripts are not ready */ }
    if (!localHost) return;
    if (!wanted) { hide(); return; }
    if (looping) return;                              // not while the model is moving: this reads every county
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

  window.Population3D = { sync, zoomBy, reset, eligible, get active() { return Boolean(localHost); } };
  start();
})();
