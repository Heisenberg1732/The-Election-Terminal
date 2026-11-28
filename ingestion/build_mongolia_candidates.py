"""Builds app/static/data/mongolia_candidates.json: the people English Wikipedia's "2027 Mongolian presidential election" article lists as
interested in contesting it (the election is expected in the first half of June 2027; no candidate has been registered yet -- a party with
seats in the State Great Khural nominates one, and registration comes later).

Parsed from the article's own candidate tables: each table sits under a party heading ("=== Democratic Party ===") and a status heading
("==== Declared Candidates ====" is, per the table's own caption, "individuals who have expressed an interest in running for party primary";
"==== Potential Candidate ===="). People the media merely speculate about, and people who declined, are NOT listed. A person's own article
image is saved under app/static/images/mongolia_candidates/ (a person with none gets the standard placeholder); the party's colour comes from
Wikipedia's {{party color}} template.

Usage: python -m ingestion.build_mongolia_candidates
"""
from __future__ import annotations

import re
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, leader_photos, party_colors
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "mongolia_candidates.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "mongolia_candidates"
PAGE_TITLE = "2027 Mongolian presidential election"
SOURCE_URL = "https://en.wikipedia.org/wiki/2027_Mongolian_presidential_election"
PARTY_ARTICLE = {                       # party heading -> its article (for the colour)
    "Democratic Party": "Democratic Party (Mongolia)",
    "Civil Will–Green Party": "Civil Will–Green Party",
}
STATUS_NOTE = {
    "Declared Candidates": "has expressed interest in the party's primary",
    "Potential Candidate": "potential candidate",
}


def parse(wikitext: str) -> list[dict]:
    out = []
    party = None
    status = None
    for block in re.split(r"(?m)^(?=={2,4}[^=].*?={2,4}\s*$)", wikitext):
        head = re.match(r"(={2,4})\s*(.*?)\s*\1\s*\n", block)
        if not head:
            continue
        level, title = len(head.group(1)), head.group(2)
        if level == 3:
            party, status = title, None
        elif level == 4:
            status = title
        if party in PARTY_ARTICLE and status in STATUS_NOTE and "{|" in block:
            for m in re.finditer(r"^!\s*scope=\"col\".*?\[\[([^\]|]+)\|.*?<small>([^<]+)</small>", block, re.M):
                out.append({"title": m.group(1).strip(), "name": m.group(2).strip(), "party": party, "status": status})
    return out


def main() -> None:
    text = fetch_wikitext(PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the Mongolian presidential election article")
    people = parse(text)
    if not people:
        raise RuntimeError("no candidates parsed; keeping the existing mongolia_candidates.json")
    colors = party_colors([PARTY_ARTICLE[p["party"]] for p in people])
    photos = leader_photos({p["title"]: p["name"] for p in people}, photo_dir=PHOTO_DIR, url_prefix="/static/images/mongolia_candidates")
    atomic_write_json(OUT, {"sourceUrl": SOURCE_URL, "candidates": [{
        "name": p["name"], "party": p["party"], "note": f"{p['party']} · {STATUS_NOTE[p['status']]}",
        "photo": photos.get(p["title"]), "color": colors.get(PARTY_ARTICLE[p["party"]], NEUTRAL)} for p in people]})
    print(f"Wrote mongolia_candidates.json ({len(people)} people)")


if __name__ == "__main__":
    main()
