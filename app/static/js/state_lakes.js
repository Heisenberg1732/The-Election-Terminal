// The very big lakes on the U.S. state maps, the only water they show (owner, 2026-12-23: Lake Okeechobee's size or larger -- Great Salt Lake, Lake Pontchartrain, Lake Okeechobee).
//
// The Census county boundaries run across these lakes, so a county map used to paint them in a party colour. The county shapes are now cut to land (app/geo/land_only.py); this draws the lake's own
// outline (ingestion/build_state_lakes.py, the Census Area Hydrography) in the colour of the map's water (.country-path-lake, the same class the world map's lakes use) over whatever the state view
// has painted, with the same projection, so it zooms and pans with the map. It takes no clicks (a click on the water reaches the area below it) and its paths carry no geometry, so the 3D
// Population Map does not raise them as areas.
//
// map_app.js owns the layer and calls draw() from every state-level renderer; follow() keeps the layer's display and opacity equal to the county layer's, so it is never left on screen after a
// state view is left or while one fades.
(function (root) {
  "use strict";

  const LAKES_URL = "/static/data/state_lakes.geojson";
  let lakes = null;
  let request = null;
  let generation = 0;

  function load() {
    if (lakes) return Promise.resolve(lakes);
    if (!request) {
      request = fetch(LAKES_URL)
        .then((r) => {
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          return r.json();
        })
        .then((collection) => (lakes = (collection.features || []).filter((feature) => feature.geometry)))
        .catch(() => [])
        .finally(() => { request = null; });
    }
    return request;
  }

  function paint(layer, lakes, projection) {
    const path = root.d3.geoPath(projection);
    const shapes = lakes.map((feature) => ({ lake: feature.properties.name, shape: path(feature) })).filter((item) => item.shape);
    const selection = root.d3.select(layer).selectAll("path").data(shapes, (item) => item.lake);
    selection.exit().remove();
    selection.enter().append("path").attr("class", "country-path-lake state-lake").merge(selection).attr("d", (item) => item.shape);
  }

  // Draws the lakes of one state (none for most) into `layer` with the projection the state view is drawn with.
  function draw(layer, projection, fips) {
    if (!layer || !projection || !root.d3) return;
    const mine = ++generation;
    const state = String(fips == null ? "" : fips);
    const own = (all) => all.filter((feature) => feature.properties.state_fips === state);
    if (lakes) {
      paint(layer, own(lakes), projection);
      return;
    }
    root.d3.select(layer).selectAll("path").remove();      // another state's lake must not wait on screen for the file
    load().then((all) => {
      if (mine === generation) paint(layer, own(all), projection);
    });
  }

  function clear(layer) {
    generation += 1;
    if (layer && root.d3) root.d3.select(layer).selectAll("path").remove();
  }

  // The lake layer shows exactly when, and exactly as faded as, the county layer.
  function follow(countyLayer, layer) {
    if (!countyLayer || !layer || typeof MutationObserver === "undefined") return;
    const sync = () => {
      const hidden = countyLayer.style.display === "none";
      if (layer.style.display !== (hidden ? "none" : "")) layer.style.display = hidden ? "none" : "";
      const opacity = countyLayer.getAttribute("opacity");
      if (opacity == null) layer.removeAttribute("opacity");
      else if (layer.getAttribute("opacity") !== opacity) layer.setAttribute("opacity", opacity);
    };
    new MutationObserver(sync).observe(countyLayer, { attributes: true, attributeFilter: ["style", "opacity"] });
    sync();
  }

  root.StateLakes = { draw, clear, follow, load };
})(typeof window !== "undefined" ? window : globalThis);
