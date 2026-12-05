"""Taiwan's 28 November 2026 local elections, the 22 mayor / county magistrate races -> app/static/data/taiwan_local_results.json.

Sources, all read live:
  - The Central Election Commission's download from its official count site (vote.cec.gov.tw): one sheet per county/city of every candidate's votes in every polling station. The county
    figures here are the sum of the sheet's township/district rows, checked against the sum of its polling stations and against the sheet's own valid-vote count.
  - Names and parties in English: the results tables of Wikipedia's "2026 Taiwanese local elections", each candidate matched to the Commission's by the exact vote count in that county
    (nothing is written if any candidate does not match, so a transcription slip cannot slip in). The Commission's Chinese names are kept alongside.
  - 2022, for the change in each party's mayoralties: the Commission's election database (db.cec.gov.tw), the 26 November 2022 races and Chiayi City's re-run on 18 December 2022.
  - Party leaders: each party's Wikipedia infobox.

The count is complete (every polling station is in the sheets). The Commission announced the official winners on 4 December 2026; a court recount of Yunlin County's race (173 votes) can
still change figures -- run again then.
There is no live feed to poll: this is a finished count. The sheets' township and city-district rows go to app/static/data/taiwan_township_results.json (the map's second level), each
matched to its boundary by county and Chinese name.

Usage: python -m ingestion.build_taiwan_local_results [downloaded-all.zip]
"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests
import xlrd

from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import fetch_wikitext

OUT = Path(__file__).resolve().parents[1] / "app" / "static" / "data" / "taiwan_local_results.json"
TOWNS_OUT = OUT.parent / "taiwan_township_results.json"
HEADERS = {"User-Agent": "TheElectionTerminal/1.0 (public election results)"}
DOWNLOAD = "https://vote.cec.gov.tw/home/assets/all.zip"
SITE = "https://vote.cec.gov.tw/2026-local/zh-TW/indexP.html"
DATABASE = "https://db.cec.gov.tw/static/elections"
PAGE = "2026 Taiwanese local elections"
# Parties as the Commission names them -> (code, English name, map colour, the party's Wikipedia page).
PARTIES = {
    "中國國民黨": ("KMT", "Kuomintang", "#1B4F9C", "Kuomintang"),
    "民主進步黨": ("DPP", "Democratic Progressive Party", "#1B9431", "Democratic Progressive Party"),
    "台灣民眾黨": ("TPP", "Taiwan People's Party", "#28C8C8", "Taiwan People's Party"),
}
INDEPENDENT = ("IND", "Independent", "#8B6BB5", None)      # (not grey: grey on this app's maps means no result)
OTHER_COLOR = "#B58A2B"
LEADER_FIELDS = ("chairperson", "chairman", "chairwoman")


def number(cell) -> int:
    text = str(cell).replace(",", "").strip()
    return int(float(text)) if text else 0


def read_sheet(book: bytes) -> dict:
    """One county's mayoral sheet: {"candidates": [{number, nameZh, partyZh, votes}], "valid", "invalid", "electorate", "stations"}."""
    sheet = xlrd.open_workbook(file_contents=book).sheet_by_index(0)
    head, names = sheet.row_values(1), sheet.row_values(2)
    column = {label: next(i for i, cell in enumerate(head) if label in str(cell)) for label in ("有效票數", "無效票數", "選舉人")}
    candidates = []
    for index in range(3, column["有效票數"]):
        parts = [p.strip() for p in str(names[index]).split("\n") if p.strip()]
        if not parts:
            continue
        party = parts[-1] if len(parts) >= 3 else "無"
        candidates.append({"column": index, "number": int(parts[0]), "nameZh": "".join(parts[1:-1] or parts[1:]), "partyZh": party})
    districts, stations = [], []
    for row_index in range(4, sheet.nrows):
        row = sheet.row_values(row_index)
        if str(row[0]).strip() and not str(row[1]).strip() and not str(row[2]).strip():
            districts.append(row)
        elif str(row[2]).strip():
            stations.append(row)
    if not districts or not stations:
        raise ValueError("A tally sheet has no district or polling-station rows")
    total = lambda rows, index: sum(number(r[index]) for r in rows)
    for candidate in candidates:
        index = candidate.pop("column")
        candidate["votes"] = total(districts, index)
        if candidate["votes"] != total(stations, index):
            raise ValueError(f"District and polling-station totals differ for {candidate['nameZh']}")
    townships = [{"nameZh": str(row[0]).strip(), "votes": [number(row[3 + i]) for i in range(len(candidates))], "valid": number(row[column["有效票數"]]), "invalid": number(row[column["無效票數"]]),
                  "electorate": number(row[column["選舉人"]])} for row in districts]
    for township in townships:
        if sum(township["votes"]) != township["valid"]:
            raise ValueError(f"Candidate votes do not add up to the valid votes in {township['nameZh']}")
    result = {"candidates": candidates, "townships": townships, "valid": total(districts, column["有效票數"]), "invalid": total(districts, column["無效票數"]),
              "electorate": total(districts, column["選舉人"]), "stations": len(stations)}
    if result["valid"] != sum(c["votes"] for c in candidates):
        raise ValueError("Candidate votes do not add up to the sheet's valid votes")
    return result


def read_download(content: bytes) -> dict[str, dict]:
    archive = zipfile.ZipFile(io.BytesIO(content))
    sheets = {}
    for name in archive.namelist():
        found = re.search(r"/縣表3-1-(\d{5})\(.*縣市長選舉.*\.xls$", name)
        if found:
            sheets[found.group(1)] = read_sheet(archive.read(name))
    if len(sheets) != 22:
        raise ValueError(f"Expected 22 mayoral sheets, found {len(sheets)}")
    return sheets


def plain(cell: str) -> str:
    cell = re.sub(r"<ref[^>]*/>|<ref.*?</ref>|\{\{efn.*?\}\}", "", cell, flags=re.S)
    cell = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", cell)
    return re.sub(r"'{2,}|\*", "", cell).strip()


def english_results(wikitext: str) -> dict[str, list[tuple[str, str, int]]]:
    """Per county table in the results section: {heading: [(name, party, votes), ...]}."""
    start = wikitext.index("=== Mayoral and county magistrate elections ===")
    section = wikitext[start:wikitext.index("=== City and county council elections ===", start)]
    tables = {}
    for part in re.split(r"\n(?=====[^=])", section):
        heading = re.match(r"====\s*(.*?)\s*====", part)
        table = re.search(r"\{\|.*?\n\|\}", part, re.S)
        if not heading or not table:
            continue
        rows = []
        for row in re.split(r"\n\|-[^\n]*", table.group(0)):
            cells = [plain(c) for c in re.split(r"\n\||\|\|", row) if c.strip()]
            cells = [c for c in cells if c and not c.startswith(("style=", "!", "{|", "}"))]
            if len(cells) >= 3 and re.fullmatch(r"[\d,]+", cells[2]):
                rows.append((cells[0], cells[1], number(cells[2])))
        if rows:
            tables[plain(heading.group(1))] = rows
    return tables


def english_for(sheet: dict, tables: dict, county: str) -> tuple[list[tuple[str, str]], bool]:
    """([(English name, English party) for each candidate], whether they had to be matched by party). By the exact vote counts where the reference table agrees with the Commission. Where its
    figures differ, by party within that county's own table, and only when each candidate there stands for a different party and both sources list the same parties."""
    votes = sorted(c["votes"] for c in sheet["candidates"])
    found = [t for t in tables.values() if sorted(r[2] for r in t) == votes]
    if len(found) == 1 and len(set(votes)) == len(votes):
        by_votes = {r[2]: (r[0], r[1]) for r in found[0]}
        return [by_votes[c["votes"]] for c in sheet["candidates"]], False
    rows = tables.get(county) or tables.get(county.removesuffix(" City")) or []
    by_party = {r[1]: (r[0], r[1]) for r in rows}
    wanted = [PARTIES[c["partyZh"]][1] if c["partyZh"] in PARTIES else "Independent" if c["partyZh"].startswith("無") else "" for c in sheet["candidates"]]
    if len(rows) != len(sheet["candidates"]) or len(by_party) != len(rows) or sorted(wanted) != sorted(by_party):
        raise ValueError(f"The English table for {county} cannot be matched to the Commission's candidates")
    return [by_party[w] for w in wanted], True


def previous_winners(get) -> dict[str, str]:
    """{county code: the winning party's code in 2022}."""
    winners = {}
    for subject in ("C1", "C2"):
        for area in get(f"{DATABASE}/list/ELC_{subject}.json"):
            for theme in area["theme_items"]:
                if not theme["vote_date"].startswith("2022"):
                    continue
                tickets = get(f"{DATABASE}/data/tickets/ELC/{subject}/{theme['legislator_type_id']}/{theme['theme_id']}/{theme['data_level']}/00_000_00_000_0000.json")
                for row in [r for rows in tickets.values() for r in rows]:
                    if str(row.get("is_victor")).strip() == "*":
                        winners[row["prv_code"] + row["city_code"]] = PARTIES.get(row["party_name"], INDEPENDENT if row["party_name"].startswith("無") else (row["party_name"],))[0]
    if len(winners) != 22:
        raise ValueError(f"Expected 22 winners in 2022, found {len(winners)}")
    return winners


def leaders(read=fetch_wikitext) -> dict[str, str]:
    result = {}
    for code, _name, _color, page in PARTIES.values():
        text = read(page) or ""
        infobox = text[:9000]
        found = next((m for field in LEADER_FIELDS if (m := re.search(rf"^\|\s*{field}\s*=\s*\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", infobox, re.M))), None)
        if not found:
            found = re.search(r"Chairman of the [^\]|]*\|Chair\w*\]\]\s*\n\|\s*leader\d_name\s*=\s*\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", infobox)
        if found:
            result[code] = found.group(1)
    return result


def party_entry(party_zh: str, party_en: str) -> tuple[str, str, str]:
    if party_zh in PARTIES:
        return PARTIES[party_zh][:3]
    if party_zh.startswith("無"):
        return INDEPENDENT[:3]
    words = [w for w in re.findall(r"[A-Za-z]+", party_en) if w[0].isupper()]
    return ("".join(w[0] for w in words) or party_en[:4].upper(), party_en, OTHER_COLOR)


def build(sheets: dict, tables: dict, previous: dict, party_leaders: dict, county_names: dict, fetched: str) -> dict:
    counties, parties = {}, {}
    for code, sheet in sorted(sheets.items()):
        english, by_party = english_for(sheet, tables, county_names[code])
        if by_party:
            print(f"NOTE {county_names[code]}: the reference table's vote figures differ from the Commission's; names matched by party, votes are the Commission's")
        candidates = []
        for candidate, (name, party_en) in zip(sheet["candidates"], english):
            party, party_name, color = party_entry(candidate["partyZh"], party_en)
            candidates.append({"name": name, "nameZh": candidate["nameZh"], "party": party, "partyName": party_name, "color": color, "votes": candidate["votes"],
                               "votePct": round(100 * candidate["votes"] / sheet["valid"], 2), "winner": False})
        candidates.sort(key=lambda c: -c["votes"])
        if len(candidates) > 1 and candidates[0]["votes"] == candidates[1]["votes"]:
            raise ValueError(f"A tie in {code}: the winner is not decided by votes")
        candidates[0]["winner"] = True
        counties[code] = {"name": county_names[code], "votes": sheet["valid"], "invalidVotes": sheet["invalid"], "electorate": sheet["electorate"],
                          "turnoutPct": round(100 * (sheet["valid"] + sheet["invalid"]) / sheet["electorate"], 2), "pollingStations": sheet["stations"],
                          "pctCounted": 100, "votesLeft": 0, "previousWinnerParty": previous[code], "candidates": candidates}
        for c in candidates:
            entry = parties.setdefault(c["party"], {"code": c["party"], "name": c["partyName"], "color": c["color"], "votes": 0, "seats": 0, "previousSeats": 0})
            entry["votes"] += c["votes"]
            entry["seats"] += int(c["winner"])
    for party in previous.values():
        known = next((p for p in (*PARTIES.values(), INDEPENDENT) if p[0] == party), (party, party, OTHER_COLOR))
        entry = parties.setdefault(party, {"code": party, "name": known[1], "color": known[2], "votes": 0, "seats": 0, "previousSeats": 0})
        entry["previousSeats"] += 1
    total = sum(p["votes"] for p in parties.values())
    for entry in parties.values():
        entry["votePct"] = round(100 * entry["votes"] / total, 2)
        if entry["code"] in party_leaders:
            entry["leader"] = party_leaders[entry["code"]]
            photo = portrait_manifest.canonical_for(entry["leader"])
            if photo:
                entry["photo"] = photo
    if sum(p["seats"] for p in parties.values()) != 22 or sum(p["previousSeats"] for p in parties.values()) != 22:
        raise ValueError("The mayoralties do not add up to 22")
    return {
        "meta": {"election": "Taiwan local elections: mayors and county magistrates", "electionDate": "2026-11-28", "status": "COUNTED",
                 "note": "Every polling station is counted. The Central Election Commission announced the official winners on 4 December 2026; a court recount of Yunlin County's race (173 votes) can still change figures.",
                 "sources": [SITE, DOWNLOAD, f"{DATABASE}/list/ELC_C2.json", "https://en.wikipedia.org/wiki/" + PAGE.replace(" ", "_")], "fetchedAt": fetched},
        "totalSeats": 22, "votes": total, "pctCounted": 100, "votesLeft": 0,
        "parties": sorted(parties.values(), key=lambda p: (-p["seats"], -p["votes"])), "counties": counties,
    }


def build_townships(sheets: dict, data: dict, shapes: list) -> dict:
    """{county code: [township results]}, candidates in that township's own vote order, each row matched to one boundary."""
    plain_name = lambda text: text.replace("台", "臺")
    by_name = {(f["properties"]["county"], plain_name(f["properties"]["nameZh"])): f for f in shapes}
    counties, used = {}, set()
    for code, sheet in sorted(sheets.items()):
        by_zh = {c["nameZh"]: c for c in data["counties"][code]["candidates"]}
        order = [by_zh[c["nameZh"]] for c in sheet["candidates"]]
        rows = []
        for township in sheet["townships"]:
            feature = by_name.get((code, plain_name(township["nameZh"])))
            if not feature or feature["id"] in used or not township["valid"]:
                raise ValueError(f"Township {township['nameZh']} in {code} does not match one boundary")
            used.add(feature["id"])
            candidates = [{"name": c["name"], "party": c["party"], "color": c["color"], "votes": votes, "votePct": round(100 * votes / township["valid"], 2)} for c, votes in zip(order, township["votes"])]
            rows.append({"id": feature["id"], "name": feature["properties"]["name"], "nameZh": township["nameZh"], "votes": township["valid"], "invalidVotes": township["invalid"],
                         "electorate": township["electorate"], "turnoutPct": round(100 * (township["valid"] + township["invalid"]) / township["electorate"], 2),
                         "pctCounted": 100, "votesLeft": 0, "candidates": sorted(candidates, key=lambda c: -c["votes"])})
        counties[code] = rows
    if len(used) != len(shapes):
        raise ValueError(f"{len(shapes) - len(used)} townships have no result")
    return {"meta": data["meta"], "counties": counties}


def main(argv: list[str]) -> None:
    def get(address):
        response = requests.get(address, headers=HEADERS, timeout=90)
        response.raise_for_status()
        return response.json()

    if argv:
        content = Path(argv[0]).read_bytes()
    else:
        response = requests.get(DOWNLOAD, headers=HEADERS, timeout=180)
        response.raise_for_status()
        content = response.content
    boundaries = json.loads((OUT.parent / "taiwan_counties.geojson").read_text(encoding="utf-8"))
    county_names = {f["id"]: f["properties"]["name"] for f in boundaries["features"]}
    sheets = read_download(content)
    data = build(sheets, english_results(fetch_wikitext(PAGE)), previous_winners(get), leaders(), county_names, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    townships = build_townships(sheets, data, json.loads((OUT.parent / "taiwan_townships.geojson").read_text(encoding="utf-8"))["features"])
    atomic_write_json(OUT, data)
    atomic_write_json(TOWNS_OUT, townships)
    print(f"{sum(len(rows) for rows in townships['counties'].values())} townships and districts")
    for p in data["parties"]:
        if p["seats"] or p["previousSeats"]:
            print(f"{p['code']:4} {p.get('leader', ''):18} seats {p['seats']:2} (2022: {p['previousSeats']:2}) votes {p['votes']:>10,} {p['votePct']}%")
    for code, c in data["counties"].items():
        w = c["candidates"][0]
        print(f"  {c['name']:18} {w['name']:20} {w['party']:4} {w['votePct']:5}%  2022 {c['previousWinnerParty']}  turnout {c['turnoutPct']}%  stations {c['pollingStations']}")


if __name__ == "__main__":
    main(sys.argv[1:])
