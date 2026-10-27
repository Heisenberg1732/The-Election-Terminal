"""Stage A of the world-election portraits plan (improvements.txt, WORLD ELECTION PORTRAITS): a READ-ONLY inventory of every portrait the program references and the actual state of each asset.

Nothing here writes into app/static, imports rembg or touches the network: it reads the data files, the database and map_app.js, opens the referenced image files with Pillow and classifies them. Output goes to
data/portrait_inventory.json (full records) and data/portrait_inventory.txt (the readable coverage report).

References come from three places (no single JSON shape is assumed):
  * every JSON under app/static/data: any string value at a key named photo / photoUrl / photo_url / image / avatar that is a /static path or an http(s) URL, with the neighbouring name/colour fields of the same
    object kept as context;
  * the database's Candidate.photo_url;
  * /static/images/... literals hard-coded in map_app.js.

Asset classes (a PNG extension or an RGBA mode alone proves nothing -- transparency is measured):
  approved_cutout  real transparency: background pixels AND subject pixels, corners clear
  fake_alpha       RGBA/LA/P with an alpha channel that is (almost) entirely opaque
  opaque           no alpha at all (a JPEG with its studio backdrop)
  low_res          shorter side under LOW_RES_PX
  broken           the reference does not resolve to a decodable local file
  remote           an http(s) URL rather than a local file (not yet downloaded)
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
DATA_DIR = STATIC / "data"
OUT_JSON = ROOT / "data" / "portrait_inventory.json"
OUT_TXT = ROOT / "data" / "portrait_inventory.txt"
PHOTO_KEYS = {"photo", "photoUrl", "photo_url", "image", "avatar", "photoPath"}
NAME_KEYS = ("name", "leader", "fullName", "candidate", "title")
COLOR_KEYS = ("color", "partyColor")
LOW_RES_PX = 150
TRANSPARENT_ALPHA = 16
APPROVED_MIN_TRANSPARENT = 0.08          # a cutout leaves a visible share of the canvas clear
FAKE_ALPHA_MAX_TRANSPARENT = 0.005
_JS_REF = re.compile(r"""["'`](/static/images/[A-Za-z0-9_./%-]+\.(?:png|jpe?g|webp|svg))["'`]""")


def _is_ref(value: object) -> bool:
    return isinstance(value, str) and (value.startswith("/static/") or value.startswith("http://") or value.startswith("https://"))


def collect_json_refs(data_dir: Path = DATA_DIR) -> list[dict]:
    """[{ref, file, path, name, color}] for every photo-like reference in the data files."""
    refs: list[dict] = []

    def walk(node, path: str, owner: dict | None, file: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                here = f"{path}.{key}" if path else key
                if key in PHOTO_KEYS and _is_ref(value):
                    name = next((node[k] for k in NAME_KEYS if isinstance(node.get(k), str)), None)
                    color = next((node[k] for k in COLOR_KEYS if isinstance(node.get(k), str)), None)
                    refs.append({"ref": value, "file": file, "path": here, "name": name, "color": color})
                else:
                    walk(value, here, node, file)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}[{index}]", owner, file)

    for path in sorted(data_dir.glob("*.json")):
        try:
            walk(json.loads(path.read_text(encoding="utf-8")), "", None, path.name)
        except (OSError, ValueError):
            continue
    return refs


def collect_js_refs(js_path: Path = STATIC / "js" / "map_app.js") -> list[dict]:
    try:
        text = js_path.read_text(encoding="utf-8")
    except OSError:
        return []
    return [{"ref": m.group(1), "file": js_path.name, "path": f"offset {m.start()}", "name": None, "color": None} for m in _JS_REF.finditer(text)]


def collect_db_refs() -> list[dict]:
    try:
        from app.db import SessionLocal
        from app.models.election import Candidate
    except Exception:
        return []
    db = SessionLocal()
    try:
        return [{"ref": c.photo_url, "file": "database:candidates", "path": f"candidate:{c.id}", "name": c.name, "color": None}
                for c in db.query(Candidate).filter(Candidate.photo_url.isnot(None)).all() if _is_ref(c.photo_url)]
    except Exception:
        return []
    finally:
        db.close()


def local_path(ref: str, static: Path = STATIC) -> Path | None:
    if not ref.startswith("/static/"):
        return None
    return static / ref[len("/static/"):].split("?")[0]


def analyze_file(path: Path) -> dict:
    """Measured facts about one image file; never raises."""
    try:
        raw = path.read_bytes()
    except OSError:
        return {"class": "broken", "reason": "missing file"}
    info: dict = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    if path.suffix.lower() == ".svg":
        return {**info, "class": "vector"}
    try:
        with Image.open(path) as im:
            im.load()
            width, height = im.size
            mode = im.mode
            info.update({"width": width, "height": height, "mode": mode})
            has_alpha = mode in ("RGBA", "LA", "PA") or (mode == "P" and "transparency" in im.info)
            if has_alpha:
                alpha = im.convert("RGBA").getchannel("A")
                histogram = alpha.histogram()
                total = width * height
                clear = sum(histogram[:TRANSPARENT_ALPHA])
                solid = sum(histogram[201:])
                corners = [alpha.getpixel(p) < TRANSPARENT_ALPHA for p in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1))]
                info.update({"transparent_fraction": round(clear / total, 4), "solid_fraction": round(solid / total, 4), "clear_corners": sum(corners)})
    except Exception as exc:                                       # corrupt, truncated or not an image
        return {**info, "class": "broken", "reason": f"undecodable: {type(exc).__name__}"}
    shorter = min(info["width"], info["height"])
    if "transparent_fraction" in info:
        if info["transparent_fraction"] <= FAKE_ALPHA_MAX_TRANSPARENT:
            info["class"] = "fake_alpha"
        elif info["transparent_fraction"] >= APPROVED_MIN_TRANSPARENT and info["solid_fraction"] > 0.05 and info["clear_corners"] >= 3:
            info["class"] = "approved_cutout"
        else:
            info["class"] = "needs_review_alpha"
    else:
        info["class"] = "opaque"
    if shorter < LOW_RES_PX:
        info["low_res"] = True
        if info["class"] in ("opaque", "approved_cutout"):
            info["class"] = "low_res" if info["class"] == "opaque" else info["class"]
    return info


def build_inventory(*, static: Path = STATIC, data_dir: Path = DATA_DIR, include_db: bool = True, js_path: Path | None = None) -> dict:
    refs = collect_json_refs(data_dir) + collect_js_refs(js_path or static / "js" / "map_app.js") + (collect_db_refs() if include_db else [])
    assets: dict[str, dict] = {}
    entries = []
    for ref in refs:
        local = local_path(ref["ref"], static)
        if local is None:
            analysis = {"class": "remote"}
            key = ref["ref"]
        else:
            key = ref["ref"].split("?")[0]
            if key not in assets:
                assets[key] = analyze_file(local)
            analysis = assets[key]
        entries.append({**ref, "asset": key, "class": analysis["class"]})
    # files on disk that nothing references (possibly stale; reported, never touched)
    referenced = {k for k in assets}
    on_disk = [f"/static/{p.relative_to(static).as_posix()}" for p in (static / "images").rglob("*") if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
               and any(part.endswith(("_candidates", "_leaders")) or part in ("vietnam", "us_2027_governor") for part in p.relative_to(static / "images").parts)]
    unreferenced = sorted(set(on_disk) - referenced)
    return {"references": entries, "assets": assets, "unreferenced": unreferenced}


def _country_of(ref: str) -> str:
    match = re.match(r"/static/images/([^/]+)/", ref)
    return match.group(1) if match else ("remote" if ref.startswith("http") else "other")


def report(inventory: dict) -> str:
    by_dir: dict[str, Counter] = defaultdict(Counter)
    for entry in inventory["references"]:
        by_dir[_country_of(entry["asset"])][entry["class"]] += 1
    unique_assets = Counter(a["class"] for a in inventory["assets"].values())
    lines = [
        "World election portraits -- coverage inventory (read-only)",
        f"{len(inventory['references'])} references -> {len(inventory['assets'])} distinct local files; {len(inventory['unreferenced'])} candidate/leader image files nothing references.",
        "Distinct local files by class: " + ", ".join(f"{k}={v}" for k, v in sorted(unique_assets.items())),
        "A reference count is not a count of people (a person appears in several files and views).",
        "",
        "By image folder (references): approved_cutout / fake_alpha / opaque / low_res / needs_review_alpha / broken / remote",
    ]
    for folder, counts in sorted(by_dir.items()):
        lines.append(f"  {folder:34s} " + " / ".join(str(counts.get(c, 0)) for c in ("approved_cutout", "fake_alpha", "opaque", "low_res", "needs_review_alpha", "broken", "remote")))
    broken = [e for e in inventory["references"] if e["class"] == "broken"]
    if broken:
        lines += ["", f"Broken references ({len(broken)}):"] + [f"  {e['asset']}  <- {e['file']} {e['path']}" for e in broken[:40]]
    return "\n".join(lines) + "\n"


def main() -> dict:
    inventory = build_inventory()
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(inventory, ensure_ascii=False, indent=1), encoding="utf-8")
    OUT_TXT.write_text(report(inventory), encoding="utf-8")
    print(report(inventory))
    return inventory


if __name__ == "__main__":
    main()
