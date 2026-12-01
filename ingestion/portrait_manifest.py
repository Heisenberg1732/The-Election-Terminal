"""The portrait asset/provenance manifest (improvements.txt, WORLD ELECTION PORTRAITS, section 7): the one shared contract between the portrait pipeline and every country builder.

ingestion/portrait_manifest.json has two parts:

  "assets"  -- every approved portrait file by its public /static path: where it came from, rights status, hash, dimensions, recipe/crop version, approval time and rollback history. Existing pre-manifest
               files are registered as `legacy_approved` (they are the working, displayed assets); their source and rights are recorded as UNRECORDED, never invented. A file listed here is PROTECTED: a routine
               roster refresh (build_italy_parties.leader_photos and every builder that reuses it, France's fetch_photos, ...) must not overwrite or relink it to an unprocessed thumbnail.
  "people"  -- the neutral, election-independent identity of a person with a processed portrait: stable id, names/aliases, Wikidata id when verified, the verified source file (Commons title, author,
               licence, original hash/dimensions), the canonical derivative path, the crop recipe and any reviewed override. The election-specific party/role/colour is NOT stored here: the renderer keeps
               choosing the colour behind the transparent cutout from the current election's own palette.

Writes are atomic. Nothing in this module reads the network.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from datetime import datetime, timezone
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "ingestion" / "portrait_manifest.json"
STATIC = ROOT / "app" / "static"
APPROVED_STATUSES = {"approved", "legacy_approved"}
UNRECORDED = "unrecorded (asset predates the manifest)"


@lru_cache(maxsize=1)
def _studio_paths(path: str, modified_ns: int, size: int) -> frozenset[str]:
    """Cache reviewed real portraits; refresh on manifest changes."""
    data = load(Path(path))
    return frozenset(url for url, asset in data["assets"].items()
                     if asset.get("status") in APPROVED_STATUSES
                     and (asset.get("studio_approved") is True or asset.get("portrait_approved") is True)
                     and asset.get("photographic") is True)


def is_verified_portrait(url: str | None, manifest: dict | None = None) -> bool:
    """Protect reviewed photographic portraits, including approved even outdoor light."""
    if not url or not url.startswith("/static/"):
        return False
    base = url.split("?", 1)[0]
    if manifest is not None:
        asset = manifest.get("assets", {}).get(base, {})
        return (asset.get("status") in APPROVED_STATUSES
                and (asset.get("studio_approved") is True or asset.get("portrait_approved") is True)
                and asset.get("photographic") is True)
    try:
        stamp = MANIFEST_PATH.stat()
        return base in _studio_paths(str(MANIFEST_PATH), stamp.st_mtime_ns, stamp.st_size)
    except OSError:
        return False


def is_verified_studio_photo(url: str | None, manifest: dict | None = None) -> bool:
    """Compatibility name for existing importers; use is_verified_portrait in new code."""
    return is_verified_portrait(url, manifest)


@lru_cache(maxsize=1)
def _centered_paths(path: str, modified_ns: int, size: int) -> frozenset[str]:
    data = load(Path(path))
    return frozenset(url for url, asset in data['assets'].items()
                     if asset.get('status') in APPROVED_STATUSES and asset.get('centering_approved') is True)


def is_reviewed_centered_photo(url: str | None) -> bool:
    """Keep reviewed framing without claiming that legacy reuse rights are known."""
    if not url or not url.startswith('/static/'):
        return False
    try:
        stamp = MANIFEST_PATH.stat()
        return url.split('?', 1)[0] in _centered_paths(str(MANIFEST_PATH), stamp.st_mtime_ns, stamp.st_size)
    except OSError:
        return False


def load(path: Path = MANIFEST_PATH) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("version", 1)
    data.setdefault("assets", {})
    data.setdefault("people", {})
    return data


def save(manifest: dict, path: Path = MANIFEST_PATH) -> None:
    atomic_write_json(path, manifest)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_of(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


# ---- legacy registration -------------------------------------------------------------------------------------------------------------------------------------
def register_legacy(manifest: dict, inventory: dict) -> int:
    """Registers every existing, measured-good local cutout from a portrait_inventory as `legacy_approved` (idempotent; never downgrades or overwrites an existing entry). Returns how many were added."""
    added = 0
    for path, info in inventory.get("assets", {}).items():
        if info.get("class") != "approved_cutout" or path in manifest["assets"]:
            continue
        manifest["assets"][path] = {
            "status": "legacy_approved", "class": info["class"], "sha256": info.get("sha256"), "width": info.get("width"), "height": info.get("height"),
            "source": UNRECORDED, "rights": UNRECORDED, "recipe": "legacy", "registered_at": now_iso(),
        }
        added += 1
    return added


# ---- the guard builders call ----------------------------------------------------------------------------------------------------------------------------------
def to_static_path(file_path: Path, static: Path = STATIC) -> str | None:
    try:
        return "/static/" + file_path.resolve().relative_to(static.resolve()).as_posix()
    except ValueError:
        return None


def is_protected(file_path: Path, manifest: dict | None = None, static: Path = STATIC) -> bool:
    """True when this file is an approved asset in the manifest: builders must keep it and its references."""
    manifest = manifest if manifest is not None else load()
    static_path = to_static_path(file_path, static)
    entry = manifest["assets"].get(static_path) if static_path else None
    return bool(entry and entry.get("status") in APPROVED_STATUSES)


def approved_for(photo_dir: Path, slug: str, url_prefix: str, manifest: dict | None = None, static: Path = STATIC) -> str | None:
    """The public path of this person's APPROVED portrait in `photo_dir`, if there is one (<slug>.png first, then any other extension), else None. A builder calls this before downloading a thumbnail:
    when it returns a path the builder keeps it and skips the download."""
    manifest = manifest if manifest is not None else load()
    candidates = [photo_dir / f"{slug}{ext}" for ext in (".png", ".webp", ".jpg", ".jpeg")]
    for candidate in candidates:
        if candidate.exists() and is_protected(candidate, manifest, static):
            return f"{url_prefix}/{candidate.name}"
    # A saved photo that an approved cutout was made from (the manifest's `upgrades`) is kept too: downloading the person's current picture over it
    # would replace the reviewed source with whatever the article shows today.
    for candidate in candidates:
        replacement = manifest.get("upgrades", {}).get(f"{url_prefix}/{candidate.name}")
        if replacement and manifest["assets"].get(replacement, {}).get("status") in APPROVED_STATUSES:
            return replacement
    return None


# ---- people / publication ---------------------------------------------------------------------------------------------------------------------------------------
def person_id(country: str, name: str, qid: str | None = None) -> str:
    """A stable id: the Wikidata item when verified, otherwise country + slug of the native name. A slug alone is a search aid and is never trusted across countries."""
    import re

    if qid:
        return qid
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").lower()
    return f"{country.lower()}-{slug}"


def publish(manifest: dict, *, pid: str, names: list[str], qid: str | None, evidence: str, source: dict, rights: dict, static_path: str, derivative: Path,
            recipe: dict, quality: dict, previous_path: str | None = None) -> None:
    """Records an accepted portrait: person identity (with the evidence that verified it), the source file's provenance and rights, the derivative's hash and the recipe, and keeps the previous approved
    asset (if any) in the history for rollback. The derivative file must already be in place."""
    person = manifest["people"].setdefault(pid, {"names": names, "wikidata": qid, "history": []})
    person["names"] = sorted(set(person.get("names", [])) | set(names))
    person["wikidata"] = qid or person.get("wikidata")
    person["identity"] = {"verified": True, "evidence": evidence, "verified_at": now_iso()}
    if previous_path or person.get("canonical"):
        person["history"].append({"path": previous_path or person.get("canonical"), "replaced_at": now_iso()})
    person["canonical"] = static_path
    person["source"] = source
    person["rights"] = rights
    person["recipe"] = recipe
    person["quality"] = quality
    manifest["assets"][static_path] = {
        "status": "approved", "class": "approved_cutout", "sha256": sha256_of(derivative), "width": quality.get("width"), "height": quality.get("height"), "person": pid,
        "source": source.get("file_page") or source.get("url"), "rights": rights.get("license"), "recipe": recipe.get("version"), "approved_at": now_iso(),
    }


def rollback(manifest: dict, pid: str) -> str | None:
    """Points the person back at the previously approved asset recorded in their history; returns that path (the caller restores/relinks the file) or None."""
    person = manifest["people"].get(pid)
    if not person or not person.get("history"):
        return None
    previous = person["history"].pop()
    if person.get("canonical") in manifest["assets"]:
        manifest["assets"][person["canonical"]]["status"] = "rolled_back"
    person["canonical"] = previous["path"]
    return previous["path"]


# ---- lookups used by country adapters -------------------------------------------------------------------------------------------------------------------------
def canonical_for(name: str | None, manifest: dict | None = None) -> str | None:
    """The approved canonical portrait path for a person known by this exact display name, or None. A name is only a lookup key here: the manifest entry it finds was verified against a Wikidata id."""
    if not name:
        return None
    manifest = manifest if manifest is not None else load()
    for person in manifest["people"].values():
        if name in person.get("names", []) and person.get("canonical") and manifest["assets"].get(person["canonical"], {}).get("status") in APPROVED_STATUSES:
            return person["canonical"]
    return None


def credits(manifest: dict | None = None) -> list[dict]:
    """Attribution records for every approved person's portrait, for the credits/FAQ page (no labels are added to candidate rows)."""
    manifest = manifest if manifest is not None else load()
    rows = []
    for pid, person in sorted(manifest["people"].items()):
        asset = manifest["assets"].get(person.get("canonical") or "", {})
        if asset.get("status") not in APPROVED_STATUSES:
            continue
        rights = person.get("rights") or {}
        source = person.get("source") or {}
        rows.append({"person": (person.get("names") or [pid])[0], "id": pid, "author": rights.get("author"), "license": rights.get("license"), "license_url": rights.get("license_url"),
                     "source_page": source.get("file_page"), "modification": rights.get("modification_notice")})
    return rows


# ---- reference upgrades ---------------------------------------------------------------------------------------------------------------------------------------
def _canonical_by_name(manifest: dict | None = None) -> dict[str, str]:
    manifest = manifest if manifest is not None else load()
    out: dict[str, str] = {}
    for person in manifest["people"].values():
        path = person.get("canonical")
        if path and manifest["assets"].get(path, {}).get("status") in APPROVED_STATUSES:
            for name in person.get("names", []):
                out[name] = path
    return out


def upgrade_refs(data, upgrades: dict | None = None):
    """Rewrites every photo-like string in `data` (any JSON value) whose path has an approved cutout recorded in the manifest's `upgrades` map (old opaque path -> new cutout path). Returns (data, changed).
    Called by atomic_write_json for files published under app/static/data, so a builder that re-downloads an opaque thumbnail still ends up referencing the approved cutout."""
    if upgrades is None:
        upgrades = load().get("upgrades", {})
    keys = {"photo", "photoUrl", "photo_url", "image", "avatar", "photoPath"}
    changed = 0
    by_name = _canonical_by_name()

    def walk(node):
        nonlocal changed
        if isinstance(node, dict):
            # a person with no photo at all gets their approved portrait (matched by exact display name; the manifest entry was verified against a Wikidata id)
            if "photo" in node and not node["photo"]:
                who = node.get("leader") if isinstance(node.get("leader"), str) else node.get("name")
                if isinstance(who, str) and who in by_name and "abbr" not in node or (isinstance(node.get("leader"), str) and node["leader"] in by_name):
                    node["photo"] = by_name[who if who in by_name else node["leader"]]
                    changed += 1
            for k, v in node.items():
                if k in keys and isinstance(v, str):
                    base, _, query = v.partition("?")
                    if base in upgrades:
                        node[k] = upgrades[base] + (f"?{query}" if query else "")
                        changed += 1
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return data, changed


def upgrade_files(data_dir: Path | None = None) -> int:
    """One-off pass over the already-published static data files (count of files changed)."""
    data_dir = data_dir or STATIC / "data"
    upgrades = load().get("upgrades", {})
    files = 0
    for path in sorted(data_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        data, changed = upgrade_refs(data, upgrades)
        if changed:
            atomic_write_json(path, data)
            files += 1
    return files
