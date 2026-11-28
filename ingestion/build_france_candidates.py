"""Builds app/static/data/france_candidates.json (and candidate photos) for the 2027 French presidential
election from English Wikipedia's "2027 French presidential election" article.

Source: the article's "Declared candidates" section -- one `=== Party ===` heading per party/group with a
bullet per declared candidate (`* '''[[Name]]''', offices held ...`). Nothing here is hardcoded: who is
declared, and under which party, is whatever that section lists when this script runs (re-run it as the
field changes). Photos come from the candidates' own Wikipedia article image (MediaWiki pageimages API),
saved under app/static/images/france_candidates/; a candidate with no article image has no photo and the
app shows its standard placeholder.

Usage: python -m ingestion.build_france_candidates
"""
from __future__ import annotations

import re
import time
import unicodedata
from pathlib import Path

import requests

from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "france_candidates.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "france_candidates"
PAGE = "2027 French presidential election"
SOURCE_URL = "https://en.wikipedia.org/wiki/2027_French_presidential_election"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}

# Display colours per party group named by the article's headings (a presentation choice, not election data).
PARTY_COLORS = {
    "National Rally": "#0d378a", "Horizons": "#1f9bd1", "The Republicans": "#1d4e9c", "Renaissance": "#f2c500",
    "Socialist Party and Place Publique": "#e4572e", "La France Insoumise": "#cc2443", "United Left": "#9b1c31",
    "Reconquête": "#5a3d2b", "French Communist Party": "#d00000", "Others": "#8a8f98",
}


# The article's catch-all heading is not a party name: show it as what it is.
PARTY_LABELS = {"Others": "Independent / other"}


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")


def parse_declared(wikitext: str) -> list[dict]:
    m = re.search(r"^==\s*Declared candidates\s*==\s*$", wikitext, re.M)
    if not m:
        raise RuntimeError("no 'Declared candidates' section found")
    rest = wikitext[m.end():]
    end = re.search(r"^==\s*[^=].*==\s*$", rest, re.M)
    section = rest[: end.start()] if end else rest
    out, party = [], None
    for line in section.split("\n"):
        h = re.match(r"^===\s*(.*?)\s*===\s*$", line)
        if h:
            party = h.group(1)
            continue
        b = re.match(r"^\*\s*'''\[\[([^\]|]+)(?:\|[^\]]*)?\]\]'''", line)
        if b and party:
            title = b.group(1).strip()
            name = re.sub(r"\s*\(.*?\)\s*$", "", title)
            out.append({"name": name, "wikiTitle": title, "party": PARTY_LABELS.get(party, party), "color": PARTY_COLORS.get(party, "#8a8f98")})
    return out


def fetch_photos(candidates: list[dict]) -> None:
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    for c in candidates:
        # An approved portrait (a processed cutout in the portrait manifest) is kept: a roster refresh must not replace it with a new opaque thumbnail.
        approved = portrait_manifest.canonical_for(c["name"]) or portrait_manifest.approved_for(PHOTO_DIR, slug(c["name"]), "/static/images/france_candidates")
        if approved:
            c["photo"] = approved
            continue
        r = requests.get("https://en.wikipedia.org/w/api.php", headers=HEADERS, timeout=60, params={
            "action": "query", "prop": "pageimages", "piprop": "thumbnail", "pithumbsize": 300,
            "titles": c["wikiTitle"], "format": "json", "redirects": 1})
        pages = (r.json().get("query") or {}).get("pages") or {}
        thumb = next((p.get("thumbnail", {}).get("source") for p in pages.values()), None)
        c["photo"] = None
        if thumb:
            img = requests.get(thumb, headers=HEADERS, timeout=60)
            if img.status_code == 200 and img.content:
                path = PHOTO_DIR / f"{slug(c['name'])}.jpg"
                path.write_bytes(img.content)
                c["photo"] = f"/static/images/france_candidates/{path.name}"
        time.sleep(0.3)


def main() -> None:
    text = fetch_wikitext(PAGE)
    if not text:
        raise RuntimeError("could not fetch the article")
    candidates = parse_declared(text)
    fetch_photos(candidates)
    atomic_write_json(OUT, {"sourceUrl": SOURCE_URL, "candidates": candidates})
    print(f"Wrote france_candidates.json ({len(candidates)} declared candidates, "
          f"{sum(1 for c in candidates if c['photo'])} photos)")


if __name__ == "__main__":
    main()
