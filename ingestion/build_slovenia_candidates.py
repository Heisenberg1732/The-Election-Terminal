"""Builds app/static/data/slovenia_candidates.json: the declared candidates for Slovenia's next presidential election (due by October 2027).

Source: the "Declared" candidates table of English Wikipedia's "2027 Slovenian presidential election" article (name, experience, when the
campaign was announced). People the media only speculate about are NOT listed, and the sitting president is listed only once she declares.
Each candidate's own article image is saved under app/static/images/slovenia_candidates/ (a candidate with none gets the standard
placeholder). No opinion polling for this election exists on Wikipedia yet, so none is collected.

Usage: python -m ingestion.build_slovenia_candidates
"""
from __future__ import annotations

import re
from pathlib import Path

from app.services.france_polling_client import parse_grid
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import leader_photos
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "slovenia_candidates.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "slovenia_candidates"
PAGE_TITLE = "2027 Slovenian presidential election"
SOURCE_URL = "https://en.wikipedia.org/wiki/2027_Slovenian_presidential_election"


def plain(cell: str) -> str:
    cell = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>|\{\{[^}]*\}\}", "", cell, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|'''|''|<[^>]*>", lambda m: m.group(1) or "", cell)).strip()


def parse_declared(wikitext: str) -> list[dict]:
    start = wikitext.find("=== Declared ===")
    end = wikitext.find("====", start + 20)
    section = wikitext[start:end]
    out = []
    for is_header, cells in parse_grid(section[section.find("{|"): section.rfind("|}") + 2]):
        if is_header or len(cells) < 4:
            continue
        link = re.search(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", cells[0])
        out.append({"name": plain(cells[0]), "title": link.group(1).strip() if link else None, "experience": plain(cells[2]), "announced": plain(cells[3])})
    return out


def main() -> None:
    text = fetch_wikitext(PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the Slovenian presidential election article")
    candidates = parse_declared(text)
    if not candidates:
        raise RuntimeError("no declared candidates parsed; keeping the existing slovenia_candidates.json")
    photos = leader_photos({c["title"]: c["name"] for c in candidates if c["title"]}, photo_dir=PHOTO_DIR, url_prefix="/static/images/slovenia_candidates")
    atomic_write_json(OUT, {"sourceUrl": SOURCE_URL, "candidates": [
        {"name": c["name"], "experience": c["experience"], "announced": c["announced"], "photo": photos.get(c["title"]) if c["title"] else None,
         "color": "#8a8f98"} for c in candidates]})
    print(f"Wrote slovenia_candidates.json ({len(candidates)} declared candidates)")


if __name__ == "__main__":
    main()
