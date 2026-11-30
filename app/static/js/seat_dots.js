// Seat dots: on every parliamentary election map with multi-member constituencies, one dot per seat over each constituency, in the party's colour, so the split can be read straight off the map.
// A seat not (yet) allocated is a hollow dot, so an election still to come shows how many seats each constituency elects. The dots are part of the map: they pan and zoom with it and never
// take a hover or click from the shape underneath. On the full map, blocks that would overlap are nudged apart, with a thin line back to their constituency.
// Zooming in, the dots grow more slowly than the map until the "clear point": the zoom at which every block fits inside its own constituency, touching no border -- its own or a neighbour's.
// From there on the dots stop shrinking and grow with the map, so they stay readable and the borders stay clear. A tiny constituency with many seats (a capital city) needs far more zoom than
// the rest: its dots stay at the smallest readable size until they fit, so it reaches its own clear point as early as that allows.
//
// A map is covered by an entry in SEAT_DOT_MAPS below: which shapes are constituencies, and the seats of each. Nothing else needs to call this file: it watches the map and redraws when the
// shapes or their colours change. Loaded after map_app.js, whose layers, results and helpers it reads.

// ---- Spain's map leaves room beside it (used by its renderers in map_app.js) ----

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

const SeatDots = (() => {
  const ZOOM_GROWTH = 0.25;     // until its clear point a dot's size on screen grows as zoom ^ this, while the map grows as the zoom itself
  const READABLE_PX = 7;        // dots that start smaller than this (a small screen) first grow with the map until they reach it
  const OUTLIER = 0.45;         // a constituency that only fits below this share of the drawn size does not set the clear point for all the others (it is "tiny")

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
    if (typeof mode === "undefined" || mode !== "country" || showingWorld || !activeCountryMap || mapType === "TREE" || appLayout.classList.contains("scenario-active")) return null;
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
    return Math.max(Math.min(screen, width > 520 ? 4.5 : 2), Math.min(screen, crowded));
  }

  // How far each point of a shape is from its border (0 outside it), sampled on a fine grid. `spots` are the places inside where a block could be centred.
  function fieldOf(outline, box) {
    const { x: x0, y: y0 } = box;
    const res = Math.min(8, 240 / Math.max(box.width, box.height, 1));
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

  // Pushes overlapping blocks apart on the full map while each is drawn back towards its own constituency.
  function separate(blocks, bounds) {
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

  // ---------------- drawing ----------------

  let drawn = null;             // { signature, blocks, layers, d, common }

  // A block at zoom `k`: its scale (never below the one it fits at) and the middle of its dots, on the way from its full-map place to its fitted one.
  function at(block, k) {
    if (block.kind === "box") return { scale: 1, t: 1, x: block.sx, y: block.sy };
    const scale = Math.max(block.tiny ? tinyScaleAt(k, drawn.d) : scaleAt(k, drawn.d), block.freeze);
    const t = block.clearZoom <= 1.001 ? 1 : Math.max(0, Math.min(1, (k - 1) / (block.clearZoom - 1)));
    const fromY = block.y + block.labelHeight / 2;
    return { scale, t, x: block.x + (block.sx - block.x) * t, y: fromY + (block.sy - fromY) * t };
  }

  // Sizes and places every block for the zoom (called as the map zooms).
  function place(k) {
    if (!drawn) return;
    for (const block of drawn.blocks) {
      const here = at(block, block.root.closest("#map") ? k : 1);             // (a box moved to the sidebar does not zoom)
      const top = here.y - (block.labelHeight / 2) * here.scale;                // the middle of the block, name included
      block.body.setAttribute("transform", `translate(${here.x},${top}) scale(${here.scale})`);
      if (!block.leader) continue;
      const moved = here.t < 1 && (Math.abs(here.x - block.sx) > block.w / 2 + drawn.d || Math.abs(top - block.sy) > block.h / 2 + drawn.d);
      block.leader.style.display = moved ? "" : "none";
      for (const [name, value] of [["x1", block.sx], ["y1", block.sy], ["x2", here.x], ["y2", top]]) block.leader.setAttribute(name, value);
    }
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
      const block = { kind: unit.kind, root: unit.root, colours: unit.colours, d, name, labelHeight: name ? font * 1.15 : 0, nameWidth: name.length * font * 0.62 };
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
    const onMap = blocks.filter((b) => b.kind === "map");
    const common = Math.min(1, ...onMap.filter((b) => b.fit >= OUTLIER).map((b) => b.fit));
    for (const b of blocks) {
      if (b.kind === "box") continue;
      settle(b, common, dot);
      b.ax = b.x = b.sx;
      b.ay = b.y = b.sy - b.labelHeight / 2;
      if (b.kind === "inset") {                // kept inside its box on the full map
        const view = b.root.viewBox.baseVal;
        const within = (value, size, from, room) => Math.max(from + size / 2 + 1, Math.min(from + room - size / 2 - 1, value));
        b.x = within(b.middle[0], b.grid.width, view.x, view.width);
        b.y = within(b.middle[1], b.grid.height, view.y, view.height);
      }
    }
    if (onMap.length) {
      // The room blocks may be nudged into: the country's own extent and a little beyond, inside the map.
      const x0 = Math.min(...onMap.map((b) => b.shape.x)), x1 = Math.max(...onMap.map((b) => b.shape.x + b.shape.width));
      const y0 = Math.min(...onMap.map((b) => b.shape.y)), y1 = Math.max(...onMap.map((b) => b.shape.y + b.shape.height));
      // A long narrow country lends its blocks the room beside it (and a wide flat one above and below), so they need not pile up.
      const spareX = Math.max((x1 - x0) * 0.06, (y1 - y0 - (x1 - x0)) / 2), spareY = Math.max((y1 - y0) * 0.04, ((x1 - x0) * 0.7 - (y1 - y0)) / 2);
      separate(onMap, { left: Math.max(4, x0 - spareX), top: Math.max(4, y0 - spareY), right: Math.min(width - 4, x1 + spareX), bottom: Math.min(height - 4, y1 + spareY) });
    }
    const layers = new Map();
    for (const b of blocks) {
      if (!layers.has(b.root)) layers.set(b.root, element(b.root, "g", "seat-dots-layer"));
      const group = element(layers.get(b.root), "g", "seat-dots-block");
      group.dataset.name = b.name;
      b.leader = b.kind === "map" ? element(group, "line", "seat-dots-leader") : null;
      b.body = element(group, "g", "seat-dots-body");
      if (b.name) {
        const label = element(b.body, "text", "seat-dots-name");
        label.style.fontSize = `${font}px`;
        label.setAttribute("y", -b.h / 2 + font * 0.85);
        label.textContent = b.name;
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
    drawn = { signature, blocks, layers: [...layers.values()], d: dot, common };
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
