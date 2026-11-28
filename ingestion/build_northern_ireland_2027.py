"""Builds the Northern Ireland Assembly election's map data (the Assembly election due no later than 6 May 2027):

  app/static/data/leg_uk_ni_units.geojson   the 18 Assembly constituencies, each with its five sitting MLAs (name + party) and the colour of the party holding most seats
  app/static/data/leg_uk_ni_parties.json    the parties of the sitting Assembly: leader, portrait, abbreviation, colour and CURRENT seat count

Sources (no vote exists for the coming election -- nothing here is a result, a poll or a forecast):
  Boundaries  ONS "Westminster Parliamentary Constituencies (December 2019) Boundaries UK BFC", the 18 Northern Ireland constituencies the Assembly also uses
              (the 2008 constituencies, unchanged for the 2022 election).
  Members     English Wikipedia's "7th Northern Ireland Assembly": each party's table of MLAs with their constituency (seat changes since 2022 included).
  Parties     leaders and party order from the infobox of "Next Northern Ireland Assembly election"; colours from each party's own article.
              Abbreviations are the parties' own (SF, DUP, UUP, SDLP, TUV, PBP) and Alliance's usual short name.

Usage: python -m ingestion.build_northern_ireland_2027
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import geopandas as gpd
import requests
import shapely
from shapely.geometry import mapping

from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, leader_photos, party_colors
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
WORK = ROOT / "data" / "canada27"
BOUNDARIES = ("https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/WPC_Dec_2019_Boundaries_UK_BFC_V2_2022/FeatureServer/0/query"
              "?where=PCON19CD%20LIKE%20%27N06%25%27&outFields=PCON19CD,PCON19NM&outSR=4326&f=geojson")
ABBR = {"Sinn Féin": "SF", "Democratic Unionist Party": "DUP", "Alliance Party of Northern Ireland": "Alliance", "Ulster Unionist Party": "UUP",
        "Social Democratic and Labour Party": "SDLP", "Traditional Unionist Voice": "TUV", "People Before Profit": "PBP"}
INDEPENDENT_COLOR = "#c3c7cd"
TIED_GREY = "#9aa0a6"
LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def infobox_parties(text: str) -> list[dict]:
    i = text.find("{{Infobox")
    box = text[i:text.find("\n| title", i)]
    out = []
    for n in range(1, 12):
        party = re.search(rf"^\|\s*party{n}\s*=\s*(.+?)\s*(?:<!--.*)?$", box, re.M)
        leader = re.search(rf"^\|\s*leader{n}\s*=\s*(\[\[[^\n]*?)(?:\{{\{{efn|$)", box, re.M)
        if not party:
            break
        link = LINK.search(leader.group(1)) if leader else None
        out.append({"name": re.sub(r"\[\[|\]\]", "", party.group(1)).split("|")[-1].strip(),
                    "leaderTitle": link.group(1).strip() if link else None, "leaderName": (link.group(2) or link.group(1)).strip() if link else None})
    return out


def members(text: str) -> list[tuple[str, str, str]]:
    """[(member, party, constituency)] from the "MLAs by constituency and current affiliation" table of '7th Northern Ireland Assembly': a constituency's first
    row carries its link, each row a member then their party (the Speaker has none; an independent is listed under an "Independent ..." designation)."""
    section = text[text.find("MLAs by constituency and current affiliation"):]
    lines = section[:section.find("\n|}")].split("\n")            # this table only (later tables list changes since 2022)
    out, constituency = [], None
    for i, line in enumerate(lines):
        c = re.search(r"rowspan=\"\d+\".*\[\[([^\]|]+) \(Assembly constituency\)", line)
        if c:
            constituency = c.group(1).strip()
            continue
        previous = lines[i - 1] if i else ""
        if not constituency or not line.startswith("|[[") or "Assembly constituency" in line or not (previous.startswith("|-") or "(Assembly constituency)" in previous):
            continue                       # a member is the first cell after a row break (or after the constituency cell); the party link is the later cell
        member = LINK.search(line)
        party = "Independent"
        for nxt in lines[i + 1:i + 4]:
            if nxt.startswith("|-"):
                break
            if "Speaker of the Northern Ireland Assembly" in nxt:
                party = "Speaker"
                break
            if nxt.startswith("|[["):
                party = LINK.search(nxt).group(1).strip()
                break
        out.append(((member.group(2) or member.group(1)).strip(), party, constituency))
    return out


def build() -> None:
    cache = WORK / "ni.json"            # the two articles as last fetched (Wikipedia rate-limits): delete the file to fetch them again
    if cache.exists():
        texts = __import__("json").loads(cache.read_text(encoding="utf-8"))
        election, assembly = texts["election"], texts["assembly"]
    else:
        election = fetch_wikitext("Next Northern Ireland Assembly election") or ""
        time.sleep(2)
        assembly = fetch_wikitext("7th Northern Ireland Assembly") or ""
    if not election or not assembly:
        raise RuntimeError("Wikipedia articles not fetched; keeping the existing files")
    parties = infobox_parties(election)
    mlas = members(assembly)
    if len(mlas) != 90:
        raise RuntimeError(f"expected 90 sitting MLAs, parsed {len(mlas)}; keeping the existing files")
    tmp = WORK / "ni_pcon.geojson"
    if not tmp.exists():
        WORK.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(requests.get(BOUNDARIES, timeout=120).content)
    g = gpd.read_file(tmp)
    if len(g) != 18:
        raise RuntimeError(f"{len(g)} constituencies, expected 18")

    names = [p["name"] for p in parties]
    colors = party_colors(names)
    leaders = {p["leaderTitle"]: p["leaderName"] for p in parties if p["leaderTitle"]}
    photos = leader_photos(leaders, photo_dir=ROOT / "app" / "static" / "images" / "leg_uk_ni_leaders", url_prefix="/static/images/leg_uk_ni_leaders")
    party_color = lambda p: colors.get(p, NEUTRAL) if p in names else INDEPENDENT_COLOR
    short = lambda p: ABBR.get(p, "Speaker" if p == "Speaker" else ("IND" if p not in names else p))

    by_constituency: dict[str, list[tuple[str, str]]] = {}
    for name, party, constituency in mlas:
        by_constituency.setdefault(constituency, []).append((name, party))

    geoms = [shapely.make_valid(x).simplify(0.001, preserve_topology=True) for x in g.geometry]
    features = []
    for row, geom in zip(g.itertuples(), geoms):
        sitting = by_constituency.get(row.PCON19NM, [])
        tally: dict[str, int] = {}
        for _n, p in sitting:
            tally[p if p in names else "Independent"] = tally.get(p if p in names else "Independent", 0) + 1
        top = sorted(tally.items(), key=lambda kv: -kv[1])
        tied = len(top) > 1 and top[0][1] == top[1][1]
        color = TIED_GREY if tied else (party_color(top[0][0]) if top and top[0][0] != "Independent" else INDEPENDENT_COLOR)
        features.append({
            "type": "Feature", "id": row.PCON19CD,
            "properties": {"id": row.PCON19CD, "name": row.PCON19NM, "kind": "Assembly constituency", "seats": 5, "color": color,
                           "members": [{"name": n, "party": short(p)} for n, p in sitting],
                           "party": None if tied else (top[0][0] if top else None)},
            "geometry": mapping(shapely.set_precision(geom, 0.00001)),
        })
    atomic_write_json(DATA / "leg_uk_ni_units.geojson", {"type": "FeatureCollection", "features": features})

    counts: dict[str, int] = {}
    for _n, p, _c in mlas:
        counts[p if p in names else "Independent"] = counts.get(p if p in names else "Independent", 0) + 1
    rows = [{"name": p["name"], "abbr": ABBR.get(p["name"]), "article": p["name"], "color": party_color(p["name"]), "leader": p["leaderName"], "leaderNote": None,
             "photo": photos.get(p["leaderTitle"]) if p["leaderTitle"] else None, "outgoingSeats": counts.get(p["name"], 0)} for p in parties]
    if counts.get("Independent"):
        rows.append({"name": "Independent", "abbr": None, "article": None, "color": INDEPENDENT_COLOR, "leader": None, "leaderNote": None, "photo": None,
                     "outgoingSeats": counts["Independent"]})
    other = sorted(p for p in counts if p not in names and p != "Independent")
    atomic_write_json(DATA / "leg_uk_ni_parties.json", {
        "sourceUrl": "https://en.wikipedia.org/wiki/Next_Northern_Ireland_Assembly_election", "sourceTitle": "Next Northern Ireland Assembly election",
        "membersSource": "https://en.wikipedia.org/wiki/7th_Northern_Ireland_Assembly", "seatsForElection": 90, "vacant": 0, "parties": rows})
    print(f"uk_ni: {len(features)} constituencies, seats {[(r['name'], r['outgoingSeats']) for r in rows]}, unlisted parties {other}", flush=True)


if __name__ == "__main__":
    build()
