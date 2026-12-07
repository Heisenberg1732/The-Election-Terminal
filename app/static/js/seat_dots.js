// Seat dots: on every parliamentary election map with multi-member constituencies, one dot per seat over each constituency, in the party's colour, so the split can be read straight off the map.
// A seat not (yet) allocated is a hollow dot, so an election still to come shows how many seats each constituency elects. The dots are part of the map: they pan and zoom with it and never
// take a hover or click from the shape underneath. No block ever covers another, at any zoom: one that would is set beside it, with a thin line back to its constituency (and in a tight
// cluster, without its name or a little smaller).
// Zooming in, the dots grow more slowly than the map until the "clear point": the zoom at which every block fits inside its own constituency, touching no border -- its own or a neighbour's.
// From there on the dots stop shrinking and grow with the map, so they stay readable and the borders stay clear. A tiny constituency with many seats (a capital city) needs far more zoom than
// the rest: its dots stay at the smallest readable size until they fit, so it reaches its own clear point as early as that allows.
//
// A map is covered by an entry in SEAT_DOT_MAPS below: which shapes are constituencies, and the seats of each. Nothing else needs to call this file: it watches the map and redraws when the
// shapes or their colours change. Loaded after map_app.js, whose layers, results and helpers it reads.

// ---- Spain's map leaves room beside it (used by its renderers in map_app.js) ----

// Room on the left of the map for the drawing tools, so no constituency (or its dots) sits under them.
function spainMapLeft(pad) {
  const panel = document.getElementById("map-tools-panel")?.getBoundingClientRect();
  const map = (document.getElementById("map") || mapEl).getBoundingClientRect();
  return panel?.width && panel.left >= map.left && panel.right < map.left + map.width / 2 ? Math.max(pad, panel.right - map.left + 8) : pad;
}
// Room on the right for the inset boxes, while they are on the map.
function spainMapRight(pad) {
  const panel = document.getElementById("spain-overseas-panel");
  if (!panel?.closest("#map")) return pad;
  const box = panel.getBoundingClientRect(), map = (document.getElementById("map") || mapEl).getBoundingClientRect();
  return Math.max(pad, box.width && box.left > map.left + map.width / 2 ? map.right - box.left + 8 : 170);      // measured when it can be: the boxes are smaller on a phone
}

const SeatDots = (() => {
  const ZOOM_GROWTH = 0.25;     // until its clear point a dot's size on screen grows as zoom ^ this, while the map grows as the zoom itself
  const READABLE_PX = 7;        // dots that start smaller than this (a small screen) first grow with the map until they reach it
  const OUTLIER = 0.45;         // a constituency that only fits below this share of the drawn size does not set the clear point for all the others (it is "tiny")
  const ZOOM_STEP = 1.08;       // blocks are laid out afresh every time the zoom grows by this much (and at every clear point)

  // ---------------- which maps, which shapes, which seats ----------------

  const selected = (name) => appLayout.classList.contains(name);
  const shapes = (root, selector) => (root ? [...root.querySelectorAll(selector)].filter((node) => node.getAttribute("d")) : []);
  const sum = (list) => list.reduce((total, [, count]) => total + count, 0);
  // [[colour, seats], ...] -> one colour per seat, largest party first; seats up to `total` that no party holds are null (hollow).
  function seatColours(parties, total = null) {
    const merged = new Map();
    for (const [colour, count] of parties) if (count > 0) merged.set(colour || NO_RESULT_COLOR, (merged.get(colour || NO_RESULT_COLOR) || 0) + count);
    const seats = [];
    [...merged].sort((a, b) => b[1] - a[1]).forEach(([colour, count]) => { for (let i = 0; i < count; i++) seats.push(colour); });
    while (total && seats.length < total) seats.push(null);
    return seats;
  }
  const empty = (count) => seatColours([], Number(count) || 0);
  // The constituencies on one layer: `read(data)` gives { colours, name } or null.
  function unitsOn(root, nodes, read) {
    return nodes.map((node) => {
      const info = node.__data__ ? read(node.__data__) : null;
      return info && info.colours.length ? { node, root, kind: "map", ...info } : null;
    }).filter(Boolean);
  }
  // A constituency drawn in its own box on the page (an overseas territory or a far island): { svg element, selector }.
  function unitsInBox(svgId, selector, read, kind = "inset") {
    const root = document.getElementById(svgId);
    if (!root) return [];
    return shapes(root, selector).slice(0, kind === "box" ? 1 : undefined).map((node) => {
      const info = read(node.__data__);
      return info && info.colours.length ? { node, root, kind, name: "", ...info } : null;
    }).filter(Boolean);
  }
  // An election still to come: every constituency's seats, hollow, from its boundary file.
  function upcoming(key, layer) {
    if (!selected(`${key}-election-selected`)) return null;
    const nodes = shapes(layer.node(), `path.${key}-constituency-path`);
    if (nodes.length < 2) return null;                                  // one constituency opened on its own
    return unitsOn(layer.node(), nodes, (d) => ({ colours: empty(d.properties.seats), name: d.properties.name }));
  }

  const SEAT_DOT_MAPS = {
    angola() {
      if (!selected("angola-election-selected") || !angolaResults) return null;
      return unitsOn(angolaLayer.node(), shapes(angolaLayer.node(), "path.angola-province-path"), (d) => {
        const block = angolaResults.provinces[d.id];
        const parties = angolaHasReturns(block) ? block.parties.map((p) => [angolaParty(p.id).color, p.seats]) : [];
        return { colours: seatColours(parties, d.properties.seats), name: d.properties.name };
      });
    },
    spain() {
      const senate = spainOffice === "SENATE";
      const read = (props) => ({ colours: spainSeatColours(props, senate), name: props.name });
      const units = unitsOn(spainLayer.node(), shapes(spainLayer.node(), "path.spain-province-path:not(.spain-municipality-path)"), (d) => read(d.properties));
      if (!units.length) return null;
      for (const region of SPAIN_INSET_REGIONS) {
        const inside = unitsInBox(region.svgId, "path.spain-inset-path", (d) => ({ colours: spainSeatColours(d?.properties || { id: region.id }, senate) }));
        units.push(...inside.map((unit) => ({ ...unit, d: inside.length > 1 ? 6 : 7.5 })));          // (their size in the box's own units)
      }
      return units;
    },
    sweden() {
      if (swedenView !== "valkretsar" || !selected("sweden-election-selected") || !swedenResults) return null;
      return unitsOn(swedenLayer.node(), shapes(swedenLayer.node(), "path.sweden-valkrets-path"), (d) => {
        const parties = (swedenResults.valkretsar[d.id]?.seats || []).map((p) => [swedenPartyColor(p), p.totalSeats]);
        return { colours: seatColours(parties), name: d.properties.name };
      });
    },
    denmark() {
      if (denmarkView !== "districts" || !selected("denmark-election-selected") || !denmarkResults) return null;
      const read = (d) => ({ colours: seatColours((denmarkResults[d.id]?.parties || []).map((p) => [denmarkPartyColor(p.party), p.seats])), name: d.properties.name });
      const units = unitsOn(denmarkLayer.node(), shapes(denmarkLayer.node(), "path.denmark-district-path"), read);
      if (!units.length) return null;
      units.push(...unitsInBox("denmark-bornholm-svg", "path.denmark-district-path", read));
      for (const [svgId, data] of [["denmark-faroe-svg", denmarkFaroeFolketingResults], ["denmark-greenland-svg", denmarkGreenlandFolketingResults]]) {
        units.push(...unitsInBox(svgId, "path", () => ({ colours: seatColours((data?.parties || []).map((p) => [p.color, p.seats]), data?.totalSeats) })));
      }
      return units;
    },
    latvia() {
      if (latviaView !== "constituencies" || !selected("latvia-election-selected") || !latviaResults) return null;
      const colour = new Map(latviaResults.parties.map((p) => [p.listNumber, p.color]));
      return unitsOn(latviaLayer.node(), shapes(latviaLayer.node(), "path.latvia-constituency-path"), (d) => {
        const entry = latviaResults.constituencies[d.id];
        return entry ? { colours: seatColours(entry.parties.map((p) => [colour.get(p.listNumber), p.seats || 0]), entry.seats), name: d.properties.name } : null;
      });
    },
    bulgaria() {
      if (bulgariaView !== "constituencies" || !bulgariaIsAssembly() || !bulgariaResults) return null;
      const colour = new Map(bulgariaResults.parties.map((p) => [String(p.number), p.color]));
      return unitsOn(bulgariaLayer.node(), shapes(bulgariaLayer.node(), "path.bulgaria-constituency-path"), (d) => {
        const entry = bulgariaResults.constituencies[d.id];
        return entry ? { colours: seatColours(Object.entries(entry.seatsByParty || {}).map(([number, seats]) => [colour.get(number), seats]), entry.seats), name: entry.name } : null;
      });
    },
    algeria() {
      if (algeriaView !== "wilayas" || !selected("algeria-election-selected") || !algeriaResults) return null;
      // A province's shape holds its own constituency and those of the newer provinces carved out of it.
      const units = unitsOn(algeriaLayer.node(), shapes(algeriaLayer.node(), "path.algeria-wilaya-path"), (d) => {
        const inside = [algeriaConstituencyForWilaya(d.id), ...algeriaNewWilayasWithin(d.id)].filter(Boolean);
        const parties = inside.flatMap((c) => c.partySeats.map((p) => [p.color, p.seats]));
        return { colours: seatColours(parties, inside.reduce((total, c) => total + c.seats, 0)), name: d.properties.name };
      });
      if (!units.length) return null;
      document.querySelectorAll("#algeria-overseas-insets .algeria-inset-box").forEach((box) => {
        const zone = (algeriaResults.diasporaZones || []).find((z) => String(z.id) === box.dataset.zoneId);
        const root = box.querySelector("svg"), node = root?.querySelector("path");
        if (zone && node) units.push({ node, root, kind: "box", name: "", colours: seatColours((zone.deputies || []).map((p) => [p.color, 1]), zone.seats) });
      });
      return units;
    },
    morocco() {
      if (!selected("morocco-election-selected") || !moroccoResults) return null;
      if (moroccoView === "regions") {                                  // each region is the constituency of its regional list
        return unitsOn(moroccoLayer.node(), shapes(moroccoLayer.node(), "path.morocco-region-path"), (d) => {
          const parties = (moroccoResults.regions[d.id]?.parties || []).map((p) => [p.color, p.regionalSeats || 0]);
          return { colours: seatColours(parties), name: d.properties.name };
        });
      }
      return unitsOn(moroccoLayer.node(), shapes(moroccoLayer.node(), "path.morocco-constituency-path"), (d) => {
        const inside = moroccoPolygonConstituencies(d.properties);
        const parties = inside.flatMap((c) => c.parties.map((p) => [p.color, p.seats || 0]));
        return { colours: seatColours(parties, inside.reduce((total, c) => total + (c.seats || 0), 0)), name: d.properties.name };
      });
    },
    malta() {
      if (maltaView !== "districts" || !selected("malta-election-selected") || !maltaResults) return null;
      return unitsOn(maltaLayer.node(), shapes(maltaLayer.node(), "path.malta-district-path"), (d) => {
        const parties = (maltaResults[d.id]?.parties || []).map((p) => [p.color, p.seats]);
        return { colours: seatColours(parties), name: d.properties.name };
      });
    },
    japan() {                                                           // the proportional blocks; the single-member constituencies elect one each
      if (japanGranularity !== "BLOCKS" || japanView !== "top" || !selected("japan-election-selected") || !japanPrBlockResults) return null;
      return unitsOn(japanLayer.node(), shapes(japanLayer.node(), "path.japan-constituency-path"), (d) => {
        const parties = (japanPrBlockResults[d.properties.name]?.parties || []).map((p) => [japanPartyColor(p.code), p.partylistSeats]);
        return { colours: seatColours(parties, Number(d.properties.prSeats) || sum(parties)), name: d.properties.name };
      });
    },
    uk() {
      if (selected("scotland-election-selected") && scotlandGranularity === "REGIONS" && scotlandView === "top" && scotlandRegionResults) {
        return unitsOn(scotlandLayer.node(), shapes(scotlandLayer.node(), "path.scotland-constituency-path"), (d) => {       // each region's list seats
          const parties = (scotlandRegionResults[d.id]?.parties || []).map((p) => [scotlandPartyColor(p.code), p.listSeats]);
          return { colours: seatColours(parties), name: d.properties.name.trim() };
        });
      }
      if (selected("senedd-election-selected") && seneddView === "top" && seneddResults) {
        return unitsOn(seneddLayer.node(), shapes(seneddLayer.node(), "path.scotland-constituency-path"), (d) => {
          const parties = (seneddResults[d.id]?.parties || []).map((p) => [seneddPartyColor(p.code), p.seats]);
          return { colours: seatColours(parties), name: d.properties.name };
        });
      }
      return null;
    },
    estonia: () => upcoming("estonia", estoniaLayer),
    poland: () => upcoming("poland", polandLayer),
    switzerland: () => upcoming("switzerland", switzerlandLayer),
    andorra: () => upcoming("andorra", andorraLayer),
    elsalvador() {
      if (elsalvadorOffice !== "LEGISLATIVE" || elsalvadorView !== "top" || !selected("elsalvador-election-selected")) return null;
      const units = unitsOn(elsalvadorLayer.node(), shapes(elsalvadorLayer.node(), "path.elsalvador-department-path"), (d) => ({ colours: empty(d.properties.seats), name: d.properties.name }));
      const frame = elsalvadorLayer.node().querySelector("g.baked-inset-overseas rect.baked-inset-frame");          // the overseas constituency's box
      if (units.length && frame) units.push({ node: frame, root: elsalvadorLayer.node(), kind: "box", name: "", colours: empty(elsalvadorOverseasProps().seats) });
      return units.length ? units : null;
    },
  };
  // The 2027 legislatures drawn by the shared legislative map (Finland, Northern Ireland): wherever a boundary is a real constituency electing several members.
  function legislativeUnitsWithSeats(event) {
    if (!event.geography?.electoral || event.noParties || !selected("legislative-election-selected")) return null;
    const nodes = shapes(legislativeLayer.node(), "path.legislative-unit-path");
    if (nodes.length < 2 || !nodes.some((node) => Number(legislativeUnitSeats(event, node.__data__.properties)) > 1)) return null;
    return unitsOn(legislativeLayer.node(), nodes, (d) => ({ colours: empty(legislativeUnitSeats(event, d.properties)), name: d.properties.name }));
  }

  // The constituencies on screen now, or null where this map has none to show.
  function currentUnits() {
    if (typeof mode === "undefined" || mode !== "country" || showingWorld || !activeCountryMap || appLayout.classList.contains("scenario-active")) return null;
    const event = legislativeEventFor(activeCountryMap);
    let units = null;
    try {
      units = event ? legislativeUnitsWithSeats(event) : SEAT_DOT_MAPS[activeCountryMap]?.();
    } catch (error) {
      console.warn("Seat dots unavailable for this map", error);
    }
    if (!units?.length) return null;
    // A constituency drawn again, enlarged, in a frame on the map (Tallinn) carries its dots there only.
    const framed = new Set(units.filter((u) => u.node.closest("g.baked-inset-layer") && u.node.__data__).map((u) => u.node.__data__.id));
    return units.filter((u) => u.kind !== "map" || u.node.closest("g.baked-inset-layer") || !framed.has(u.node.__data__?.id));
  }

  // ---------------- fitting a block of dots into a shape ----------------

  const fits = new Map();       // what fits where, per shape and size (working it out again on every live refresh would stall the page)

  // Rows a little wider than they are tall.
  const usualColumns = (count) => (count <= 3 ? count : count === 4 ? 2 : Math.ceil(Math.sqrt(count * 1.7)));
  // Where each of `count` dots of diameter `d` goes, around (0, 0), each row centred.
  function grid(count, d, columns = usualColumns(count)) {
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

  // The middle of the largest piece of a drawn shape (an island group's own middle can be open sea), and the area of all its pieces.
  function measure(outline, box) {
    let total = 0, best = 0, middle = [box.x + box.width / 2, box.y + box.height / 2];
    for (const piece of outline.split("M")) {
      const numbers = piece.match(/-?\d*\.?\d+(?:e-?\d+)?/gi);
      if (!numbers || numbers.length < 6) continue;
      let area = 0, x = 0, y = 0;
      for (let i = 0; i + 1 < numbers.length; i += 2) {
        const j = (i + 2) % (numbers.length - (numbers.length % 2));
        const cross = numbers[i] * numbers[j + 1] - numbers[j] * numbers[i + 1];
        area += cross;
        x += (+numbers[i] + +numbers[j]) * cross;
        y += (+numbers[i + 1] + +numbers[j + 1]) * cross;
      }
      total += Math.abs(area) / 2;
      if (Math.abs(area) > best) {
        best = Math.abs(area);
        middle = [x / (3 * area), y / (3 * area)];
      }
    }
    return { middle, area: total };
  }

  // The dot on the full map: sized to the screen, and smaller where the constituencies are small for the seats they elect (never below what can be seen).
  function dotSize(units, width, height) {
    if (activeCountryMap === "spain") {            // sized by the room Spain is fitted into, beside the tools and the inset boxes
      const pad = Math.min(width, height) * MAP_PADDING_RATIO;
      return Math.max(2, Math.min(11, Math.min(width - spainMapRight(pad) - spainMapLeft(pad), height * 1.25) * 0.0112));
    }
    const screen = Math.max(2, Math.min(11, Math.min(width, height * 1.25) * 0.0082));
    const rooms = units.filter((u) => u.kind === "map").map((u) => measure(u.node.getAttribute("d"), u.node.getBBox()).area / u.colours.length).sort((a, b) => a - b);
    if (!rooms.length) return screen;
    const crowded = Math.sqrt(0.2 * rooms[Math.floor(rooms.length / 2)]) / 1.12;             // from the typical constituency's area per seat
    return Math.max(Math.min(screen, width > 520 && height > 520 ? 4.5 : 2), Math.min(screen, crowded));      // a phone's map is short: its dots may be smaller
  }

  // How far each point of a shape is from its border (0 outside it), sampled on a fine grid. `spots` are the places inside where a block could be centred.
  function fieldOf(outline, box) {
    const { x: x0, y: y0 } = box;
    const res = Math.min(40, 240 / Math.max(box.width, box.height, 1));          // (fine enough for a city district and its inlets)
    const w = Math.ceil(box.width * res) + 4, h = Math.ceil(box.height * res) + 4;
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    context.setTransform(res, 0, 0, res, 2 - x0 * res, 2 - y0 * res);
    context.fill(new Path2D(outline), "evenodd");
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
  function dotsFit(field, block, d, scale, x, y) {
    const need = d * 0.62 * scale + 0.8 / field.res;
    return block.points.every(([px, py]) => field.clear(x + px * scale, y + py * scale) >= need);
  }

  // The largest scale (1 = as drawn on the full map) at which a block fits inside its shape, over the row layouts a block of that many seats can take.
  function bestFit(field, count, d) {
    const usual = usualColumns(count);
    const layouts = [usual];
    for (let c = Math.max(1, Math.ceil(Math.sqrt(count * 0.7))); c <= Math.min(count, Math.ceil(Math.sqrt(count * 2.8))); c++) if (c !== usual) layouts.push(c);
    let best = null;
    for (const columns of layouts) {
      const block = grid(count, d, columns);
      const fitsAt = (scale) => field.spots.some(([x, y, room]) => room >= d * 0.62 * scale && dotsFit(field, block, d, scale, x, y));
      if (fitsAt(1)) return { scale: 1, grid: block };
      if (best && !fitsAt(best.scale + 0.01)) continue;                 // this layout cannot do better
      let low = best ? best.scale : 0, high = 1;
      for (let i = 0; i < 11; i++) {
        const half = (low + high) / 2;
        if (fitsAt(half)) low = half;
        else high = half;
      }
      if (!best || low > best.scale) best = { scale: low, grid: block };
    }
    return { scale: Math.max(best.scale, 0.05), grid: best.grid };
  }

  function fitFor(outline, box, count, d) {
    const key = `${count}:${d}:${outline}`;
    let fit = fits.get(key);
    if (!fit) {
      if (fits.size > 900) fits.clear();
      const field = fieldOf(outline, box);
      fit = { field, ...bestFit(field, count, d) };
      fits.set(key, fit);
    }
    return fit;
  }

  // Whether a block's name, above its dots, stays inside the borders too.
  function nameFits(block, scale, x, y) {
    if (!block.name) return true;
    const half = (block.nameWidth / 2) * scale, bottom = y - (block.grid.height / 2) * scale, tall = block.labelHeight * scale;
    for (let i = 0; i <= 4; i++) {
      const px = x - half + (half * i) / 2;
      if (!block.field.clear(px, bottom - tall * 0.8) || !block.field.clear(px, bottom - tall * 0.15)) return false;
    }
    return true;
  }

  // ---------------- zoom ----------------

  // A block's size at zoom `k` before its clear point, as a share of its size on the full map (1 = growing with the map). `d` is the full map's dot.
  function scaleAt(k, d) {
    if (k <= 1) return 1;
    return Math.min(d * k, Math.max(d * k ** ZOOM_GROWTH, READABLE_PX)) / (d * k);
  }
  // The zoom at which that rule has brought a block down to `scale`.
  function zoomFor(scale, d) {
    if (scale >= 1) return 1;
    let low = 1, high = 64;
    for (let i = 0; i < 30; i++) {
      const half = (low + high) / 2;
      if (scaleAt(half, d) > scale) low = half;
      else high = half;
    }
    return high;
  }

  // A tiny constituency's dots: the smallest readable size on screen (never larger than as drawn) until they fit.
  const tinyScaleAt = (k, d) => Math.min(1, READABLE_PX / (d * Math.max(1, k)));

  // A block's clear point: the scale it stops shrinking at, the zoom that happens, and where inside its constituency it then sits (nearest its middle, with its name inside too where it can be).
  function settle(block, common, dot) {
    block.freeze = Math.min(block.fit, common);
    block.tiny = block.fit < common && block.fit < OUTLIER;
    block.clearZoom = block.tiny ? Math.max(1, READABLE_PX / (dot * block.freeze)) : zoomFor(block.freeze, dot);
    let best = null, lowest = Infinity;
    for (const [x, y] of block.field.spots) {
      const away = (x - block.middle[0]) ** 2 + (y - block.middle[1]) ** 2;
      if (away >= lowest || !dotsFit(block.field, block.grid, block.d, block.freeze, x, y)) continue;
      const cost = away + (nameFits(block, block.freeze, x, y) ? 0 : 1e9);
      if (cost < lowest) {
        lowest = cost;
        best = [x, y];
      }
    }
    [block.sx, block.sy] = best || block.field.spots[0] || block.middle;
  }

  // ---------------- keeping blocks off each other ----------------

  // The room a block takes with its dots centred at (x, y) and drawn at `scale`: its dots, and its name above them. Rectangles are [left, top, right, bottom].
  function footprint(block, x, y, scale, named) {
    const halfW = (block.grid.width / 2) * scale + 0.35 * scale, halfH = (block.grid.height / 2) * scale + 0.35 * scale;
    const rects = [[x - halfW, y - halfH, x + halfW, y + halfH]];
    if (named && block.name) {
      const half = (block.nameWidth / 2) * scale, bottom = y - halfH;
      rects.push([x - half, bottom - block.labelHeight * scale, x + half, bottom]);
    }
    return rects;
  }

  // What is already taken, found quickly by place.
  function takenSpace() {
    const cells = new Map(), size = 24;
    const each = ([x0, y0, x1, y1], visit) => {
      for (let i = Math.floor(x0 / size); i <= Math.floor(x1 / size); i++) for (let j = Math.floor(y0 / size); j <= Math.floor(y1 / size); j++) if (visit(`${i},${j}`)) return true;
      return false;
    };
    return {
      add(rects) {
        for (const rect of rects) each(rect, (key) => { if (!cells.has(key)) cells.set(key, []); cells.get(key).push(rect); });
      },
      hit(rects) {
        return rects.some((r) => each(r, (key) => (cells.get(key) || []).some((o) => r[0] < o[2] && r[2] > o[0] && r[1] < o[3] && r[3] > o[1])));
      },
    };
  }

  const within = (rects, bounds) => rects.every(([x0, y0, x1, y1]) => x0 >= bounds[0] && y0 >= bounds[1] && x1 <= bounds[2] && y1 <= bounds[3]);

  // The free place nearest to where the block belongs, searched outwards ring by ring; null if there is none within `reach`.
  function nearestFree(block, scale, named, taken, bounds, reach) {
    const step = Math.max(0.5, Math.min(block.grid.width, block.grid.height) * scale * 0.22);
    for (let r = 0; r <= reach; r += step) {
      const around = r ? Math.ceil((2 * Math.PI * r) / step) : 1;
      for (let i = 0; i < around; i++) {
        const angle = Math.PI / 2 + (2 * Math.PI * i) / around;
        const x = block.sx + r * Math.cos(angle), y = block.sy + r * Math.sin(angle);
        const rects = footprint(block, x, y, scale, named);
        if (within(rects, bounds) && !taken.hit(rects)) return { x, y, away: r, rects };
      }
    }
    return null;
  }

  // Where every block of one container (the map, a framed inset, a box on the page) goes at zoom `level`: Map(block -> { x, y, shrink, named }). A block past its clear point sits inside its
  // own constituency, where nothing else can be; the others are placed round them, the most seats first (a capital keeps the nearest room), each as close to home as there is space.
  function arrange(blocks, level, bounds, obstacles, before) {
    const taken = takenSpace();
    taken.add(obstacles);
    const result = new Map();
    // (one whose own place is under a box or the tools is set aside like any other)
    const clear = blocks.filter((b) => level >= b.clearZoom - 1e-6 && !taken.hit(footprint(b, b.sx, b.sy, b.freeze, false)));
    for (const b of clear) taken.add(footprint(b, b.sx, b.sy, b.freeze, false));
    for (const b of clear) {
      const rects = footprint(b, b.sx, b.sy, b.freeze, true);
      const named = !!b.name && !taken.hit(rects.slice(1));
      if (named) taken.add(rects.slice(1));
      result.set(b, { x: b.sx, y: b.sy, shrink: 1, named });
    }
    const waiting = blocks.filter((b) => !result.has(b)).sort((a, b) => b.colours.length - a.colours.length || b.fit - a.fit);
    const reach = Math.hypot(bounds[2] - bounds[0], bounds[3] - bounds[1]);
    for (const b of waiting) {
      const size = Math.max(b.freeze, (b.tiny ? tinyScaleAt : scaleAt)(level, drawn.d));
      let spot = null, shrink = 1, named = false;
      for (; !spot && shrink > 0.2; shrink *= 0.86) {
        const scale = size * shrink;
        const bare = nearestFree(b, scale, false, taken, bounds, reach);
        if (!bare) continue;
        // Keep the name unless it would send the block noticeably further from home.
        const full = b.name ? nearestFree(b, scale, true, taken, bounds, bare.away + (b.grid.height * scale + 6) * 1.5) : null;
        spot = full || bare;
        named = !!full;
        // Stay where it was a moment ago if that is still free and not much further away: blocks should not hop about as the map zooms.
        const old = before?.get(b);
        if (old) {
          const away = Math.hypot(old.x - b.sx, old.y - b.sy);
          const rects = footprint(b, old.x, old.y, scale, named);
          if (away <= spot.away * 1.35 + 3 && within(rects, bounds) && !taken.hit(rects)) spot = { x: old.x, y: old.y, away, rects };
        }
        break;
      }
      if (!spot) spot = { x: b.sx, y: b.sy, rects: footprint(b, b.sx, b.sy, size * shrink, false) };
      taken.add(spot.rects);
      result.set(b, { x: spot.x, y: spot.y, shrink, named });
    }
    return result;
  }

  // The zoom level whose layout serves zoom `k`: the step at or below it, or a clear point in between. Sizes only shrink (against the map) as the zoom grows, so a layout stays free of
  // overlaps until the next level.
  function levelFor(k) {
    if (k <= 1.0001) return 1;
    let level = ZOOM_STEP ** Math.floor(Math.log(k) / Math.log(ZOOM_STEP) + 1e-9);
    for (const point of drawn.clearPoints) if (point <= k + 1e-6 && point > level) level = point;
    return Math.min(level, drawn.clearPoints[drawn.clearPoints.length - 1] || 1);          // beyond the last clear point nothing moves again
  }

  function layoutAt(level) {
    let layout = drawn.layouts.get(level);
    if (!layout) {
      const earlier = [...drawn.layouts.keys()].filter((key) => key < level).sort((a, b) => b - a)[0];
      const before = earlier === undefined ? null : drawn.layouts.get(earlier);
      layout = new Map();
      for (const group of drawn.groups) {
        const obstacles = level <= 1.0001 ? [...group.obstacles, ...group.screen] : group.obstacles;
        const bounds = level <= 1.0001 ? group.near : group.far;
        for (const [block, where] of arrange(group.blocks, level, bounds, obstacles, before)) layout.set(block, where);
      }
      drawn.layouts.set(level, layout);
    }
    return layout;
  }

  // ---------------- drawing ----------------

  let drawn = null;             // { signature, blocks, layers, d, common }

  // Sizes and places every block for the zoom (called as the map zooms).
  function place(zoom) {
    if (!drawn) return;
    for (const block of drawn.blocks) {
      const k = block.root.closest("#map") ? zoom : 1;             // (a box moved to the sidebar does not zoom)
      let x = block.sx, y = block.sy, scale = 1, named = false;
      if (block.kind !== "box") {
        const where = layoutAt(levelFor(k)).get(block);
        ({ x, y, named } = where);
        scale = Math.max((block.tiny ? tinyScaleAt : scaleAt)(k, drawn.d), block.freeze) * where.shrink;
      }
      const top = y - (block.labelHeight / 2) * scale;                // the middle of the block, name included
      block.body.setAttribute("transform", `translate(${x},${top}) scale(${scale})`);
      if (block.label) block.label.style.display = named ? "" : "none";
      if (!block.leader) continue;
      const moved = Math.hypot(x - block.sx, y - block.sy) > (Math.min(block.grid.width, block.grid.height) / 2) * scale + 2 / k;
      block.leader.style.display = moved ? "" : "none";
      for (const [name, value] of [["x1", block.sx], ["y1", block.sy], ["x2", x], ["y2", y]]) block.leader.setAttribute(name, value);
    }
  }

  // A constituency partly covered by a box riding on the map (Morocco's national seats) takes its dots to a part of itself that is still in view, where there is one.
  function clearOfBoxes(groups) {
    for (const group of groups) {
      if (!group.obstacles.length) continue;
      const boxes = takenSpace();
      boxes.add(group.obstacles);
      for (const b of group.blocks) {
        if (!boxes.hit(footprint(b, b.sx, b.sy, b.freeze, false))) continue;
        let best = null, nearest = Infinity;
        for (const [x, y] of b.field.spots) {
          const away = (x - b.sx) ** 2 + (y - b.sy) ** 2;
          if (away >= nearest || !dotsFit(b.field, b.grid, b.d, b.freeze, x, y) || boxes.hit(footprint(b, x, y, b.freeze, false))) continue;
          nearest = away;
          best = [x, y];
        }
        if (best) [b.sx, b.sy] = best;
      }
    }
    return groups;
  }

  // Blocks sharing one space, with that space's limits: the map itself, a framed inset on it, or a box on the page.
  function groupsOf(blocks, width, height) {
    const transform = d3.zoomTransform(svg.node());
    const origin = svg.node().getBoundingClientRect();
    // An element's place in the map's own coordinates: things fixed to the screen as they lie on the unzoomed map, things riding on the map as they lie on it.
    const onMap = (element, rides) => {
      const r = element.getBoundingClientRect();
      if (!r.width || !r.height) return null;
      const point = ([x, y]) => (rides ? [(x - origin.left - transform.x) / transform.k, (y - origin.top - transform.y) / transform.k] : [x - origin.left, y - origin.top]);
      return [...point([r.left, r.top]), ...point([r.right, r.bottom])];
    };
    const frames = [...document.querySelectorAll("#map svg.app-svg g.baked-inset")].filter((g) => g.getClientRects().length).map((g) => ({ g, frame: g.querySelector("rect.baked-inset-frame") }));
    const groups = new Map();
    for (const block of blocks) {
      if (block.kind === "box") continue;
      const frame = block.frame;
      const key = frame || block.root;
      if (!groups.has(key)) groups.set(key, { blocks: [], frame, root: block.root, kind: block.kind });
      groups.get(key).blocks.push(block);
    }
    return [...groups.values()].map((group) => {
      if (group.frame) {
        const b = group.frame.getBBox();
        const bounds = [b.x - 1, b.y - 1, b.x + b.width + 1, b.y + b.height + 12];
        return { blocks: group.blocks, near: bounds, far: bounds, obstacles: [], screen: [] };
      }
      if (group.kind === "inset") {
        const v = group.root.viewBox.baseVal;
        const bounds = [v.x, v.y, v.x + v.width, v.y + v.height];
        return { blocks: group.blocks, near: bounds, far: bounds, obstacles: [], screen: [] };
      }
      // The map: keep off the inset frames and the boxes riding on it, and (unzoomed) off the tools, key and buttons lying over it.
      const obstacles = [
        ...frames.map((f) => f.frame && f.frame.getBBox()).filter(Boolean).map((b) => [b.x - 1, b.y - 1, b.x + b.width + 1, b.y + b.height + 12]),      // (the room an inset's own blocks may use)
        ...[...document.querySelectorAll("#map-widget-layer > *")].map((e) => onMap(e, true)).filter(Boolean),
        ...blocks.filter((b) => b.kind === "box" && b.root === group.root).map((b) => footprint(b, b.sx, b.sy, 1, false)[0]),
      ];
      const screen = [...document.querySelectorAll("#map > .map-tools-panel, #map > #country-key-panel, #map > #national-legend-panel, #map > #zoom-control, #map > .back-to-world-btn")]
        .map((e) => onMap(e, false)).filter(Boolean);
      const xs = group.blocks.flatMap((b) => [b.shape.x, b.shape.x + b.shape.width]), ys = group.blocks.flatMap((b) => [b.shape.y, b.shape.y + b.shape.height]);
      const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
      const wide = Math.max(x1 - x0, y1 - y0) * 0.35;
      return { blocks: group.blocks, near: [2, 2, width - 2, height - 2], far: [Math.min(2, x0 - wide), Math.min(2, y0 - wide), Math.max(width - 2, x1 + wide), Math.max(height - 2, y1 + wide)], obstacles, screen };
    });
  }

  function clear() {
    if (!drawn) return;
    drawn.layers.forEach((layer) => layer.remove());
    drawn = null;
  }

  const SVG_NS = "http://www.w3.org/2000/svg";
  function element(parent, tag, className) {
    const node = parent.appendChild(document.createElementNS(SVG_NS, tag));
    if (className) node.setAttribute("class", className);
    return node;
  }

  function draw() {
    const units = currentUnits();
    if (!units) return clear();
    const { width, height } = dims();
    const named = width > 520;                 // a phone has no room for the names
    const signature = JSON.stringify([width, height, units.map((u) => [u.kind, u.name, u.colours.join(), u.node.getAttribute("d") || u.node.getAttribute("width"), u.root.id, u.root.clientWidth])]);
    if (drawn && drawn.signature === signature && drawn.layers.every((layer) => layer.isConnected)) {
      for (const layer of drawn.layers) if (layer.parentNode.lastElementChild !== layer) layer.parentNode.appendChild(layer);          // stay above the shapes
      return place(d3.zoomTransform(svg.node()).k);
    }
    clear();
    const dot = dotSize(units, width, height);          // (on a small map: zoom in to read them)
    const font = dot * 1.18;
    const blocks = [];
    for (const unit of units) {
      const box = unit.node.getBBox();
      if (!box.width || !box.height) continue;
      // A box on the page draws in its own coordinates: the same size on screen as the map's dots.
      const viewWidth = unit.root.viewBox?.baseVal?.width;
      const d = unit.d || (viewWidth && unit.root.clientWidth ? Math.max(3, dot * viewWidth / unit.root.clientWidth) : dot);
      const name = unit.kind === "map" && named ? unit.name || "" : "";
      const framed = unit.kind === "map" ? unit.node.closest("g.baked-inset")?.querySelector("rect.baked-inset-frame") || null : null;
      const block = { kind: unit.kind, root: unit.root, frame: framed, colours: unit.colours, d, name, labelHeight: name ? font * 1.15 : 0, nameWidth: name.length * font * 0.62 };
      if (unit.kind === "box") {
        block.grid = grid(unit.colours.length, d);
        block.sx = box.x + box.width / 2;
        block.sy = box.y + box.height - block.grid.height / 2 - 1;
      } else {
        const outline = unit.node.getAttribute("d");
        Object.assign(block, fitFor(outline, box, unit.colours.length, d));
        block.fit = block.scale;
        block.middle = measure(outline, box).middle;
        block.shape = box;
      }
      block.w = Math.max(block.grid.width, block.nameWidth);
      block.h = block.grid.height + block.labelHeight;
      blocks.push(block);
    }
    const common = Math.min(1, ...blocks.filter((b) => b.kind === "map" && b.fit >= OUTLIER).map((b) => b.fit));
    for (const b of blocks) if (b.kind !== "box") settle(b, common, dot);
    const layers = new Map(), lines = new Map();
    for (const b of blocks) {
      if (!layers.has(b.root)) {
        layers.set(b.root, element(b.root, "g", "seat-dots-layer"));
        lines.set(b.root, element(layers.get(b.root), "g", "seat-dots-leaders"));          // every line lies under every block
      }
      const group = element(layers.get(b.root), "g", "seat-dots-block");
      group.dataset.name = b.name;
      b.leader = b.kind === "box" ? null : element(lines.get(b.root), "line", "seat-dots-leader");
      b.body = element(group, "g", "seat-dots-body");
      b.label = null;
      if (b.name) {
        b.label = element(b.body, "text", "seat-dots-name");
        b.label.style.fontSize = `${font}px`;
        b.label.setAttribute("y", -b.h / 2 + font * 0.85);
        b.label.textContent = b.name;
      }
      const holder = element(b.body, "g", "seat-dots-grid");
      holder.setAttribute("transform", `translate(0,${b.labelHeight / 2})`);
      b.colours.forEach((colour, i) => {
        const circle = element(holder, "circle", colour ? "seat-dot" : "seat-dot seat-dot-open");
        circle.setAttribute("cx", b.grid.points[i][0]);
        circle.setAttribute("cy", b.grid.points[i][1]);
        circle.setAttribute("r", b.d / 2);
        circle.setAttribute("fill", colour || "#fff");
      });
      b.group = group;
    }
    drawn = { signature, blocks, layers: [...layers.values()], d: dot, common, layouts: new Map(), groups: [],
      clearPoints: [...new Set(blocks.filter((b) => b.kind !== "box" && b.clearZoom > 1.0001).map((b) => b.clearZoom))].sort((a, b) => a - b) };
    drawn.groups = clearOfBoxes(groupsOf(blocks, width, height));
    place(d3.zoomTransform(svg.node()).k);
  }

  // ---------------- when to draw ----------------

  let waiting = null;
  function schedule() {
    if (waiting === null) waiting = setTimeout(() => { waiting = null; draw(); }, 120);
  }
  const ours = (node) => node instanceof Element && !!node.closest(".seat-dots-layer");
  const watcher = new MutationObserver((records) => {
    const relevant = records.some((record) => {
      if (ours(record.target) || record.target.id === "map-widget-layer" || record.target.closest?.(".pen-cursor-dot, .pen-canvas, .map-tools-panel")) return false;     // our own drawing, the inset boxes moving with the zoom, the drawing tools
      if (record.type !== "childList") return true;
      return [...record.addedNodes, ...record.removedNodes].some((node) => !(node instanceof Element && node.classList.contains("seat-dots-layer")));
    });
    if (relevant) schedule();
  });
  const watched = { subtree: true, childList: true, attributes: true, attributeFilter: ["d", "fill", "style", "class", "viewBox"] };
  watcher.observe(document.getElementById("map"), watched);
  const sidebar = document.getElementById("race-selector");
  if (sidebar) watcher.observe(sidebar, { subtree: true, childList: true, attributes: true, attributeFilter: ["d", "viewBox"] });         // (phones and tablets keep the inset boxes there)
  watcher.observe(appLayout, { attributes: true, attributeFilter: ["class"] });
  zoomBehavior.on("zoom.seatdots", (event) => place(event.transform.k));
  // The key, tools and inset boxes can settle a moment after the shapes: the full map is laid out again once they have.
  let settling = null;
  new MutationObserver(() => {
    clearTimeout(settling);
    settling = setTimeout(() => {
      if (!drawn) return;
      drawn.groups = clearOfBoxes(groupsOf(drawn.blocks, dims().width, dims().height));
      drawn.layouts.clear();
      place(d3.zoomTransform(svg.node()).k);
    }, 450);
  }).observe(document.getElementById("map"), { subtree: true, attributes: true, attributeFilter: ["class", "hidden"], childList: false });

  return {
    draw, schedule,
    // For the checks: what is drawn, and the zoom at which the map's blocks are all clear.
    state: () => drawn && { blocks: drawn.blocks, common: drawn.common, clearZoom: zoomFor(drawn.common, drawn.d) },
  };
})();

// Spain's seats as the count has them (the same figures as a constituency's hover and card), largest party first; a seat not yet allocated is null. Nothing before the first returns.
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
