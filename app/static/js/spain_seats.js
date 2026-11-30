// Spain: one dot per seat over every constituency, in the party's colour, so the split of each multi-member constituency can be read straight off the map (Congress and Senate).
// The seats are the count's own (the same figures as the constituency's hover and card), grouped by party, largest first; a seat not yet allocated is a hollow dot. The dots are part of the map:
// they pan and zoom with it, and never take a hover or click from the shape underneath. On the full map, blocks that would overlap are nudged apart, with a thin line back to their constituency.
// Zooming in, the dots grow more slowly than the map until the "clear point": the zoom at which every block fits inside its own constituency, touching no border -- its own or a neighbour's.
// From there on the dots stop shrinking and grow with the map, so they stay readable and the borders stay clear. A tiny island that needs far more zoom than the rest reaches its own point later.
// Loaded after map_app.js, whose Spain layer and helpers it uses.

// The last drawing of the main map, so a live refresh can redraw the dots on it.
let spainSeatMap = null;                 // { features, path, width, height, left, right, d, common }
const SPAIN_SEAT_ZOOM_GROWTH = 0.25;     // until its clear point a dot's size on screen grows as zoom ^ this, while the map grows as the zoom itself
const SPAIN_SEAT_READABLE_PX = 7;        // dots that start smaller than this (a small screen) first grow with the map until they reach it
const SPAIN_SEAT_OUTLIER = 0.45;         // a constituency that only fits below this share of the drawn size does not set the clear point for all the others
const spainSeatFitCache = new Map();     // what fits where, per constituency and map size (working it out again on every live refresh would stall the page)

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

// Rows a little wider than they are tall.
function spainSeatColumns(count) {
  return count <= 3 ? count : count === 4 ? 2 : Math.ceil(Math.sqrt(count * 1.7));
}

// Where each of `count` dots of diameter `d` goes, around (0, 0), each row centred.
function spainSeatGrid(count, d, columns = spainSeatColumns(count)) {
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

// A constituency's largest piece (an island group's own middle can be open sea). Found once per shape: which piece is largest does not change with the map's size.
const spainSeatPieces = new WeakMap();
function spainSeatPiece(feature, path) {
  const geometry = feature.geometry;
  if (geometry.type !== "MultiPolygon") return feature;
  if (!spainSeatPieces.has(feature)) {
    const pieces = geometry.coordinates.map((coordinates) => ({ type: "Feature", geometry: { type: "Polygon", coordinates } }));
    const areas = pieces.map((piece) => path.area(piece));
    spainSeatPieces.set(feature, pieces[areas.indexOf(Math.max(...areas))]);
  }
  return spainSeatPieces.get(feature);
}

// How far each point of a shape is from its border (0 outside it), sampled on a fine grid. `spots` are the places inside where a block could be centred.
function spainSeatField(shape, path) {
  const [[x0, y0], [x1, y1]] = path.bounds(shape);
  const res = Math.min(8, 240 / Math.max(x1 - x0, y1 - y0, 1));
  const w = Math.ceil((x1 - x0) * res) + 4, h = Math.ceil((y1 - y0) * res) + 4;
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.setTransform(res, 0, 0, res, 2 - x0 * res, 2 - y0 * res);
  context.fill(new Path2D(path(shape)), "evenodd");
  const pixels = context.getImageData(0, 0, w, h).data;
  const far = new Float32Array(w * h);
  for (let i = 0; i < far.length; i++) far[i] = pixels[i * 4 + 3] > 127 ? 1e6 : 0;
  // Two sweeps give every inside cell its distance to the nearest outside one.
  for (let y = 1; y < h - 1; y++) {
    for (let x = 1; x < w - 1; x++) {
      const i = y * w + x;
      if (far[i]) far[i] = Math.min(far[i], far[i - 1] + 1, far[i - w] + 1, far[i - w - 1] + 1.414, far[i - w + 1] + 1.414);
    }
  }
  for (let y = h - 2; y > 0; y--) {
    for (let x = w - 2; x > 0; x--) {
      const i = y * w + x;
      if (far[i]) far[i] = Math.min(far[i], far[i + 1] + 1, far[i + w] + 1, far[i + w + 1] + 1.414, far[i + w - 1] + 1.414);
    }
  }
  const clear = (x, y) => {
    const i = Math.floor((x - x0) * res + 2), j = Math.floor((y - y0) * res + 2);
    return i < 0 || j < 0 || i >= w || j >= h ? 0 : far[j * w + i] / res;
  };
  const spots = [];
  const every = Math.max(1, Math.floor(Math.max(w, h) / 70));
  for (let j = 1; j < h - 1; j += every) {
    for (let i = 1; i < w - 1; i += every) {
      if (far[j * w + i]) spots.push([x0 + (i - 1.5) / res, y0 + (j - 1.5) / res, far[j * w + i] / res]);
    }
  }
  spots.sort((a, b) => b[2] - a[2]);
  return { clear, spots, res };
}

// Whether every dot of a block, shrunk to `scale` and centred at (x, y), lies inside the shape with its outline and a hair of space to spare.
function spainSeatFits(field, grid, d, scale, x, y) {
  const need = d * 0.62 * scale + 0.8 / field.res;
  return grid.points.every(([px, py]) => field.clear(x + px * scale, y + py * scale) >= need);
}

// The largest scale (1 = as drawn on the full map) at which a block fits inside its shape, over the row layouts a block of that many seats can take.
function spainSeatBestFit(field, count, d) {
  const usual = spainSeatColumns(count);
  const layouts = [usual];
  for (let c = Math.max(1, Math.ceil(Math.sqrt(count * 0.7))); c <= Math.min(count, Math.ceil(Math.sqrt(count * 2.8))); c++) if (c !== usual) layouts.push(c);
  let best = null;
  for (const columns of layouts) {
    const grid = spainSeatGrid(count, d, columns);
    const fitsAt = (scale) => field.spots.some(([x, y, room]) => room >= d * 0.62 * scale && spainSeatFits(field, grid, d, scale, x, y));
    if (fitsAt(1)) return { scale: 1, grid };
    if (best && !fitsAt(best.scale + 0.01)) continue;                 // this layout cannot do better
    let low = best ? best.scale : 0, high = 1;
    for (let i = 0; i < 11; i++) {
      const middle = (low + high) / 2;
      if (fitsAt(middle)) low = middle;
      else high = middle;
    }
    if (!best || low > best.scale) best = { scale: low, grid };
  }
  return { scale: Math.max(best.scale, 0.05), grid: best.grid };
}

function spainSeatFit(key, shape, path, count, d) {
  let fit = spainSeatFitCache.get(key);
  if (!fit) {
    if (spainSeatFitCache.size > 600) spainSeatFitCache.clear();
    const field = spainSeatField(shape, path);
    fit = { field, ...spainSeatBestFit(field, count, d) };
    spainSeatFitCache.set(key, fit);
  }
  return fit;
}

// Whether a block's name, above its dots, stays inside the borders too.
function spainSeatNameFits(block, scale, x, y) {
  if (!block.name) return true;
  const half = (block.nameWidth / 2) * scale, bottom = y - (block.grid.height / 2) * scale, tall = block.labelHeight * scale;
  for (let i = 0; i <= 4; i++) {
    const px = x - half + (half * i) / 2;
    if (!block.field.clear(px, bottom - tall * 0.8) || !block.field.clear(px, bottom - tall * 0.15)) return false;
  }
  return true;
}

// A block's clear point: the scale it stops shrinking at, the zoom that happens, and where inside its constituency it then sits (nearest its middle, with its name inside too where it can be).
function spainSeatSettle(block, d, common, middle) {
  block.freeze = Math.min(block.fit, common);
  block.clearZoom = spainSeatZoomFor(block.freeze, spainSeatMap.d);
  let best = null, lowest = Infinity;
  for (const [x, y] of block.field.spots) {
    const away = (x - middle[0]) ** 2 + (y - middle[1]) ** 2;
    if (away >= lowest || !spainSeatFits(block.field, block.grid, d, block.freeze, x, y)) continue;
    const cost = away + (spainSeatNameFits(block, block.freeze, x, y) ? 0 : 1e9);
    if (cost < lowest) {
      lowest = cost;
      best = [x, y];
    }
  }
  [block.sx, block.sy] = best || block.field.spots[0] || middle;
}

// Pushes overlapping blocks apart on the full map while each is drawn back towards its own constituency.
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

// A block's size at zoom `k` before its clear point, as a share of its size on the full map (1 = growing with the map).
function spainSeatScale(k, d) {
  if (k <= 1) return 1;
  return Math.min(d * k, Math.max(d * k ** SPAIN_SEAT_ZOOM_GROWTH, SPAIN_SEAT_READABLE_PX)) / (d * k);
}
// The zoom at which that rule has brought a block down to `scale`.
function spainSeatZoomFor(scale, d) {
  if (scale >= 1) return 1;
  let low = 1, high = 64;
  for (let i = 0; i < 30; i++) {
    const middle = (low + high) / 2;
    if (spainSeatScale(middle, d) > scale) low = middle;
    else high = middle;
  }
  return high;
}
// A block at zoom `k`: its scale (never below the one it fits at) and the middle of its dots, on the way from its full-map place to its fitted one.
function spainSeatAt(block, k) {
  const scale = Math.max(spainSeatScale(k, spainSeatMap.d), block.freeze);
  const t = block.clearZoom <= 1.001 ? 1 : Math.max(0, Math.min(1, (k - 1) / (block.clearZoom - 1)));
  const fromY = block.y + block.labelHeight / 2;
  return { scale, t, x: block.x + (block.sx - block.x) * t, y: fromY + (block.sy - fromY) * t };
}

// Sizes and places every block for the zoom (called as the map zooms), on the main map and in the inset boxes.
function placeSpainSeatDots(k) {
  if (!spainSeatMap) return;
  spainLayer.selectAll("g.spain-seat-block").each(function (b) {
    const at = spainSeatAt(b, k);
    const top = at.y - (b.labelHeight / 2) * at.scale;                 // the middle of the block, name included
    const g = d3.select(this);
    const moved = at.t < 1 && (Math.abs(at.x - b.sx) > b.w / 2 + spainSeatMap.d || Math.abs(top - b.sy) > b.h / 2 + spainSeatMap.d);
    g.select("line.spain-seat-leader").style("display", moved ? null : "none").attr("x1", b.sx).attr("y1", b.sy).attr("x2", at.x).attr("y2", top);
    g.select("g.spain-seat-body").attr("transform", `translate(${at.x},${top}) scale(${at.scale})`);
  });
  document.querySelectorAll("g.spain-seat-inset-block").forEach((node) => {
    const at = spainSeatAt(node.__data__, node.closest("#map") ? k : 1);             // (a box moved to the sidebar does not zoom)
    node.setAttribute("transform", `translate(${at.x},${at.y}) scale(${at.scale})`);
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
  spainSeatMap = { features, path, width, height, left, right, d, common: 1 };
  const named = right - left > 380;                // a phone has no room for the names
  const font = d * 1.18;
  const blocks = features.map((feature) => {
    const colours = spainSeatColours(feature.properties, senate);
    if (!colours.length) return null;
    const piece = spainSeatPiece(feature, path);
    const fit = spainSeatFit([senate, feature.id, colours.length, width, height, left, right].join(":"), piece, path, colours.length, d);
    const name = named ? feature.properties.name : "";
    const labelHeight = name ? font * 1.15 : 0, nameWidth = name.length * font * 0.62;
    return { id: feature.id, feature, colours, grid: fit.grid, field: fit.field, fit: fit.scale, name, labelHeight, nameWidth, middle: path.centroid(piece),
      w: Math.max(fit.grid.width, nameWidth), h: fit.grid.height + labelHeight };
  }).filter(Boolean);
  spainSeatMap.common = Math.min(1, ...blocks.filter((b) => b.fit >= SPAIN_SEAT_OUTLIER).map((b) => b.fit));
  for (const b of blocks) {
    spainSeatSettle(b, d, spainSeatMap.common, b.middle);
    b.ax = b.x = b.sx;
    b.ay = b.y = b.sy - b.labelHeight / 2;
  }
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
    const body = d3.select(this).select("g.spain-seat-body");
    body.select("text.spain-seat-name").style("display", b.name ? null : "none").style("font-size", `${font}px`).attr("y", -b.h / 2 + font * 0.85).text(b.name);
    const grid = body.select("g.spain-seat-grid").attr("transform", `translate(0,${b.labelHeight / 2})`);
    spainDrawDots(grid, b.colours, b.grid.points, d);
  });
  placeSpainSeatDots(d3.zoomTransform(svg.node()).k);
}

// The inset boxes (Ceuta, Melilla and the two Canary Islands provinces; in the Senate, one constituency per island). Each shape carries its own seats, under the same rule.
function drawSpainInsetSeatDots(svgSel, features, path) {
  svgSel.node().spainSeatShapes = { features, path };            // for the next live refresh
  svgSel.selectAll("g.spain-seat-layer").remove();
  if (!spainSeatMap) return;
  const layer = svgSel.append("g").attr("class", "spain-seat-layer");
  const senate = spainOffice === "SENATE";
  for (const feature of features) {
    const colours = spainSeatColours(feature.properties, senate);
    if (!colours.length) continue;
    const d = features.length > 1 ? 6 : 7.5;
    const piece = spainSeatPiece(feature, path);
    const fit = spainSeatFit(["inset", senate, feature.id, colours.length, features.length].join(":"), piece, path, colours.length, d);
    const block = { grid: fit.grid, field: fit.field, fit: fit.scale, name: "", labelHeight: 0 };
    const middle = path.centroid(piece);
    spainSeatSettle(block, d, spainSeatMap.common, middle);
    const within = (value, size, room) => Math.max(size / 2 + 1, Math.min(room - size / 2 - 1, value));
    block.x = within(middle[0], block.grid.width, 110);
    block.y = within(middle[1], block.grid.height, 70);
    const g = layer.append("g").attr("class", "spain-seat-inset-block").datum(block);
    spainDrawDots(g, colours, block.grid.points, d);
  }
  placeSpainSeatDots(d3.zoomTransform(svg.node()).k);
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
