"""Builds app/static/data/spain_outgoing.json: how many Congress of Deputies seats
each party holds going into Spain's November 29, 2026 election (the outgoing 15th
Cortes), with each party's leader where ingestion/spain_parties.py has one.

Source: the "Parliamentary composition in October 2026" Congress of Deputies table
in the "Outgoing parliament" section of English Wikipedia's "2026 Spanish general
election" (itself citing the Congress's own page, congreso.es/es/grupos/composicion-
en-la-legislatura). Each row is a party with its seats and the parliamentary group
it sits in; the build stops unless the parties add up to 350.

Leaders, colours and photos come from ingestion/spain_parties.py (the parties
tracked on the polling page). A party that is not there (PSC, Comuns, IU, ...) has
no leader or photo shown, and takes its parliamentary group's colour (the group's
largest party's colour); Mixed Group parties and independents are grey. Nothing is
filled in.

Usage: python -m ingestion.build_spain_outgoing
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from ingestion.load_wikipedia_polls import fetch_wikitext
from ingestion.spain_parties import SPAIN_PARTIES, photo_url

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "spain_outgoing.json"
PAGE = "2026 Spanish general election"
SOURCE = "https://en.wikipedia.org/wiki/2026_Spanish_general_election#Outgoing_parliament"
HEADING = "|+ Parliamentary composition in October 2026"
NEUTRAL = "#9AA0A6"
# the table's party label -> spain_parties name
TRACKED = {"PP": "PP", "PSOE": "PSOE", "Vox": "Vox", "MS": "Sumar", "ERC": "ERC", "JxCat": "Junts", "EH Bildu": "EH Bildu",
           "EAJ/PNV": "PNV", "Podemos": "Podemos", "BNG": "BNG", "CCa": "CCa", "UPN": "UPN"}
FULL_NAMES = {"MS": "Unite Movement (Movimiento Sumar)", "EAJ/PNV": "Basque Nationalist Party", "INDEP": "Independent",
              "Més–Compromís": "Més–Compromís", "IdPV": "Valencian People's Initiative", "MM": "More Madrid", "IU": "United Left",
              "Comuns": "Catalonia in Common", "Més": "Més per Mallorca", "PSC": "Socialists' Party of Catalonia"}
_BY_NAME = {p["name"]: p for p in SPAIN_PARTIES}


def _clean(text: str) -> str:
    text = re.sub(r"<ref.*?</ref>|<ref[^>]*/>", "", text, flags=re.S)
    text = re.sub(r"\{\{efn[^{}]*(?:\{\{[^{}]*\}\}[^{}]*)*\}\}", "", text)
    return text


def parse_congress_table(wikitext: str) -> list[dict]:
    start = wikitext.find(HEADING)
    if start == -1:
        raise ValueError("composition table not found")
    end = wikitext.find("{{col-break", start)
    table = _clean(wikitext[start:end])
    rows = []
    group = None
    for block in re.split(r"\n\|-\s*\n", table):
        lines = [ln for ln in block.split("\n") if ln.startswith("|") and not ln.startswith("|+")]
        text_cells = []
        for ln in lines:
            body = re.sub(r'^\|\s*(?:[a-z]+="[^"]*"\s*)*\|?', "", ln).strip()
            if body:
                text_cells.append(body)
        for c in text_cells:
            if "Group" in c and "[[" not in c:
                group = re.sub(r"<br\s*/?>", " ", c).replace("'''", "").strip()
        party = next((c for c in text_cells if c.startswith("[[")), None)
        if party is None:
            continue
        m = re.match(r"\[\[(?:([^\]|]*)\|)?([^\]]+)\]\]", party)
        label = m.group(2).strip()
        seats_cell = text_cells[text_cells.index(party) + 1] if text_cells.index(party) + 1 < len(text_cells) else ""
        sm = re.match(r"(\d+)", seats_cell)
        if sm:
            rows.append({"label": label, "target": m.group(1) or label, "seats": int(sm.group(1)), "group": group})
    return rows


def build() -> dict:
    wikitext = fetch_wikitext(PAGE)
    rows = parse_congress_table(wikitext)
    total = sum(r["seats"] for r in rows)
    if total != 350:
        raise SystemExit(f"outgoing Congress seats add up to {total}, not 350")
    # a group's colour is its largest tracked party's colour; the Mixed Group is grey
    group_color: dict[str, str] = {}
    for r in sorted(rows, key=lambda r: -r["seats"]):
        tracked = _BY_NAME.get(TRACKED.get(r["label"], ""))
        if tracked and r["group"] not in group_color and "Mixed" not in r["group"]:
            group_color[r["group"]] = tracked["color"]
    parties = []
    for r in rows:
        tracked = _BY_NAME.get(TRACKED.get(r["label"], ""))
        parties.append({
            "abbrev": r["label"],
            "name": (tracked["full"] if tracked else FULL_NAMES.get(r["label"], r["label"])),
            "seats": r["seats"],
            "group": r["group"],
            "color": tracked["color"] if tracked else group_color.get(r["group"], NEUTRAL),
            "leader": tracked["leader"] if tracked else None,
            "photo": photo_url(tracked) if tracked else None,
        })
    parties.sort(key=lambda p: -p["seats"])
    return {
        "asOf": "October 2026", "totalSeats": total, "source": SOURCE,
        "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parties": parties,
    }


if __name__ == "__main__":
    data = build()
    OUT.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print("wrote", OUT.name, [(p["abbrev"], p["seats"]) for p in data["parties"]])
