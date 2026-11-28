"""Builds app/static/data/elsalvador_candidates.json (and candidate photos) for the 28 February 2027 Salvadoran
presidential election from English Wikipedia's "2027 Salvadoran presidential election" article.

Source: the article's election infobox, which lists each nominated ticket (`candidateN`, `partyN`,
`running_mateN`). Nothing is hardcoded: whoever the infobox lists when this runs is shown (re-run as the field
changes; the TSE's official registration period runs 1 October - 19 November 2026, so the list can still change).
Each party's colour comes from Wikipedia's {{party color}} template, and a photo from the candidate's own article
image (MediaWiki pageimages) saved under app/static/images/elsalvador_candidates/; a candidate with no article
has no photo and the app shows its standard placeholder.

Usage: python -m ingestion.build_elsalvador_candidates
"""
from __future__ import annotations

import re
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, leader_photos, party_colors
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "elsalvador_candidates.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "elsalvador_candidates"
PHOTO_URL = "/static/images/elsalvador_candidates"
PAGE = "2027 Salvadoran presidential election"
SOURCE_URL = "https://en.wikipedia.org/wiki/2027_Salvadoran_presidential_election"


def _link(value: str) -> tuple[str | None, str]:
    """(article title or None, display name) of a `[[Title|Name]]`, `{{ill|Name|es}}` or plain-text value."""
    value = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", value).strip()
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", value)
    if m:
        title = m.group(1).strip()
        return title, (m.group(2) or re.sub(r"\s*\(.*?\)\s*$", "", title)).strip()
    ill = re.search(r"\{\{ill\|([^|}]+)", value)
    return None, (ill.group(1) if ill else re.sub(r"<[^>]*>|\{\{[^}]*\}\}|'''|''", "", value)).strip()


def parse_infobox(wikitext: str) -> list[dict]:
    fields = dict(re.findall(r"^\|\s*(\w+)\s*=[ \t]*([^\n]*)$", wikitext, re.M))
    out = []
    for i in range(1, 20):
        raw = fields.get(f"candidate{i}", "").strip()
        if not raw:
            break
        title, name = _link(raw)
        party_title, party_name = _link(fields.get(f"party{i}", ""))
        out.append({
            "name": name, "wikiTitle": title,
            "party": party_name, "partyTitle": party_title or party_name,
            "runningMate": _link(fields.get(f"running_mate{i}", ""))[1] or None,
        })
    return out


def main() -> None:
    text = fetch_wikitext(PAGE)
    if not text:
        raise RuntimeError("could not fetch the article")
    candidates = parse_infobox(text)
    if not candidates:
        raise RuntimeError("no candidates parsed; keeping the existing elsalvador_candidates.json")
    colors = party_colors(sorted({c["partyTitle"] for c in candidates}))
    photos = leader_photos({c["wikiTitle"]: c["name"] for c in candidates if c["wikiTitle"]}, PHOTO_DIR, PHOTO_URL)
    for c in candidates:
        c["color"] = colors.get(c["partyTitle"], NEUTRAL)
        del c["partyTitle"]
        c["photo"] = photos.get(c["wikiTitle"]) if c["wikiTitle"] else None
        del c["wikiTitle"]
    atomic_write_json(OUT, {"sourceUrl": SOURCE_URL, "candidates": candidates})
    print(f"Wrote elsalvador_candidates.json ({len(candidates)} candidates, {sum(1 for c in candidates if c['photo'])} photos)")


if __name__ == "__main__":
    main()
