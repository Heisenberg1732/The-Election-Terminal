"""Builds app/static/data/switzerland_parties.json (and leader photos) for the main parties in Switzerland's federal election of 24 October 2027.

Which parties: the "Contesting parties" table of English Wikipedia's "2023 Swiss federal election" article (the parties of the Federal Assembly;
there is no 2027 article yet), keeping those with at least MIN_VOTE_PCT of the 2019 vote. For each, the party's own article supplies the colour
(Wikipedia's {{party color}} template) and its CURRENT leader(s) (infobox), whose article image is saved under
app/static/images/switzerland_candidates/ (the table's own "Leader(s)" column is as of 2023 and is not used). Several leaders are shown together
(each with their own portrait); a leader without an image gets the standard placeholder. No opinion polling for 2027 exists on Wikipedia yet, so
none is collected.

Usage: python -m ingestion.build_switzerland_parties
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from app.services.france_polling_client import parse_grid
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, article_texts, co_leaders, leader_photos, party_colors, party_name
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "switzerland_parties.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "switzerland_candidates"
PAGE_TITLE = "2023 Swiss federal election"
SOURCE_URL = "https://en.wikipedia.org/wiki/2023_Swiss_federal_election"
MIN_VOTE_PCT = 2.0
LEADER_FIELDS = ("leader", "chairman", "chairperson", "president", "leader1_name")


def infobox_leaders(text: str) -> list[tuple[str | None, str]]:
    """[(article title, display name)] of the party's current leader(s): the first of leader / chairman / president / leader1_name that has a
    value (a value may continue on the following lines, e.g. two co-presidents), at most two people."""
    for field in LEADER_FIELDS:
        m = re.search(rf"^\|[ \t]*{field}[ \t]*=[ \t]*(\S.*?)(?=\n\s*\||\n\}}\}}|\Z)", text, re.M | re.S)
        if not m:
            continue
        value = re.sub(r"<ref[^>]*>.*?(?:</ref>|$)|<ref[^>]*/>", "", m.group(1), flags=re.S)
        people = [(a.strip(), (b or re.sub(r"\s*\(.*?\)\s*$", "", a)).strip())
                  for a, b in re.findall(r"(?<!\()\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", value)]
        if people:
            return people[:2]
    return []


# Condensed names as commonly used in English (the table's bold cell lists the German / French / Italian forms, e.g. "DM / LC / AdC").
ABBR_OVERRIDES = {"DM": "Centre", "GRÜNE": "Greens", "glp": "GLP"}


def retry(fn, attempts: int = 6):
    for i in range(attempts):
        try:
            return fn()
        except Exception:                      # network resets happen; the build is retried a few times before giving up
            if i == attempts - 1:
                raise
            time.sleep(5 * (i + 1))


def parse_parties(wikitext: str) -> list[dict]:
    i = wikitext.find("==Contesting parties==")
    j = wikitext.find("== Candidates ==", i)
    section = wikitext[i:j]
    out = []
    for is_header, cells in parse_grid(section[section.find("{|"): section.rfind("|}") + 2]):
        if is_header or len(cells) < 7:
            continue
        pct = re.search(r"(\d+)[.,](\d)", cells[6])
        link = re.search(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", cells[2])
        bold = re.sub(r"'''", "", cells[1]).strip()
        if not pct or not link or not bold:
            continue
        first = re.split(r"\s*/\s*", bold)[0].strip()
        out.append({"title": link.group(1).strip(), "abbr": ABBR_OVERRIDES.get(first, first), "pct2019": float(f"{pct.group(1)}.{pct.group(2)}")})
    return [p for p in out if p["pct2019"] >= MIN_VOTE_PCT]


def main() -> None:
    text = retry(lambda: fetch_wikitext(PAGE_TITLE))
    if not text:
        raise RuntimeError("could not fetch the 2023 Swiss federal election article")
    rows = parse_parties(text)
    if len(rows) < 5:
        raise RuntimeError(f"only {len(rows)} parties found; keeping the existing switzerland_parties.json")
    titles = [r["title"] for r in rows]
    articles = retry(lambda: article_texts(titles))
    colors = retry(lambda: party_colors(titles))
    leaders = {t: infobox_leaders(articles.get(t, "")) for t in titles}
    photos = retry(lambda: leader_photos({t: n for ls in leaders.values() for t, n in ls if t}, photo_dir=PHOTO_DIR,
                                         url_prefix="/static/images/switzerland_candidates"))
    parties = [{
        "abbr": r["abbr"], "name": party_name(articles.get(r["title"], ""), r["title"]), "target": r["title"], "color": colors.get(r["title"], NEUTRAL),
        "leader": " & ".join(n for _t, n in leaders[r["title"]]) or None,
        "photo": photos.get(leaders[r["title"]][0][0]) if leaders[r["title"]] and leaders[r["title"]][0][0] else None,
        "coLeaders": co_leaders(leaders[r["title"]], photos),
    } for r in rows]
    atomic_write_json(OUT, {"sourceUrl": SOURCE_URL, "parties": parties})
    print(f"Wrote switzerland_parties.json ({len(parties)} parties, {sum(1 for p in parties if p['photo'])} leader photos)")


if __name__ == "__main__":
    main()
