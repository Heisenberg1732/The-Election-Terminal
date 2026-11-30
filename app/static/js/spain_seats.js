// Spain: one dot per seat over every constituency, in the party's colour, so the split of each multi-member constituency can be read straight off the map (Congress and Senate).
// The seats are the count's own (the same figures as the constituency's hover and card), grouped by party, largest first; a seat not yet allocated is a hollow dot. The dots are part of the map:
// they pan and zoom with it, and never take a hover or click from the shape underneath. Blocks that would overlap are nudged apart, with a thin line back to a constituency they leave.
// Zooming in enlarges the constituencies much faster than the dots, so the shape underneath comes into view. A crowded constituency -- many seats (Madrid, Barcelona) or small and packed
// together (the Basque provinces) -- also shrinks its dots as soon as the zoom starts, keeping its name readable.
// Loaded after map_app.js, whose Spain layer and helpers it uses.

// The last drawing of the main map, so a live refresh can redraw the dots on it.
let spainSeatMap = null;                 // { features, path, width, height, left, right, d }
const SPAIN_SEAT_ZOOM_GROWTH = 0.25;     // a dot's size on screen grows as zoom ^ this, while the map grows as the zoom itself
const SPAIN_SEAT_READABLE_PX = 7;        // dots that start smaller than this (a small screen) first grow with the map until they reach it
const SPAIN_SEAT_CROWDED_SHARE = 0.3;    // a block filling more than this of its constituency's width x height is crowded
const SPAIN_SEAT_CROWDED_SHRINK = 0.65;  // ... and its dots are this much of the others' once zoomed, but never under SPAIN_SEAT_CROWDED_PX
const SPAIN_SEAT_CROWDED_PX = 5.5;
const SPAIN_SEAT_NAME_PX = 8;            // a crowded constituency's name stays at least this tall when zoomed

// Room on the left of the map for the drawing tools, so no constituency (or its dots) sits under them. On a phone or tablet the tools are beside the map and none is needed.
function spainMapLeft(pad) {
  const panel = document.getElementById("map-tools-panel")?.getBoundingClientRect();
  const map = (document.getElementById("map") || mapEl).getBoundingClientRect();
  return panel?.width && panel.left >= map.left && panel.right < map.left + map.width / 2 ? Math.max(pad, panel.right - map.left + 8) : pad;
}

// Room on the right for the inset boxes, while they are on the map (on a phone or tablet they are in the left sidebar).
function spainMapRight(pad) {
  return document.getElementById("spain-overseas-panel")?.closest("#map") ? Math.max(pad, 170) : pad;
}

// One entry per seat, in drawing order: the party's colour, or null for a seat the count has not allocated.
function spainSeatColours(props, senate) {
  const block = spainResultBlock(props.id, senate);
  if (!spainHasReturns(block)) return [];
  const seats = [];
  [...(block.parties || [])].filter((row) => row.seats > 0).sort((a, b) => b.seats - a.seats || b.votes - a.votes).forEach((row) => {
    const colour = spainPartyPresentation(row).color || NO_RESULT_COLOR;
    for (let i = 0; i < row.seats; i++) seats.push(colour);
  });
  const total = senate ? props.seats : block.seatMagnitude;
  while (total && seats.length < total) seats.push(null);
  return seats;
}

// Where each of `count` dots of diameter `d` goes, around (0, 0): rows a little wider than they are tall, each row centred.
function spainSeatGrid(count, d) {
  const columns = count <= 3 ? count : count === 4 ? 2 : Math.ceil(Math.sqrt(count * 1.7));
  const rows = Math.ceil(count / columns);
  const step = d * 1.12;
  const points = [];
  for (let i = 0; i < count; i++) {
    const row = Math.floor(i / columns);
    const inRow = row === rows - 1 ? count - row * columns : columns;
    points.push([(i - row * columns - (inRow - 1) / 2) * step, (row - (rows - 1) / 2) * step]);
  }
  return { points, width: columns * step, height: rows * step };
}

function spainDrawDots(selection, colours, points, d) {
  selection.selectAll("circle").data(colours.map((colour, i) => ({ colour, at: points[i] }))).join("circle")
    .attr("class", (s) => (s.colour ? "spain-seat-dot" : "spain-seat-dot spain-seat-open"))
    .attr("cx", (s) => s.at[0]).attr("cy", (s) => s.at[1]).attr("r", d / 2).attr("fill", (s) => s.colour || "#fff");
}

// Pushes overlapping blocks apart while each is drawn back towards its own constituency.
function spainSeparateBlocks(blocks, bounds) {
  const gap = 1.5;
  for (let round = 0; round < 260; round++) {
    const spring = round < 200 ? 0.025 : 0;
    for (const b of blocks) {
      b.x += (b.ax - b.x) * spring;
      b.y += (b.ay - b.y) * spring;
    }
    for (let i = 0; i < blocks.length; i++) {
      for (let j = i + 1; j < blocks.length; j++) {
        const a = blocks[i], b = blocks[j];
        const overX = (a.w + b.w) / 2 + gap - Math.abs(a.x - b.x);
        const overY = (a.h + b.h) / 2 + gap - Math.abs(a.y - b.y);
        if (overX <= 0 || overY <= 0) continue;
        const share = b.w * b.h / (a.w * a.h + b.w * b.h);             // the smaller block gives way more
        if (overX < overY) {
          const way = a.x <= b.x ? -1 : 1;
          a.x += way * overX * share;
          b.x -= way * overX * (1 - share);
        } else {
          const way = a.y <= b.y ? -1 : 1;
          a.y += way * overY * share;
          b.y -= way * overY * (1 - share);
        }
      }
    }
    for (const b of blocks) {
      b.x = Math.max(bounds.left + b.w / 2, Math.min(bounds.right - b.w / 2, b.x));
      b.y = Math.max(bounds.top + b.h / 2, Math.min(bounds.bottom - b.h / 2, b.y));
    }
  }
}

// A constituency's largest piece, and its middle (an island group's own middle can be open sea).
function spainSeatPiece(feature, path) {
  const geometry = feature.geometry;
  if (geometry.type !== "MultiPolygon") return feature;
  const pieces = geometry.coordinates.map((coordinates) => ({ type: "Feature", geometry: { type: "Polygon", coordinates } }));
  return pieces.reduce((best, piece) => (path.area(piece) > path.area(best) ? piece : best));
}
function spainSeatAnchor(feature, path) {
  return path.centroid(spainSeatPiece(feature, path));
}

// A block's size at zoom `k`, as a share of its size on the map as drawn (1 = growing with the map).
function spainSeatScale(k, d, crowded) {
  if (k <= 1) return 1;
  let dot = Math.min(d * k, Math.max(d * k ** SPAIN_SEAT_ZOOM_GROWTH, SPAIN_SEAT_READABLE_PX));            // a dot's size on screen
  if (crowded) {
    const small = Math.min(d * k, Math.max(dot * SPAIN_SEAT_CROWDED_SHRINK, SPAIN_SEAT_CROWDED_PX));
    dot += (small - dot) * Math.min(1, (k - 1) / 0.5);                                                  // eased in over the first half step of zoom
  }
  return dot / (d * k);
}

// Sizes the blocks for the zoom (called as the map zooms). A block that was nudged off its constituency draws back towards it as it shrinks.
function placeSpainSeatDots(k) {
  if (!spainSeatMap?.d) return;
  const font = spainSeatMap.d * 1.18;
  spainLayer.selectAll("g.spain-seat-block").each(function (b) {
    const scale = spainSeatScale(k, spainSeatMap.d, b.crowded);
    const x = b.ax + (b.x - b.ax) * scale, y = b.ay + (b.y - b.ay) * scale;
    const g = d3.select(this);
    g.select("text.spain-seat-name").style("font-size", `${b.crowded && k > 1 ? Math.max(font, SPAIN_SEAT_NAME_PX / (scale * k)) : font}px`);
    g.select("line.spain-seat-leader").attr("x2", x).attr("y2", y);
    g.select("g.spain-seat-body").attr("transform", `translate(${x},${y}) scale(${scale})`);
  });
}

function clearSpainSeatDots() {
  spainSeatMap = null;
  spainLayer.selectAll("g.spain-seat-layer").remove();
}

// The dots and names on the main map. Called by the Congress and Senate renderers with what they just drew.
function drawSpainSeatDots(features, path, width, height, left, right) {
  const senate = spainOffice === "SENATE";
  const d = Math.max(2, Math.min(11, Math.min(right - left, height * 1.25) * 0.0112));          // (on a small map: zoom in to read them)
  spainSeatMap = { features, path, width, height, left, right, d };
  const named = right - left > 380;                // a phone has no room for the names
  const font = d * 1.18;
  const blocks = features.map((feature) => {
    const colours = spainSeatColours(feature.properties, senate);
    if (!colours.length) return null;
    const grid = spainSeatGrid(colours.length, d);
    const name = named ? feature.properties.name : "";
    const [ax, ay] = spainSeatAnchor(feature, path);
    const labelHeight = name ? font * 1.15 : 0;
    const [[x0, y0], [x1, y1]] = path.bounds(spainSeatPiece(feature, path));
    const w = Math.max(grid.width, name.length * font * 0.62), h = grid.height + labelHeight;
    const crowded = w * h > SPAIN_SEAT_CROWDED_SHARE * (x1 - x0) * (y1 - y0);
    return { id: feature.id, feature, colours, grid, name, labelHeight, crowded, ax, ay, x: ax, y: ay, w, h };
  }).filter(Boolean);
  spainSeparateBlocks(blocks, { left: left > 40 ? left - 8 : 4, top: 4, right, bottom: height - 4 });
  const layer = spainLayer.selectAll("g.spain-seat-layer").data([0]).join("g").attr("class", "spain-seat-layer");
  layer.raise();
  const groups = layer.selectAll("g.spain-seat-block").data(blocks, (b) => b.id).join((enter) => {
    const g = enter.append("g").attr("class", "spain-seat-block");
    g.append("line").attr("class", "spain-seat-leader");
    const body = g.append("g").attr("class", "spain-seat-body");
    body.append("text").attr("class", "spain-seat-name");
    body.append("g").attr("class", "spain-seat-grid");
    return g;
  });
  groups.each(function (b) {
    const g = d3.select(this);
    // A line only where the block no longer sits on its constituency's middle.
    const moved = Math.abs(b.x - b.ax) > b.w / 2 + d || Math.abs(b.y - b.ay) > b.h / 2 + d;
    g.select("line.spain-seat-leader").style("display", moved ? null : "none").attr("x1", b.ax).attr("y1", b.ay);
    const body = g.select("g.spain-seat-body");
    body.select("text.spain-seat-name").style("display", b.name ? null : "none").attr("y", -b.h / 2 + font * 0.85).text(b.name);
    const grid = body.select("g.spain-seat-grid").attr("transform", `translate(0,${b.labelHeight / 2})`);
    spainDrawDots(grid, b.colours, b.grid.points, d);
  });
  placeSpainSeatDots(d3.zoomTransform(svg.node()).k);
}

// The inset boxes (Ceuta, Melilla and the two Canary Islands provinces; in the Senate, one constituency per island). Each shape carries its own seats.
function drawSpainInsetSeatDots(svgSel, features, path) {
  svgSel.node().spainSeatShapes = { features, path };            // for the next live refresh
  svgSel.selectAll("g.spain-seat-layer").remove();
  const layer = svgSel.append("g").attr("class", "spain-seat-layer");
  const senate = spainOffice === "SENATE";
  for (const feature of features) {
    const colours = spainSeatColours(feature.properties, senate);
    if (!colours.length) continue;
    const d = features.length > 1 ? 6 : 7.5;
    const grid = spainSeatGrid(colours.length, d);
    const [x, y] = spainSeatAnchor(feature, path);
    const at = (value, size, room) => Math.max(size / 2 + 1, Math.min(room - size / 2 - 1, value));
    spainDrawDots(layer.append("g").attr("transform", `translate(${at(x, grid.width, 110)},${at(y, grid.height, 70)})`), colours, grid.points, d);
  }
}

// A live refresh: new figures on the same map, in the main map and the inset boxes.
function repaintSpainSeatDots(insetIds) {
  if (activeCountryMap !== "spain" || !spainSeatMap) return;
  const { features, path, width, height, left, right } = spainSeatMap;
  drawSpainSeatDots(features, path, width, height, left, right);
  for (const id of insetIds) {
    const node = document.getElementById(id);
    if (node?.spainSeatShapes) drawSpainInsetSeatDots(d3.select(node), node.spainSeatShapes.features, node.spainSeatShapes.path);
  }
}
