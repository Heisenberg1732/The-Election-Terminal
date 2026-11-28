"""Builds app/static/data/poland_parties.json (and leader photos) for the parties Poland's polling table lists.

Which parties are polled comes from the polling page's own 2026 table headers (app/services/poland_polling_client.party_targets); for
each, the party's own English Wikipedia article supplies its name and leader (infobox), Wikipedia's {{party color}} template its colour,
and the leader's article image is saved under app/static/images/poland_candidates/. Same method as ingestion/build_italy_parties.py
(whose helpers it reuses). Nothing is hardcoded: a party that joins the polls, or changes leader, shows up on the next run. A party
with no leader photo gets the standard placeholder; with no resolvable colour, neutral grey.

Usage: python -m ingestion.build_poland_parties
"""
from __future__ import annotations

import re
from pathlib import Path

from app.services import poland_polling_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, article_texts, co_leaders, leader_photos, party_colors, party_name
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "poland_parties.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "poland_candidates"
LEADER_FIELDS = ("leader", "chairman", "chairperson", "leader1_name", "leader2_name", "president")


def infobox_leaders(text: str) -> list[tuple[str, str]]:
    """[(article title, display name)] of the party's leader(s) from its infobox: the first of leader / chairman / leader1_name / ...
    that has a value, at most two people (co-leaders), and only the first when the field lists people with their party in
    parentheses (a coalition's constituent leaders, e.g. "Donald Tusk (KO) | Michal Suchora (Z)")."""
    for field in LEADER_FIELDS:
        m = re.search(rf"^\|[ \t]*{field}[ \t]*=[ \t]*(\S[^\n]*)$", text, re.M)
        if not m:
            continue
        value = re.sub(r"<ref[^>]*>.*?(?:</ref>|$)|<ref[^>]*/>", "", m.group(1))
        people = [(a.strip(), (b or re.sub(r"\s*\(.*?\)\s*$", "", a)).strip())
                  for a, b in re.findall(r"(?<!\()\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", value)]
        if people:
            return people[:1] if "(" in value else people[:2]
        plain = re.sub(r"<[^>]*>|\{\{[^}]*\}\}|'''|''|\[\[|\]\]", "", value).strip()
        if plain and not people:     # a name with no article link: shown, but there is no photo to find
            return [(None, plain)]
    return []



def main() -> None:
    text = fetch_wikitext(client.PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the Polish polling page")
    targets = client.party_targets(text)
    articles = article_texts(list(targets.values()))
    colors = party_colors(list(targets.values()))
    leaders = {a: infobox_leaders(articles.get(t, "")) for a, t in targets.items()}
    photos = leader_photos({t: n for ls in leaders.values() for t, n in ls if t}, photo_dir=PHOTO_DIR,
                           url_prefix="/static/images/poland_candidates")
    parties = [{
        "abbr": abbr, "name": party_name(articles.get(title, ""), title), "target": title,
        "color": colors.get(title, NEUTRAL),
        "leader": " & ".join(n for _t, n in leaders[abbr]) or None,
        "photo": photos.get(leaders[abbr][0][0]) if leaders[abbr] and leaders[abbr][0][0] else None,
        "coLeaders": co_leaders(leaders[abbr], photos),
    } for abbr, title in targets.items()]
    complete = [p for p in parties if p["leader"] and p["color"] != NEUTRAL]
    if not parties or len(complete) < len(parties) / 2:
        raise RuntimeError("too few parties resolved (leader + colour); keeping the existing poland_parties.json")
    atomic_write_json(OUT, {"sourceUrl": client.SOURCE_URL, "parties": parties})
    print(f"Wrote poland_parties.json ({len(parties)} parties, {sum(1 for p in parties if p['photo'])} leader photos)")


if __name__ == "__main__":
    main()
