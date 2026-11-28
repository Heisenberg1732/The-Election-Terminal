"""Builds app/static/data/andorra_parties.json (and leader photos) for the parties in Andorra's 2027 General Council election.

Source: the infobox of English Wikipedia's "2027 Andorran parliamentary election" article, which lists the main parties, each with its
leader (leader1/party1, leader2/party2, ...). For each party the article's own page (when it has one) supplies the colour (Wikipedia's
{{party color}} template) and each leader's article image is saved under app/static/images/andorra_candidates/. A party with no resolvable
colour is neutral grey, a leader with no image gets the standard placeholder. Nothing is hardcoded: a party or leader that changes on the
article shows up on the next run. No opinion polling exists for this election, so none is collected.

Usage: python -m ingestion.build_andorra_parties
"""
from __future__ import annotations

import re
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, article_texts, co_leaders, leader_photos, party_colors
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "andorra_parties.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "andorra_candidates"
PAGE_TITLE = "2027 Andorran parliamentary election"
SOURCE_URL = "https://en.wikipedia.org/wiki/2027_Andorran_parliamentary_election"


def infobox_params(wikitext: str) -> dict[str, str]:
    """{parameter: value} of the first {{Infobox ...}} (split on top-level pipes, ignoring pipes inside [[links]] and {{templates}})."""
    start = wikitext.find("{{Infobox")
    if start < 0:
        return {}
    depth, i, parts, cur = 0, start + 2, [], ""
    while i < len(wikitext):
        two = wikitext[i:i + 2]
        if two in ("[[", "{{"):
            depth += 1
            cur += two
            i += 2
            continue
        if two in ("]]", "}}"):
            if depth == 0:
                parts.append(cur)
                break
            depth -= 1
            cur += two
            i += 2
            continue
        if wikitext[i] == "|" and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += wikitext[i]
        i += 1
    out = {}
    for p in parts[1:]:
        key, _, value = p.partition("=")
        out[key.strip()] = value.strip()
    return out


def links(value: str) -> list[tuple[str, str]]:
    """[(article title, display text)] for every [[link]] in a value."""
    return [(a.strip(), (b or re.sub(r"\s*\(.*?\)\s*$", "", a)).strip()) for a, b in re.findall(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", value)]


def plain(value: str) -> str:
    return re.sub(r"\{\{[^}]*\}\}|<[^>]*>|\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", value).strip()


def main() -> None:
    text = fetch_wikitext(PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the Andorran election article")
    params = infobox_params(text)
    rows = []
    for n in range(1, 10):
        leader, party = params.get(f"leader{n}"), params.get(f"party{n}")
        if not leader or not party:
            continue
        people = links(leader) or [(None, plain(leader))]
        party_links = links(party)
        titles = [t for t, _ in party_links] or [plain(party)]
        abbr = "+".join(d for _t, d in party_links) if party_links else re.sub(r"\s*\(.*?\)\s*$", "", plain(party))
        rows.append({"leaders": people[:2], "titles": titles, "abbr": abbr})
    if len(rows) < 3:
        raise RuntimeError("fewer than 3 parties found; keeping the existing andorra_parties.json")

    articles = article_texts([t for r in rows for t in r["titles"]])
    colors = party_colors([r["titles"][0] for r in rows])
    photos = leader_photos({t: n for r in rows for t, n in r["leaders"] if t}, photo_dir=PHOTO_DIR, url_prefix="/static/images/andorra_candidates")
    parties = []
    for r in rows:
        names = []
        for t in r["titles"]:
            m = re.search(r"^\|\s*name\s*=\s*(.*)$", articles.get(t, ""), re.M)
            names.append(re.sub(r"\s*\(.*?\)\s*$", "", plain(m.group(1)) if m and plain(m.group(1)) else t))
        parties.append({
            "abbr": r["abbr"], "name": " + ".join(names), "target": r["titles"][0], "color": colors.get(r["titles"][0], NEUTRAL),
            "leader": " & ".join(n for _t, n in r["leaders"]) or None,
            "photo": photos.get(r["leaders"][0][0]) if r["leaders"][0][0] else None,
            "coLeaders": co_leaders(r["leaders"], photos),
        })
    atomic_write_json(OUT, {"sourceUrl": SOURCE_URL, "parties": parties})
    print(f"Wrote andorra_parties.json ({len(parties)} parties, {sum(1 for p in parties if p['photo'])} leader photos)")


if __name__ == "__main__":
    main()
