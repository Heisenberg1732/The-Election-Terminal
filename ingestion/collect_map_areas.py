"""Gather every shape the maps can draw, for ingestion.build_map_population (the heights of the 3D Population Map).

  python -m ingestion.collect_map_areas WORK/areas [--base http://127.0.0.1:8000] [--extra FOLDER ...]

Reads the boundary files the site holds (app/static/data, and the town, precinct and district-clip boundaries under data/), asks a running copy of the site
(--base) for those files as it serves them (lightly simplified, which can move a shape's edge) and for the shapes it assembles on request (states, counties,
towns, precincts, districts and their pieces), and takes in any further folder of {key: geometry} files (--extra), such as shapes a browser walk saw a page
draw after adjusting them. Each distinct shape is kept once, under the key the page looks it up by: its longitude/latitude box to three decimals. Writes only
to WORK; the copy of the site it asks keeps its own boundary caches.
"""
import argparse
import gzip
import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE_ROOTS = ("app/static/data", "data/precinct_geo", "data/municipal_geo", "data/clip_cache")
SKIP = ("app/static/data/population/",)
TERRITORIES = ("60", "66", "69", "72", "78")
YEARS = ("2026", "2028")
CHUNK = 3000


def shapes(node):
    """Every Polygon and MultiPolygon anywhere in a JSON document."""
    if isinstance(node, dict):
        if node.get("type") in ("Polygon", "MultiPolygon") and node.get("coordinates"):
            yield node
            return
        node = node.values()
    elif not isinstance(node, list):
        return
    for child in node:
        if isinstance(child, (dict, list)):
            if isinstance(child, list) and child and isinstance(child[0], (int, float)):
                continue
            yield from shapes(child)


def key_of(geometry):
    """The shape's box as the page writes it (JavaScript's toFixed(3) rounds a half away from zero)."""
    west = south = float("inf")
    east = north = float("-inf")
    stack = [geometry["coordinates"]]
    while stack:
        item = stack.pop()
        if not item:
            continue
        if isinstance(item[0], (int, float)):
            x, y = item[0], item[1]
            west, east, south, north = min(west, x), max(east, x), min(south, y), max(north, y)
        else:
            stack.extend(item)
    if west == float("inf"):
        return None
    if not (-181 <= west <= east <= 361 and -91 <= south <= north <= 91):       # drawing coordinates, not places on the earth
        return None
    return ",".join(str(Decimal(float(v)).quantize(Decimal("0.001"), ROUND_HALF_UP)) for v in (west, south, east, north))


class Store:
    def __init__(self, out):
        self.out, self.seen, self.pending, self.files = out, set(), {}, 0
        out.mkdir(parents=True, exist_ok=True)

    def add(self, document):
        found = 0
        for geometry in shapes(document):
            key = key_of(geometry)
            if key is None or key in self.seen:
                continue
            self.seen.add(key)
            self.pending[key] = {"type": geometry["type"], "coordinates": geometry["coordinates"]}
            found += 1
            if len(self.pending) >= CHUNK:
                self.flush()
        return found

    def flush(self):
        if self.pending:
            self.files += 1
            (self.out / f"areas_{self.files:04d}.json").write_text(json.dumps(self.pending, separators=(",", ":")), encoding="utf-8")
            self.pending = {}


def load(path):
    try:
        raw = path.read_bytes()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError):
        print(f"  unreadable: {path}", flush=True)
        return None


def from_files(store):
    for top in FILE_ROOTS:
        before = len(store.seen)
        for path in sorted((ROOT / top).rglob("*")):
            name = path.relative_to(ROOT).as_posix()
            if path.is_file() and name.endswith((".json", ".geojson", ".json.gz", ".geojson.gz")) and not name.startswith(SKIP):
                store.add(load(path))
        print(f"{top}: {len(store.seen) - before} shapes", flush=True)


def from_site(store, base):
    failures = []

    def get(url, year):
        request = urllib.request.Request(base + url, headers={"X-Election-Year": year, "Accept-Encoding": "gzip", "User-Agent": "Mozilla/5.0 (map area collector)"})
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            if error.code not in (400, 404, 422, 503):          # a state without that kind of map answers so
                failures.append(f"{error.code} {url}")
            return None
        except OSError as error:
            failures.append(f"{error} {url}")
            return None
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw)

    def gather(pool, requests, label):
        before = len(store.seen)
        answers = []
        for (url, year), document in zip(requests, pool.map(lambda r: get(*r), requests)):
            if document is not None:
                store.add(document)
                answers.append((url, year, document))
        print(f"{label}: {len(requests)} requests, {len(store.seen) - before} new shapes", flush=True)
        return answers

    with ThreadPoolExecutor(6) as pool:
        filed = [path.relative_to(ROOT / "app").as_posix() for path in sorted((ROOT / "app/static/data").rglob("*.geojson"))]
        gather(pool, [("/" + urllib.request.quote(name), YEARS[0]) for name in filed if not ("app/" + name).startswith(SKIP)], "boundary files as served")
        national = gather(pool, [("/api/states.geojson", y) for y in YEARS], "states")
        states = sorted({f["properties"]["fips"] for _, _, d in national for f in d["features"]} | set(TERRITORIES))
        municipal = set((get("/api/subdivisions", YEARS[0]) or {}).get("states", {}))
        gather(pool, [(f"/api/state/{s}/counties.geojson", y) for s in states for y in YEARS], "counties")
        gather(pool, [(f"/api/swing/{s}/geography", "2026") for s in states], "swing maps")
        other = ("municipalities", "precincts", "districts", "state-house-districts", "voter-registration", "demographics", "early-vote")
        gather(pool, [(f"/api/state/{s}/{name}.geojson", "2026") for name in other for s in states], "towns, precincts and other state layers")
        offices = (("HOUSE", "2026"), ("HOUSE_SPECIAL", "2026"), ("HOUSE", "2028"))
        listed = gather(pool, [(f"/api/state/{s}/districts/geometry.geojson?office_type={o}{extra}", y) for s in states for o, y in offices for extra in ("", "&overview=true")], "House districts")
        pieces = []
        for url, year, document in listed:
            if "overview" in url:
                continue
            state, office = url.split("/")[3], url.split("office_type=")[1]
            for feature in document["features"]:
                district = feature["properties"].get("fips")
                if not district:
                    continue
                pieces.append((f"/api/state/{state}/district/{district}/counties.geojson?office_type={office}", year))
                if state in municipal:
                    pieces.append((f"/api/state/{state}/municipalities.geojson?district={district}", year))
        gather(pool, sorted(set(pieces)), "House district pieces")
        chambers = gather(pool, [(f"/api/state/{s}/legislature/{c}/geometry.geojson", "2026") for s in states for c in ("upper", "lower")], "legislative districts")
        towns = []
        for url, year, document in chambers:
            state, chamber = url.split("/")[3], url.split("/")[5]
            for feature in document["features"]:
                district = feature.get("id") or feature.get("properties", {}).get("id")
                if district is None:
                    continue
                path = f"/api/state/{state}/legislature/{chamber}/district/{urllib.request.quote(str(district), safe='')}/counties.geojson"
                towns.append((path, year))
                if state in municipal:
                    towns.append((path + "?subdivision=MUNICIPALITY", year))
        gather(pool, towns, "legislative district pieces")
    print(f"{len(failures)} requests failed" + ("".join("\n  " + f for f in failures[:20])), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--base", help="a running copy of the site, e.g. http://127.0.0.1:8000")
    parser.add_argument("--extra", type=Path, nargs="*", default=[], help="folders of {key: geometry} files")
    args = parser.parse_args(argv)
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit(f"{args.out} is not empty: choose a new folder")
    store = Store(args.out)
    from_files(store)
    for folder in args.extra:
        before = len(store.seen)
        for path in sorted(folder.glob("*.json")):
            store.add(load(path))
        print(f"{folder}: {len(store.seen) - before} new shapes", flush=True)
    if args.base:
        from_site(store, args.base.rstrip("/"))
    store.flush()
    print(f"{len(store.seen)} distinct shapes in {store.files} files", flush=True)


if __name__ == "__main__":
    sys.exit(main())
