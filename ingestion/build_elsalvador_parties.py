"""Builds app/static/data/elsalvador_parties.json (and leader photos) for the parties El Salvador's polling tables list.

Which parties are polled comes from the polling page's own table headers
(app/services/elsalvador_polling_client.party_targets); for each, the party's own English Wikipedia article supplies
its name and leader (infobox), Wikipedia's {{party color}} template the colour, and the leader's article image is
saved under app/static/images/elsalvador_candidates/. Same method as build_italy_parties (whose helpers it reuses):
nothing hardcoded, a party with no leader photo gets the standard placeholder, with no resolvable colour neutral grey.

Usage: python -m ingestion.build_elsalvador_parties
"""
from __future__ import annotations

from pathlib import Path

from app.services import elsalvador_polling_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, article_texts, infobox_leaders, leader_photos, party_colors, party_name

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "elsalvador_parties.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "elsalvador_candidates"
PHOTO_URL = "/static/images/elsalvador_candidates"


def main() -> None:
    text = client.fetch_text()
    if not text:
        raise RuntimeError("could not fetch the Salvadoran polling page")
    targets = client.party_targets(text)
    articles = article_texts(list(targets.values()))
    colors = party_colors(list(targets.values()))
    leaders = {a: infobox_leaders(articles.get(t, "")) for a, t in targets.items()}
    photos = leader_photos({ls[0][0]: ls[0][1] for ls in leaders.values() if ls and ls[0][0]}, PHOTO_DIR, PHOTO_URL)
    parties = [{
        "abbr": abbr, "name": party_name(articles.get(title, ""), title), "target": title,
        "color": colors.get(title, NEUTRAL),
        "leader": " & ".join(n for _t, n in leaders[abbr]) or None,
        "photo": photos.get(leaders[abbr][0][0]) if leaders[abbr] and leaders[abbr][0][0] else None,
    } for abbr, title in targets.items()]
    complete = [p for p in parties if p["leader"] and p["color"] != NEUTRAL]
    if not parties or len(complete) < len(parties) / 2:
        raise RuntimeError("too few parties resolved (leader + colour); keeping the existing elsalvador_parties.json")
    atomic_write_json(OUT, {"sourceUrl": client.SOURCE_URL, "parties": parties})
    print(f"Wrote elsalvador_parties.json ({len(parties)} parties, {sum(1 for p in parties if p['photo'])} leader photos)")


if __name__ == "__main__":
    main()
