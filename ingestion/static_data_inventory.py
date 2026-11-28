"""Inventory of the runtime data under app/static/data (CODEBASE_AUDIT.md A25).

The directory is git-ignored (the broad `data/` pattern) and ~120 MB, so a clean checkout cannot run the app; WHICH of these files are shipped as release artifacts, rebuilt
from sources, or committed is an owner decision (size, licensing, regeneration). This tool gives that decision its facts, without changing anything:

  * every file: size, SHA-256, whether the page templates reference it (STATIC_DATA_VERSIONS in map.html), and which ingestion/app code names it (the likely builder);
  * files nothing in the code names (orphans or hand-placed inputs) and files a template needs that do not exist (a broken release);
  * license / source sidecar files that sit beside data (e.g. *_LICENSE.txt, *_sources.json), so licensed assets are not shipped without their notice.

Usage: python -m ingestion.static_data_inventory [--write]     (writes ingestion/static_data_inventory.json; without --write it only prints the summary)
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
TEMPLATE = ROOT / "app" / "templates" / "map.html"
OUTPUT = ROOT / "ingestion" / "static_data_inventory.json"
SEARCH_DIRS = ("ingestion", "app")
SIDECAR = re.compile(r"(_LICENSE|_sources|_SOURCES|LICENSE|README)", re.IGNORECASE)


def referenced_by_template() -> set[str]:
    text = TEMPLATE.read_text(encoding="utf-8")
    block = re.search(r"STATIC_DATA_VERSIONS\s*=\s*\{(.*?)\};", text, re.DOTALL)
    return set(re.findall(r'"([^"]+)"\s*:\s*"\{\{\s*static_version\(', block.group(1))) if block else set()


def code_index() -> dict[str, list[str]]:
    """file name -> source files that mention it (quoted exactly), from ingestion/ and app/ (excluding static assets and tests)."""
    names = {p.name for p in DATA.rglob("*") if p.is_file() and ".generations" not in p.parts}
    found: dict[str, list[str]] = {n: [] for n in names}
    for folder in SEARCH_DIRS:
        for path in (ROOT / folder).rglob("*"):
            if path.suffix not in (".py", ".js", ".html") or "static" in path.relative_to(ROOT).parts[:3] and path.suffix != ".js" or "__pycache__" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for name in names:
                if name in text:
                    found[name].append(path.relative_to(ROOT).as_posix())
    return found


def build_inventory() -> dict:
    templated = referenced_by_template()
    index = code_index()
    files = []
    for path in sorted(p for p in DATA.rglob("*") if p.is_file() and ".generations" not in p.parts):
        rel = path.relative_to(DATA).as_posix()
        data = path.read_bytes()
        mentions = index.get(path.name, [])
        builders = [m for m in mentions if m.startswith("ingestion/") or m.startswith("app/services/")]
        files.append({
            "path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "template_version_listed": rel in templated,
            "mentioned_by": mentions[:6], "likely_builders": builders[:4], "is_license_or_source_note": bool(SIDECAR.search(path.name)),
        })
    paths = {f["path"] for f in files}
    # STATIC_DATA_VERSIONS also lists files outside data/ (flags, images) and Jinja-templated names; only a plain name that exists nowhere under app/static counts as missing.
    missing = sorted(t for t in templated - paths if "{{" not in t and not (ROOT / "app" / "static" / t).exists())
    return {
        "generated_for": "owner decision on which data ships (release artifact, rebuild from sources, or commit)",
        "files": files,
        "template_files_missing": missing,
        "no_code_mentions": [f["path"] for f in files if not f["mentioned_by"] and not f["template_version_listed"] and not f["is_license_or_source_note"]],
        # Many builders compose names with f-strings (leg_{key}_units.geojson), so "not named literally" means "check the builders", not "orphan".
        "not_named_literally_by_a_builder": [f["path"] for f in files if not f["likely_builders"] and not f["is_license_or_source_note"]],
        "totals": {"files": len(files), "bytes": sum(f["bytes"] for f in files)},
    }


def main(argv: list[str]) -> int:
    inventory = build_inventory()
    t = inventory["totals"]
    print(f"{t['files']} files, {t['bytes'] / 1e6:.1f} MB under app/static/data")
    print(f"  listed in the page's STATIC_DATA_VERSIONS but missing on disk: {len(inventory['template_files_missing'])} {inventory['template_files_missing'][:5]}")
    print(f"  not named literally by any builder/service (f-string-built names, hand-placed or downloaded once): {len(inventory['not_named_literally_by_a_builder'])}")
    print(f"  named by no code and no template: {len(inventory['no_code_mentions'])}")
    if "--write" in argv:
        OUTPUT.write_text(json.dumps(inventory, indent=1), encoding="utf-8")
        print(f"wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
