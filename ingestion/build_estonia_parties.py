"""Builds app/static/data/estonia_parties.json (and leader photos) for the parties Estonia's polling table lists.

Which parties are polled comes from the polling page's own 2026 table headers (app/services/estonia_polling_client.party_targets); for
each, the party's own English Wikipedia article supplies its name and leader (infobox), Wikipedia's {{party color}} template its colour,
and the leader's article image is saved under app/static/images/estonia_candidates/. Same method as ingestion/build_italy_parties.py
(whose helpers it reuses). Nothing is hardcoded: a party that joins the polls, or changes leader, shows up on the next run. A party
with no leader photo gets the standard placeholder; with no resolvable colour, neutral grey.

Usage: python -m ingestion.build_estonia_parties
"""
from __future__ import annotations

import re
from pathlib import Path

import requests

from app.services import estonia_polling_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, article_texts, co_leaders, leader_photos, party_colors, party_name
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "estonia_parties.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "estonia_candidates"
LEADER_FIELDS = ("leader", "chairman", "chairperson", "leader1_name", "leader2_name", "president")
API = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
LEADER_TEMPLATE = "{{Political party data|chairperson}}"


def expand_leader_template(text: str, title: str) -> str:
    """Several Estonian parties' infoboxes read their leader from `{{Political party data|chairperson}}` (Wikidata-backed); expand it
    through the MediaWiki API so the infobox parser sees the person's linked name, as for a party that writes the link itself. Plain,
    unlinked names are handled by infobox_leaders."""
    if LEADER_TEMPLATE in text:
        resp = requests.get(API, params={"action": "expandtemplates", "text": LEADER_TEMPLATE, "title": title, "prop": "wikitext", "format": "json"},
                            headers=HEADERS, timeout=60)
        resp.raise_for_status()
        text = text.replace(LEADER_TEMPLATE, resp.json().get("expandtemplates", {}).get("wikitext", ""))
    return text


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
        plain = re.sub(r"<[^>]*>|\{\{[^}]*\}\}|'''|''|\[\[|\]\]", "", re.sub(r"<br\s*/?>", ", ", value)).strip(" ,")
        if plain and not people:     # names with no article link: shown (at most two), but there is no photo to find
            names = [n.strip() for n in plain.split(",") if n.strip()]
            return [] if plain.lower() == "collective leadership" else [(None, n) for n in names[:2]]
    return []



def main() -> None:
    text = fetch_wikitext(client.PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the Estonian polling page")
    targets = client.party_targets(text)
    articles = article_texts(list(targets.values()))
    colors = party_colors(list(targets.values()))
    leaders = {a: infobox_leaders(expand_leader_template(articles.get(t, ""), t)) for a, t in targets.items()}
    photos = leader_photos({t: n for ls in leaders.values() for t, n in ls if t}, photo_dir=PHOTO_DIR,
                           url_prefix="/static/images/estonia_candidates")
    parties = [{
        "abbr": abbr, "name": party_name(articles.get(title, ""), title), "target": title,
        "color": colors.get(title, NEUTRAL),
        "leader": " & ".join(n for _t, n in leaders[abbr]) or None,
        "photo": photos.get(leaders[abbr][0][0]) if leaders[abbr] and leaders[abbr][0][0] else None,
        "coLeaders": co_leaders(leaders[abbr], photos),
    } for abbr, title in targets.items()]
    complete = [p for p in parties if p["color"] != NEUTRAL]       # a party with no single leader (collective leadership) is shown by name
    if not parties or len(complete) < len(parties) / 2:
        raise RuntimeError("too few parties resolved (leader + colour); keeping the existing estonia_parties.json")
    atomic_write_json(OUT, {"sourceUrl": client.SOURCE_URL, "parties": parties})
    print(f"Wrote estonia_parties.json ({len(parties)} parties, {sum(1 for p in parties if p['photo'])} leader photos)")


if __name__ == "__main__":
    main()
