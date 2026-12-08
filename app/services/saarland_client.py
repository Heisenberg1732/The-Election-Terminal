"""The Saarland returning officer's results file (Landtag elections): https://wahlergebnis.saarland.de/LTW/KERG_SAARLAND.csv

One UTF-8 CSV for the whole count: a row per municipality, per electoral district (Wahlkreis 1 Saarbrücken, 2 Saarlouis, 3 Neunkirchen) and for the state (number 10).
Line 1 names the election and line 2 the state of the count; every party and turnout column is a pair -- this election, then the one before. The file for the 2022
election is the format this was written against (and its sums hold); the same address is expected to carry 18 April 2027. Nothing is read unless line 1 says so.

The file says nothing about how many polling districts are in, so how far a count has got is estimated against each municipality's own 2022 vote (the "previous"
column). Saarland casts one vote, for a party list: 51 seats, D'Hondt, parties under 5% of the state's valid votes get none (the 2022 seats come out exactly).
"""
from __future__ import annotations

import csv
import io

import requests

URL = "https://wahlergebnis.saarland.de/LTW/KERG_SAARLAND.csv"
PAGE = "https://wahlergebnis.saarland.de/LTW/"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
STATE_ROW = "10"
DISTRICTS = ("1", "2", "3")
SEATS = 51
THRESHOLD = 0.05
OTHER_COLUMNS = {"Wahlberechtigte": "eligible", "Wähler": "voters", "Ungültige Stimmen": "invalid", "Gültige Stimmen": "valid"}


class SourceError(RuntimeError):
    """The file is not what it should be; nothing is taken from it."""


def party_abbr(source_name: str) -> str:
    """The map's own short name for a party as the file spells it; a party the map does not know keeps the file's spelling."""
    name = " ".join(source_name.split())
    low = name.casefold()
    for needle, abbr in (("christlich demokratische", "CDU"), ("sozialdemokratische", "SPD"), ("alternative für deutschland", "AfD"), ("grünen", "Grüne"),
                         ("freie demokratische", "FDP"), ("wagenknecht", "BSW"), ("wirtschaftliche vernunft", "BSW"), ("die linke", "Linke"),
                         # the small parties' own registered short names
                         ("familien-partei", "Familie"), ("piratenpartei", "Piraten"), ("freie wähler", "Freie Wähler"), ("basisdemokratische partei", "dieBasis"),
                         ("bunt.saar", "bunt.saar"), ("ökologisch-demokratische", "ÖDP"), ("partei der humanisten", "PdH"), ("elitenförderung", "Die PARTEI"),
                         ("mensch umwelt tierschutz", "Tierschutzpartei"), ("solidarität, gerechtigkeit", "SGV"), ("volt ", "Volt")):
        if needle in low:
            return abbr
    return name


def _int(cell: str) -> int:
    cell = cell.strip().replace(".", "")
    if not cell:
        return 0
    if not cell.isdigit():
        raise SourceError(f"not a vote count: {cell!r}")
    return int(cell)


def parse(text: str) -> dict:
    """{"election", "status", "rows": {number: {name, parent, votes: {abbr: n}, names: {abbr: file's name}, previous: {...}, eligible, voters, invalid, valid, previousValid}}}"""
    table = list(csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=";"))
    if len(table) < 6:
        raise SourceError("the results file is too short")
    election, status = table[0][0].strip(), table[1][0].strip()
    head_at = next((i for i, row in enumerate(table[:8]) if row[:2] == ["Nr", "Gebiet"]), None)
    if head_at is None:
        raise SourceError("the results file has no column header")
    header = table[head_at]
    columns = [(i, header[i].strip()) for i in range(3, len(header)) if header[i].strip()]
    rows: dict[str, dict] = {}
    for row in table[head_at + 1:]:
        if len(row) < 4 or not row[0].strip().isdigit():
            continue
        cell = lambda i: row[i] if i < len(row) else ""                                  # noqa: E731
        entry = {"name": row[1].strip(), "parent": row[2].strip(), "votes": {}, "previous": {}, "names": {}, "eligible": 0, "voters": 0, "invalid": 0, "valid": 0,
                 "previousValid": 0}
        for i, name in columns:
            now, before = _int(cell(i)), _int(cell(i + 1))
            if name in OTHER_COLUMNS:
                entry[OTHER_COLUMNS[name]] = now
                if name == "Gültige Stimmen":
                    entry["previousValid"] = before
            elif name != "Übrige":
                abbr = party_abbr(name)
                if now:
                    entry["votes"][abbr] = entry["votes"].get(abbr, 0) + now
                    entry["names"][abbr] = " ".join(name.split())
                if before:
                    entry["previous"][abbr] = entry["previous"].get(abbr, 0) + before
        rows[row[0].strip()] = entry
    check(rows)
    return {"election": election, "status": status, "rows": rows}


def check(rows: dict) -> None:
    """The sums the file must satisfy before any of it is shown: every row's parties add up to its valid votes, and the three districts add up to the state."""
    missing = [n for n in (STATE_ROW, *DISTRICTS) if n not in rows]
    if missing:
        raise SourceError(f"rows missing from the results file: {missing}")
    for number, row in rows.items():
        if sum(row["votes"].values()) != row["valid"]:
            raise SourceError(f"{row['name']}: the parties add up to {sum(row['votes'].values())}, not the {row['valid']} valid votes")
    state = rows[STATE_ROW]
    if sum(rows[n]["valid"] for n in DISTRICTS) != state["valid"]:
        raise SourceError("the three districts do not add up to the state")


def municipalities(rows: dict) -> dict:
    return {n: r for n, r in rows.items() if r["parent"] in DISTRICTS}


def fetch(url: str = URL, *, get=requests.get) -> dict:
    response = get(url, headers=HEADERS, timeout=30)
    response.raise_for_status()
    return parse(response.content.decode("utf-8-sig"))


def seats(votes: dict, *, total: int = SEATS, threshold: float = THRESHOLD) -> dict:
    """D'Hondt over the parties at or above the threshold. Equal quotients go to the larger party (the law draws lots; a count that close is not final anyway)."""
    valid = sum(votes.values())
    if not valid:
        return {}
    standing = {k: v for k, v in votes.items() if v / valid >= threshold}
    held = {k: 0 for k in standing}
    for _ in range(total if standing else 0):
        best = max(standing, key=lambda k: (standing[k] / (held[k] + 1), standing[k]))
        held[best] += 1
    return held
