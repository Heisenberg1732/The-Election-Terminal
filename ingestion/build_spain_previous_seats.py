"""Seats each of this year's Spanish lists is compared with (the 23 July 2023 election), for the gain/loss arrows beside the live seat counts.

Keyed by the list names the results feed (RTVE) publishes, so an alliance that changed shape is compared like with like:
  - Congress provinces: the 2023 seats-by-constituency table (Wikipedia, "Results of the 2023 Spanish Congress election"). The national figure is its total.
  - The 2023 Sumar alliance is split by the member breakdown published with the 2026 lists: Compromís and Podemos now stand on their own, so their 2023 seats go to their own rows and the
    Broad Front is compared with the rest. A province where Sumar won seats cannot be split that way from this table, so those three rows have no province comparison there (never guessed).
  - Navarre: UPN and PP now stand together (UPN-PP), so both 2023 seats are that list's; the PP row excludes them.
  - Senate constituencies: the 2023 senators by constituency ("15th Senate of Spain"), under this year's list names (the Socialists' seats go to the Senate of Progress alliance except in
    Catalonia, the Canaries, Mallorca and Menorca); Ibiza and Formentera, one constituency then, are not compared.
  - Senate, chamber-wide: the "previous result" of each 2026 candidacy, with the islands' 2023 senators ("15th Senate of Spain") moved to the island lists that now stand separately.
A list with no 2023 comparison is left out of the file, and the page shows no arrow for it. Every total is checked against the chamber's elected seats before anything is written.

Usage: python -m ingestion.build_spain_previous_seats
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import fetch_wikitext

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"
OUT = DATA / "spain_previous_seats.json"
PAGES = ("Results of the 2023 Spanish Congress election", "2026 Spanish general election", "15th Senate of Spain")
# The constituency table's columns, by the page each header links to, and the feed's name for that list.
COLUMNS = (("People's Party", "PP"), ("Spanish Socialist", "PSOE"), ("Vox", "VOX"), ("Sumar", "SUMAR"), ("Republican Left", "ERC"), ("Together for Catalonia", "JUNTS"),
           ("EH Bildu", "EH BILDU"), ("Basque Nationalist", "PNV"), ("Galician Nationalist", "BNG"), ("Canarian Coalition", "CCA"), ("Navarrese People", "UPN"))
SPLIT = ("F. AMPLIO", "COMP-FV", "PODEMOS")          # the rows the 2023 Sumar alliance is now divided between
NAMES = {"alava": "araba", "alicante": "alacant", "balearicislands": "illesbalears", "biscay": "bizkaia", "castellon": "castello", "navarre": "navarra", "seville": "sevilla",
         "valencia": "valencia"}


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if c.isalpha())


def constituency_seats(wikitext: str) -> dict[str, dict[str, int]]:
    """{constituency: {list: seats}} from the 2023 table, following its row and column spans."""
    start = wikitext.index('{| class="wikitable sortable"', wikitext.index("===Constituencies==="))
    table = wikitext[start:wikitext.index("\n|}", start)]
    rows = re.split(r"\n\|-[^\n]*", table)
    headers = [line for line in rows[1].split("\n") if line.startswith("!") and "[[" in line]
    if len(headers) != len(COLUMNS) or any(name not in header for (name, _), header in zip(COLUMNS, headers)):
        raise ValueError("The 2023 constituency table's columns changed")
    width, spans, result = 2 * len(COLUMNS), {}, {}
    for row in rows[1:]:
        cells = [line[1:] for line in row.split("\n") if line.startswith("|") and not line.startswith(("|+", "|}"))]
        if not cells or "align=\"left\"" not in cells[0]:
            continue
        name = cells.pop(0).split("|")[-1].strip(" ]'")
        grid, column = {}, 0
        while column < width:
            if spans.get(column, 0) > 0:
                spans[column] -= 1
                column += 1
                continue
            cell = cells.pop(0)
            across = int((re.search(r'colspan="(\d+)"', cell) or [0, 1])[1])
            down = int((re.search(r'rowspan="(\d+)"', cell) or [0, 1])[1])
            for c in range(column, column + across):
                grid[c] = cell
                if down > 1:
                    spans[c] = down - 1
            column += across
        if cells:
            raise ValueError(f"Unread cells in the row for {name}")
        seats = {}
        for index, (_, code) in enumerate(COLUMNS):
            found = re.search(r"'''(\d+)'''\s*$", grid.get(2 * index + 1, ""))
            seats[code] = int(found.group(1)) if found else 0
        if name != "Total":
            result[name] = seats
    return result


def sumar_members(election_page: str) -> dict[str, int]:
    note = re.search(r"alliance in the 2023 Congress election:(.*?)Includes results", election_page, re.S)
    if not note:
        raise ValueError("The Sumar member breakdown is missing")
    found = {}
    for key, label in (("COMP-FV", "Comprom"), ("PODEMOS", "Podemos")):
        match = re.search(label + r"[^(]*\((\d+) deput", note.group(1))
        if not match:
            raise ValueError(f"No 2023 deputies listed for {label}")
        found[key] = int(match.group(1))
    return found


def senate_previous(election_page: str) -> dict[str, int]:
    """The "previous result" Senate seats of each 2026 candidacy."""
    section = election_page[election_page.index("===Parties and lists==="):]
    section = re.sub(r"<ref[^>]*/>|<ref.*?</ref>", "", section[:section.index("\n==Campaign==")], flags=re.S)
    wanted = {"PP": "PP", "PSOE": "PSOE", "Vox": "VOX", "SDP": "SDP", "Junts": "JUNTS", "EAJ/PNV": "PNV", "BNG": "BNG", "CCa": "CCA", "ASG": "ASG", "AHI": "AHI", "ERC–": "ERC-EH BILDU"}
    found = {}
    for row in re.split(r"\n\|-[^\n]*", section):
        title = re.search(r"align=\"center\"\|\s*'''(.*?)'''", row)
        if not title:
            continue
        label = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", title.group(1))
        seats = [int(n) for n in re.findall(r"\{\{big\|'''(\d+)'''\}\}", row)]
        for start, code in wanted.items():
            if (label == start or (start.endswith("–") and label.startswith(start)) or (start == "CCa" and label.startswith("CCa"))) and seats:
                # Candidacies standing for both chambers list Congress then Senate; the Senate-only alliances list one figure.
                if code in ("SDP", "ERC-EH BILDU", "ASG", "AHI"):
                    found[code] = seats[0]
                elif len(seats) > 1:
                    found[code] = seats[1]
    missing = [code for code in wanted.values() if code not in found]
    if missing:
        raise ValueError(f"No previous Senate seats for {missing}")
    return found


def island_senators(senate_page: str) -> dict[str, int]:
    """PSOE senators elected in 2023 on Mallorca and Ibiza–Formentera (those islands' lists now stand under their own names)."""
    result = {}
    for island, code in (("Mallorca (Senate constituency)|Mallorca", "PSOE - MÉS"), ("Ibiza–Formentera (Senate constituency)|Ibiza–Formentera", "PSOE - ARA EIVISSA")):
        start = re.search(r"\|\[\[" + re.escape(island) + r"\]\]\n\|(?: rowspan=\"\d+\" \|)?(\d+)\n", senate_page)
        if not start:
            raise ValueError(f"No 2023 senators listed for {island}")
        rest = senate_page[start.end():]
        end = re.search(r"\|\[\[[^\]]*\(Senate constituency\)", rest)
        block = rest[:end.start() if end else 2000]
        psoe = re.search(r"(?:rowspan=\"(\d+)\" \|)?'''\[\[Spanish Socialist Workers' Party\|PSOE\]\]'''", block)
        result[code] = int(psoe.group(1) or 1) if psoe else 0
    return result


# Every list name a Senate constituency's rows can carry: one that won nothing there in 2023 is compared with none.
SENATE_LISTS = ("PP", "SDP", "PSOE", "VOX", "ERC-EH BILDU", "EH BILDU-ERC", "JUNTS", "PNV", "UPN-PP", "ASG", "AHI", "CCA", "PSOE - MÉS", "PSOE - MÉS MENORCA")
CATALONIA = ("barcelona", "girona", "lleida", "tarragona")
CANARIES = ("elhierro", "fuerteventura", "grancanaria", "lagomera", "lapalma", "lanzarote", "tenerife")
PLAIN = {"PP": "PP", "Vox": "VOX", "Junts": "JUNTS", "PNV": "PNV", "EAJ/PNV": "PNV", "ASG": "ASG", "AHI": "AHI", "UPN": "UPN-PP"}


def senate_by_constituency(senate_page: str) -> dict[str, dict[str, int]]:
    """{constituency: {2023 list: senators}} from the members table: each senator's row belongs to the list named in it, or to the list cell still spanning it."""
    result: dict[str, dict[str, int]] = {}
    for table in re.finditer(r"\{\|[^\n]*\n(?:\|-\n)?!\s*Constituency.*?\n\|\}", senate_page, re.S):
        name, left, current = None, 0, None
        for row in re.split(r"\n\|-[^\n]*", table.group(0)):
            found = re.search(r"\[\[[^\]|]+ \(Senate constituency\)\|([^\]]+)\]\]", row)
            if found:
                name = found.group(1)                              # (a list cell can span several islands, so what is left of it carries over)
                result[name] = {}
            if name is None or not re.search(r"\n\|(?:\{\{Ill|\[\[)(?![^\n]*''')", row):
                continue                                                   # a header row: no senator in it
            if left:
                left -= 1
            else:
                cell = next((line for line in row.split("\n") if line.startswith("|") and "'''" in line), None)
                if cell is None:
                    raise ValueError(f"No list for a senator in {name}")
                label = re.search(r"'''(.*?)'''", cell).group(1)
                current = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", label)
                left = int((re.search(r'rowspan="(\d+)"', cell) or [0, 1])[1]) - 1
            result[name][current] = result[name].get(current, 0) + 1
    return result


def senate_provinces(senate_page: str, constituencies: dict) -> dict[str, dict[str, int]]:
    """The 2023 seats of each of this year's Senate constituencies, keyed by this year's list names. Ibiza and Formentera, one constituency in 2023, are left out (not comparable)."""
    table = senate_by_constituency(senate_page)
    elected = sum(sum(seats.values()) for seats in table.values())
    if elected != 208:
        raise ValueError(f"The 2023 senators add up to {elected}, not 208")
    by_name = {}
    for ident, row in constituencies.items():
        for part in row["name"].split("/"):
            by_name[fold(part)] = ident
    result = {}
    for name, seats in table.items():
        key = fold(name)
        if key == "ibizaformentera":
            continue
        ident = by_name.get(NAMES.get(key, key)) or by_name.get(key)
        if not ident or ident in result:
            raise ValueError(f"2023 Senate constituency {name} does not match one of this year's")
        row = {code: 0 for code in SENATE_LISTS}
        for label, count in seats.items():
            if label in ("PSOE", "PSC"):
                code = ("PSOE" if key in CATALONIA + CANARIES else "PSOE - MÉS" if key == "mallorca" else "PSOE - MÉS MENORCA" if key == "menorca" else "SDP")
            elif label in ("ERC", "EH Bildu", "IPLI"):
                code = "ERC-EH BILDU" if key in CATALONIA else "EH BILDU-ERC"
            else:
                code = PLAIN.get(label)
            if code is None:
                raise ValueError(f"2023 Senate list {label} in {name} has no counterpart")
            row[code] += count
        if NAMES.get(key, key) == "navarra":
            row["UPN-PP"] += row.pop("PP")
        result[ident] = row
    return result


def build(pages: dict[str, str], provinces: dict, constituencies: dict) -> dict:
    table = constituency_seats(pages[PAGES[0]])
    election = pages[PAGES[1]]
    totals = {code: sum(row[code] for row in table.values()) for _, code in COLUMNS}
    if len(table) != 52 or sum(totals.values()) != 350:
        raise ValueError(f"The 2023 table does not add up to 350 seats in 52 constituencies ({len(table)}, {sum(totals.values())})")
    by_name = {}
    for ident, province in provinces.items():
        for part in province["name"].split("/"):
            by_name[fold(part)] = ident
    result_provinces = {}
    for name, seats in table.items():
        key = fold(name)
        ident = by_name.get(NAMES.get(key, key)) or by_name.get(key)
        if not ident or ident in result_provinces:
            raise ValueError(f"2023 constituency {name} does not match one province")
        row = {code: seats[code] for _, code in COLUMNS if code not in ("SUMAR", "UPN")}
        row["AA"] = 0
        if seats["SUMAR"] == 0:
            row.update({code: 0 for code in SPLIT})
        if NAMES.get(key, key) == "navarra":
            row["UPN-PP"] = seats["UPN"] + row.pop("PP")
        elif seats["UPN"]:
            raise ValueError("UPN seats outside Navarre")
        result_provinces[ident] = row
    members = sumar_members(election)
    navarre = next(row for name, row in table.items() if fold(name) == "navarre")
    congress = {code: totals[code] for _, code in COLUMNS if code not in ("SUMAR", "UPN")}
    congress.update({"PP": totals["PP"] - navarre["PP"], "UPN-PP": totals["UPN"] + navarre["PP"], "AA": 0, "F. AMPLIO": totals["SUMAR"] - sum(members.values()), **members})
    if sum(congress.values()) != 350:
        raise ValueError("Congress comparison seats do not add up to 350")

    senate = senate_previous(election)
    islands = island_senators(pages[PAGES[2]])
    senate["SDP"] -= sum(islands.values())
    senate.update(islands)
    senate.update({"PSOE - MÉS MENORCA": 0, "PSOE-SUMAR": 0})
    # UPN's 2023 senator now stands on the joint UPN-PP list; the PP candidacy's figure includes that seat.
    upn = re.search(r"\[\[Navarrese People's Union\|UPN\]\] \([\d.]+%, (\d+) senator|UPN \([\d.]+%, (\d+) senator", election)
    if not upn:
        raise ValueError("UPN's 2023 senators are not listed")
    senate["UPN-PP"] = int(upn.group(1) or upn.group(2))
    senate["PP"] -= senate["UPN-PP"]
    if sum(senate.values()) != 208:
        raise ValueError(f"Senate comparison seats add up to {sum(senate.values())}, not the 208 elected in 2023")
    return {
        "election": "23 July 2023", "sources": ["https://en.wikipedia.org/wiki/" + title.replace(" ", "_") for title in PAGES],
        "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "congress": {"national": congress, "provinces": result_provinces}, "senate": {"national": senate, "provinces": senate_provinces(pages[PAGES[2]], constituencies)},
    }


def main() -> None:
    pages = {title: fetch_wikitext(title) for title in PAGES}
    if not all(pages.values()):
        raise SystemExit("A source page could not be read")
    results = json.loads((DATA / "spain_election_results.json").read_text(encoding="utf-8"))
    data = build(pages, results["congress"]["provinces"], results["senate"]["constituencies"])
    atomic_write_json(OUT, data)
    print("Congress", data["congress"]["national"])
    print("Senate", data["senate"]["national"])


if __name__ == "__main__":
    main()
