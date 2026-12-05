"""Is a new election map wired in everywhere an existing one is? Compares the program's mentions of two country maps and lists what the reference has that
the new one lacks:

  * files that mention the reference but not the new map (map_app.js hooks, templates, services, tests, ...);
  * style.css selectors for the reference's elements and classes with no counterpart for the new one;
  * element ids in map.html / base.html with no counterpart;
  * registrations: tables keyed by the map's name or ISO3 code (map key, background note, certification, ticker, calendar, ...).

A line of output is a question, not always a fault: a presidential map has no use for a reference's seat grid. Answer each one: add it, or say why not.

Usage:
  python scripts/election_parity.py gambia GMB "The Gambia" --like serbia SRB Serbia
  python scripts/election_parity.py taiwan TWN Taiwan --like denmark DNK Denmark --lines      (--lines also prints the reference's lines per file)
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEARCHED = ("app", "ingestion", "tests")
SKIPPED_PARTS = {"data", "__pycache__", "vendor", "node_modules", ".generations", "ak_raw", "wikipedia_cache", "territory_data", "election_backgrounds"}
SUFFIXES = {".py", ".js", ".html", ".css", ".json"}
SKIPPED_NAMES = {"static_data_inventory.json", "portrait_manifest.json", "portrait_credits.json", "international_portrait_review.json", "pollster_label_inventory.json"}


def sources() -> list[Path]:
    found = []
    for top in SEARCHED:
        for path in (ROOT / top).rglob("*"):
            if path.is_file() and path.suffix in SUFFIXES and path.name not in SKIPPED_NAMES and not SKIPPED_PARTS & set(path.relative_to(ROOT).parts[:-1]):
                found.append(path)
    return sorted(found)


def pattern(key: str, iso3: str, name: str) -> re.Pattern:
    """The map's own key (also inside identifiers: serbiaLayer, enterSerbiaFromWorld, SERBIA_CITIES), its ISO3 code and its name."""
    capital = key[:1].upper() + key[1:]
    return re.compile(rf"(?<![a-z]){re.escape(key)}(?![a-z])|{re.escape(capital)}(?![a-z])|(?<![A-Z]){re.escape(key.upper())}(?![A-Z])|\b{re.escape(iso3)}\b|\b{re.escape(name)}\b")


def own_file(path: Path, key: str) -> bool:
    return key in path.stem.lower()


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def missing_files(ref: tuple[str, str, str], new: tuple[str, str, str]) -> dict[str, list[tuple[int, str]]]:
    ref_pattern, new_pattern = pattern(*ref), pattern(*new)
    out = {}
    for path in sources():
        if own_file(path, ref[0]) or own_file(path, new[0]):
            continue                                                  # each map's own builders, clients, scripts and data
        text = read(path)
        if ref_pattern.search(text) and not new_pattern.search(text):
            out[path.relative_to(ROOT).as_posix()] = [(n, line.strip()[:170]) for n, line in enumerate(text.splitlines(), 1) if ref_pattern.search(line)]
    return out


def missing_selectors(ref_key: str, new_key: str) -> list[str]:
    css = "".join(read(p) for p in sorted((ROOT / "app" / "static" / "css").glob("*.css")))
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    def selectors(key: str) -> set[str]:
        found = set()
        for block in re.findall(r"([^{}]+)\{", css):
            for selector in block.split(","):
                if re.search(rf"[#.\-]{key}(?![a-z])", selector):
                    found.add(" ".join(selector.split()))
        return found

    have = selectors(new_key)
    return sorted(s for s in selectors(ref_key) if re.sub(rf"(?<=[#.\-]){ref_key}(?![a-z])", new_key, s) not in have)


def missing_ids(ref_key: str, new_key: str) -> list[str]:
    html = "".join(read(p) for p in sorted((ROOT / "app" / "templates").glob("*.html")))
    ids = set(re.findall(r'id="([^"]+)"', html))
    return sorted(i for i in ids if i.startswith(f"{ref_key}-") and f"{new_key}-{i[len(ref_key) + 1:]}" not in ids)


def missing_table_rows(ref: tuple[str, str, str], new: tuple[str, str, str]) -> list[str]:
    """Lines shaped like a table row or a list member for the reference, in files that mention the new map somewhere but have no such row for it."""
    shapes = {
        "provider or row keyed by the map's name": lambda key, iso3, name: rf'^\s*"?{key}"?\s*:',
        "row keyed by ISO3": lambda key, iso3, name: rf'^\s*"?{iso3}"?\s*:',
        "activeCountryMap branch": lambda key, iso3, name: rf'activeCountryMap\s*===?\s*"{key}"',
        "member of a list of maps": lambda key, iso3, name: rf'(?:Set\(\[|=\s*\[)[^\]]*"{key}"',
    }
    out = []
    for path in sources():
        if own_file(path, ref[0]) or own_file(path, new[0]) or path.suffix == ".json":
            continue
        text = read(path)
        if not pattern(*new).search(text):
            continue                                                  # already reported as a missing file
        for label, shape in shapes.items():
            rows = [n for n, line in enumerate(text.splitlines(), 1) if re.search(shape(*ref), line)]
            mine = [n for n, line in enumerate(text.splitlines(), 1) if re.search(shape(*new), line)]
            if len(rows) > len(mine):
                out.append(f"{path.relative_to(ROOT).as_posix()}: {label}: {len(rows)} for {ref[0]} (lines {', '.join(map(str, rows[:12]))}), {len(mine)} for {new[0]}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("new", nargs=3, metavar=("KEY", "ISO3", "NAME"))
    parser.add_argument("--like", nargs=3, metavar=("KEY", "ISO3", "NAME"), required=True)
    parser.add_argument("--lines", action="store_true")
    args = parser.parse_args()
    new, ref = tuple(args.new), tuple(args.like)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    files = missing_files(ref, new)
    sections = [
        (f"Files that mention {ref[2]} but not {new[2]}", [f"{name}  ({len(lines)} lines)" + ("".join(f"\n      {n}: {line}" for n, line in lines[:8]) if args.lines else "")
                                                          for name, lines in files.items()]),
        ("Style selectors without a counterpart", missing_selectors(ref[0], new[0])),
        ("Template element ids without a counterpart", missing_ids(ref[0], new[0])),
        ("Fewer rows or branches than the reference", missing_table_rows(ref, new)),
    ]
    total = 0
    for title, rows in sections:
        total += len(rows)
        print(f"\n== {title}: {len(rows)}")
        for row in rows:
            print(f"  - {row}")
    print(f"\n{total} to answer.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
