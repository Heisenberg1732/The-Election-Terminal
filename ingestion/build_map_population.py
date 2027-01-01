"""Population of every area the maps draw, for the 3D Population Map (app/static/js/population_3d.js).

Source: GHS-POP R2023A, epoch 2025, 30 arc-second grid, European Commission Joint Research Centre (GHSL), free to reuse with attribution:
https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_POP_GLOBE_R2023A/GHS_POP_E2025_GLOBE_R2023A_4326_30ss/V1-0/
While that download is down, the Commission's own copy on the AWS Open Data registry holds the same figures (Deflate-compressed):
https://jrc-ghsl.s3.eu-central-1.amazonaws.com/ghs-pop/r2023a/4326/30asec/2025/GHS_POP_E2025_GLOBE_R2023A_4326_30ss_V1_0.tif
These are modelled estimates of residents, not electorate rolls; the page says so. U.S. county maps use the states' registered-voter figures instead.

Steps (numpy only; the 3.7 GB working array is never committed or published):
  1. python -m ingestion.collect_map_areas WORK/areas --base http://127.0.0.1:8000     (every shape the maps can draw; needs a running copy of the site)
  2. python -m ingestion.build_map_population --tif GHS_POP_E2025_GLOBE_R2023A_4326_30ss_V1_0.tif --grid WORK/pop.f32 --areas WORK/areas
  Run both again after adding a map or changing its boundaries: a shape without a figure is drawn flat and the page says how many there are.

Output: app/static/data/population/pop_<x>_<y>.json, one file per 10-degree cell that holds areas: {"minlon,minlat,maxlon,maxlat": residents}.
The key is the shape's own bounding box to three decimals, so the browser can find a figure for whatever shape a map hands it.
"""
import argparse
import json
import math
import struct
import sys
import time
import zlib
from multiprocessing import Pool
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

OUT = Path(__file__).resolve().parents[1] / "app" / "static" / "data" / "population"
CELL = 10


# ---------- the GeoTIFF: 64-bit floats in square LZW or Deflate tiles, read without any native image library ----------

def _layout(path):
    with open(path, "rb") as f:
        if f.read(2) != b"II":
            raise SystemExit("expected a little-endian TIFF")
        big = struct.unpack("<H", f.read(2))[0] == 43
        if big:
            f.read(4)
            offset = struct.unpack("<Q", f.read(8))[0]
        else:
            offset = struct.unpack("<I", f.read(4))[0]
        f.seek(offset)
        count = struct.unpack("<Q" if big else "<H", f.read(8 if big else 2))[0]
        entries = [f.read(20 if big else 12) for _ in range(count)]
        sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 11: 4, 12: 8, 16: 8}
        formats = {1: "B", 3: "H", 4: "I", 12: "d", 16: "Q"}
        tags = {}
        for entry in entries:
            tag, kind = struct.unpack("<HH", entry[:4])
            n = struct.unpack("<Q" if big else "<I", entry[4:12 if big else 8])[0]
            raw = entry[12:] if big else entry[8:]
            size = sizes.get(kind, 1) * n
            if size > len(raw):
                f.seek(struct.unpack("<Q" if big else "<I", raw)[0])
                raw = f.read(size)
            if kind in formats:
                tags[tag] = struct.unpack("<" + formats[kind] * n, raw[:size])
    if not (tags[259] in ((5,), (8,)) and tags[258] == (64,) and tags[339] == (3,) and tags.get(317, (1,)) == (1,)):
        raise SystemExit("unexpected TIFF layout: this reader expects LZW or Deflate 64-bit floats without a predictor")
    return {"width": tags[256][0], "height": tags[257][0], "tile": tags[322][0], "compression": tags[259][0], "offsets": tags[324], "lengths": tags[325],
            "pixel": list(tags[33550][:2]), "origin": list(tags[33922][3:5])}


def _lzw(data):
    base = [bytes((i,)) for i in range(256)] + [b"", b""]
    table = base[:]
    out = []
    buffer = bits = 0
    width, limit, mask = 9, 511, 511
    previous = None
    for byte in data:
        buffer = (buffer << 8) | byte
        bits += 8
        while bits >= width:
            bits -= width
            code = (buffer >> bits) & mask
            if code == 256:
                table = base[:]
                width, limit, mask, previous = 9, 511, 511, None
                continue
            if code == 257:
                return b"".join(out)
            if previous is None:
                previous = table[code]
                out.append(previous)
                continue
            entry = table[code] if code < len(table) else previous + previous[:1]
            out.append(entry)
            table.append(previous + entry[:1])
            previous = entry
            if len(table) >= limit and width < 12:
                width += 1
                limit = mask = (1 << width) - 1
        buffer &= (1 << bits) - 1
    return b"".join(out)


def _tile(job):
    import numpy as np
    path, index, offset, length, side, compression = job
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read(length)
    raw = zlib.decompress(data) if compression == 8 else _lzw(data)
    values = np.frombuffer(raw, "<f8")
    if values.size != side * side:
        raise ValueError(f"tile {index}: {values.size} values")
    values = np.where(np.isfinite(values) & (values > 0), values, 0.0)        # the file marks sea with a large negative number
    return index, (values.astype("<f4").reshape(side, side) if values.any() else None), float(values.sum())


def unpack(tif, grid_path):
    """The TIFF as a plain float32 array on disk, with its georeference beside it."""
    import numpy as np
    info = _layout(tif)
    width, height, side = info["width"], info["height"], info["tile"]
    across = (width + side - 1) // side
    grid = np.memmap(grid_path, "<f4", "w+", shape=(height, width))
    jobs = [(str(tif), i, o, n, side, info["compression"]) for i, (o, n) in enumerate(zip(info["offsets"], info["lengths"])) if n]
    total, start = 0.0, time.time()
    with Pool(8) as pool:
        for done, (index, values, subtotal) in enumerate(pool.imap_unordered(_tile, jobs, chunksize=4), 1):
            if values is not None:
                top, left = (index // across) * side, (index % across) * side
                rows, cols = min(side, height - top), min(side, width - left)
                grid[top:top + rows, left:left + cols] = values[:rows, :cols]
                total += subtotal
            if done % 2000 == 0:
                print(f"  {done}/{len(jobs)} tiles, {time.time() - start:.0f}s", flush=True)
    grid.flush()
    Path(str(grid_path) + ".json").write_text(json.dumps({"width": width, "height": height, "pixel": info["pixel"], "origin": info["origin"], "total": total}))
    print(f"grid: world total {total:,.0f}", flush=True)


# ---------- residents inside a shape ----------

def part_population(grid, meta, rings):
    """Residents inside one polygon (its outer ring and holes): the share of each grid cell inside the shape, by even-odd scan lines."""
    import numpy as np
    (dx, dy), (x0, y0) = meta["pixel"], meta["origin"]
    xs = [p[0] for ring in rings for p in ring]
    ys = [p[1] for ring in rings for p in ring]
    left = max(0, int((min(xs) - x0) / dx))
    right = min(meta["width"], int(math.ceil((max(xs) - x0) / dx)) + 1)
    top = max(0, int((y0 - max(ys)) / dy))
    bottom = min(meta["height"], int(math.ceil((y0 - min(ys)) / dy)) + 1)
    if right <= left or bottom <= top:
        return 0.0
    cells = (right - left) * (bottom - top)
    sub = 64 if cells <= 12 else 32 if cells <= 80 else 8 if cells <= 4_000 else 4 if cells <= 250_000 else 2 if cells <= 2_000_000 else 1   # sub-samples per cell edge
    edges = np.concatenate([np.column_stack([np.asarray(ring, float)[:, :2], np.roll(np.asarray(ring, float)[:, :2], -1, axis=0)]) for ring in rings if len(ring) >= 3])
    ax, ay, bx, by = edges.T
    keep = ay != by
    ax, ay, bx, by = ax[keep], ay[keep], bx[keep], by[keep]
    low, high = np.minimum(ay, by), np.maximum(ay, by)
    order = np.argsort(low)
    ax, ay, bx, by, low, high = ax[order], ay[order], bx[order], by[order], low[order], high[order]
    width = right - left
    centres = x0 + (left + (np.arange(width * sub) + 0.5) / sub) * dx
    total = 0.0
    for row in range(top, bottom):
        values = np.asarray(grid[row, left:right], dtype=float)
        if not values.any():
            continue
        cover = np.zeros(width * sub)
        for s in range(sub):
            lat = y0 - (row + (s + 0.5) / sub) * dy
            n = np.searchsorted(low, lat, side="right")
            hit = high[:n] > lat
            if not hit.any():
                continue
            cross = np.sort(ax[:n][hit] + (lat - ay[:n][hit]) / (by[:n][hit] - ay[:n][hit]) * (bx[:n][hit] - ax[:n][hit]))
            bounds = np.searchsorted(centres, cross)
            for start, end in zip(bounds[0::2], bounds[1::2]):
                cover[start:end] += 1
        total += float(np.dot(values, cover.reshape(width, sub).sum(axis=1))) / (sub * sub)
    return total


def population(grid, meta, geometry):
    parts = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"] if geometry["type"] == "MultiPolygon" else []
    return sum(part_population(grid, meta, rings) for rings in parts if rings and len(rings[0]) >= 3)


def area_of(geometry):
    """The area of a shape's outer rings, in square degrees."""
    parts = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    total = 0.0
    for rings in parts:
        ring = rings[0] if rings else []
        total += abs(sum(ring[i - 1][0] * ring[i][1] - ring[i][0] * ring[i - 1][1] for i in range(len(ring)))) / 2
    return total


def figure(grid, meta, geometry):
    """Residents of a shape, or None where the grid cannot say: a sliver smaller than one grid cell that comes out empty is not known to be uninhabited."""
    value = int(round(population(grid, meta, geometry)))
    if value == 0 and area_of(geometry) < abs(meta["pixel"][0] * meta["pixel"][1]):
        return None
    return value


def cell_of(key):
    a, b, c, d = (float(v) for v in key.split(","))
    return int(math.floor((a + c) / 2 / CELL)), int(math.floor((b + d) / 2 / CELL))


_grid = None                                                    # each worker's own view of the array


def _open(grid_path, meta):
    global _grid
    import numpy as np
    _grid = (np.memmap(grid_path, "<f4", "r", shape=(meta["height"], meta["width"])), meta)


def _count(item):
    key, geometry = item
    return key, figure(_grid[0], _grid[1], geometry)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--tif", type=Path, help="the GHS-POP GeoTIFF (only needed when the grid array does not exist yet)")
    parser.add_argument("--grid", type=Path, required=True, help="the plain array to create or reuse")
    parser.add_argument("--areas", type=Path, required=True, help="folder written by ingestion.collect_map_areas")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--recount", action="store_true", help="count shapes that already have a figure again")
    args = parser.parse_args(argv)
    if not args.grid.exists():
        if not args.tif:
            raise SystemExit("--tif is needed to build the grid the first time")
        unpack(args.tif, args.grid)
    meta = json.loads(Path(str(args.grid) + ".json").read_text())
    if not 7.5e9 < meta["total"] < 9e9:
        raise SystemExit(f"the grid's world total {meta['total']:,.0f} is not a world population: refusing to use it")
    figures = {}                                                 # figures for shapes not collected this time are kept
    for path in args.out.glob("pop_*.json"):
        figures.update(json.loads(path.read_text(encoding="utf-8")))
    sources, start = sorted(args.areas.glob("*.json")), time.time()
    with Pool(8, _open, (str(args.grid), meta)) as pool:
        for number, path in enumerate(sources, 1):               # a file at a time: all the shapes together are very large
            areas = json.loads(path.read_text(encoding="utf-8"))
            wanted = [(key, geometry) for key, geometry in areas.items() if args.recount or key not in figures]
            for key, value in pool.imap_unordered(_count, wanted, chunksize=8):
                if value is None:
                    figures.pop(key, None)
                else:
                    figures[key] = value
            if number % 10 == 0 or number == len(sources):
                print(f"  {number}/{len(sources)} files, {len(figures)} figures, {time.time() - start:.0f}s", flush=True)
    cells = {}
    for key, value in figures.items():
        cells.setdefault(cell_of(key), {})[key] = value
    args.out.mkdir(parents=True, exist_ok=True)
    for (x, y), values in sorted(cells.items()):
        atomic_write_json(args.out / f"pop_{x}_{y}.json", dict(sorted(values.items())))
    for path in args.out.glob("pop_*.json"):                      # files of cells that no longer hold anything
        if tuple(int(v) for v in path.stem.split("_")[1:]) not in cells:
            path.unlink()
    print(f"wrote {len(cells)} files, {len(figures)} figures, {time.time() - start:.0f}s", flush=True)


if __name__ == "__main__":
    sys.exit(main())
