"""Adds the votes a department panel has no candidate row for to Peru's and Colombia's department data, so that a panel's shares add to 100.

Both files list only the main candidates per department. The rest is read, as vote counts, from the "By department" tables of the English Wikipedia article on the Peruvian election
("Others") and the Spanish one on the Colombian election (every other candidate, and "En blanco", which Colombia counts as a valid vote). Written only when every department's listed
votes are found in exactly one table row whose figures check (its ballots add up to the total printed beside them, or, in Colombia's table, its votes reproduce the printed shares).

Usage:
  python -m ingestion.build_department_other_votes [--apply]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"
AGENT = "Mozilla/5.0 ElectionTerminal/1.0"


def wikitext(language: str, title: str) -> str:
    query = urlencode({"action": "parse", "page": title, "prop": "wikitext", "format": "json", "redirects": 1})
    with urlopen(Request(f"https://{language}.wikipedia.org/w/api.php?{query}", headers={"User-Agent": AGENT}), timeout=40) as reply:
        return json.load(reply)["parse"]["wikitext"]["*"]


def tables_after(text: str, heading: str) -> list[str]:
    """The first table under every section heading that matches."""
    found = []
    for match in re.finditer(rf"(?m)^=+\s*{heading}\s*=+\s*$", text):
        start = text.index("{|", match.end())
        found.append(text[start:text.index("\n|}", start)])
    return found


def cells(row: str) -> list[str]:
    row = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", row)
    row = re.sub(r"\{\{color\|[^|{}]*\|([^{}]*)\}\}", r"\1", row)
    row = re.sub(r"\{\{[^{}]*\}\}", "", row)
    parts = re.split(r"\|\||!!|\n\s*[|!]", "\n" + row)
    return [part.rsplit("|", 1)[-1].replace("&nbsp;", "").replace("'", "").strip() for part in parts[1:]]


def numbers(row: str, *, thousands: str) -> list[int]:
    """The vote counts of a row, in order; shares (anything with a percent sign or a decimal mark) are skipped."""
    pattern = re.compile(r"\d{1,3}(?:,\d{3})*|\d+" if thousands == "," else r"\d+")
    packed = (re.sub(r"\s", "", cell) for cell in cells(row))      # some cells group thousands with a space
    return [int(cell.replace(",", "")) for cell in packed if pattern.fullmatch(cell)]


def table_rows(table: str, *, thousands: str) -> list[list[int]]:
    return [found for row in table.split("\n|-") if len(found := numbers(row, thousands=thousands)) >= 6]


def peru_rows(table: str) -> list[list[int]]:
    """[7 candidates, others] per row; a row counts only when they, the blank and the spoilt ballots add to its turnout."""
    return [row[:8] for row in table_rows(table, thousands=",") if len(row) == 11 and sum(row[:10]) == row[10]]


def colombia_rows(table: str, candidates: int) -> list[list[int]]:
    """[every candidate..., blank] per row. A row counts when its votes, spoilt and unmarked ballots add to its total, or when they reproduce the shares printed beside them:
    the table has a few mistyped totals and a mistyped share, never both in one row."""
    kept, size = [], candidates + 1
    for raw in table.split("\n|-"):
        found = numbers(raw, thousands="")
        votes = found[:size]
        shares = [float(cell.replace(",", ".")) for cell in cells(raw) if re.fullmatch(r"\d{1,3},\d+", cell)][:size]
        base = sum(votes)
        if len(votes) != size or not base:
            continue
        adds_up = len(found) == size + 3 and sum(found[:-1]) == found[-1]
        if adds_up or (len(shares) == size and all(abs(100 * v / base - s) <= 0.02 for v, s in zip(votes, shares))):
            kept.append(votes)
    return kept


def match(rows: list[list[int]], votes: list[int], name: str) -> list[int]:
    wanted = sorted(votes)
    hits = [row for row in rows if not (set(wanted) - set(row))]
    if len(hits) != 1:
        raise ValueError(f"{name}: {len(hits)} table rows carry the listed votes {votes}")
    return hits[0]


PERU_ABROAD_OTHERS = 49430          # the same table's "abroad" row (also PERU_OVERSEAS_PROPS in map_app.js)


def add_peru(geo: dict, rows: list[list[int]]) -> None:
    geo.get("properties", {}).get("peruvians_abroad", {}).get("round1", {})["others_votes"] = PERU_ABROAD_OTHERS
    for feature in geo["features"]:
        props = feature["properties"]
        listed = [c["votes"] for c in props["round1"]["candidates"]]
        row = match(rows, listed, props["name"])
        if sum(row[:7]) != sum(listed):
            raise ValueError(f"{props['name']}: the seven listed candidates do not match the table")
        props["round1"]["others_votes"] = row[7]


def add_colombia(geo: dict, first: list[list[int]], second: list[list[int]]) -> None:
    for feature in geo["features"]:
        props = feature["properties"]
        listed = [c["votes"] for c in props["round1"]["candidates"]]
        row = match(first, listed, props["name"])
        props["round1"]["blank_votes"] = row[-1]
        props["round1"]["others_votes"] = sum(row[:-1]) - sum(listed)
        runoff = props["round2"]
        row = match(second, [runoff["espriella_votes"], runoff["cepeda_votes"]], props["name"])
        runoff["blank_votes"] = row[-1]


def main(apply: bool) -> None:
    peru_table = tables_after(wikitext("en", "2026 Peruvian general election"), "By department")[0]
    colombia = wikitext("es", "Elecciones presidenciales de Colombia de 2026")
    first_table, second_table = tables_after(colombia, "Por departamentos?")[:2]
    done = {}
    for file, fill in (("peru_regions.geojson", lambda geo: add_peru(geo, peru_rows(peru_table))),
                       ("colombia_departments.geojson", lambda geo: add_colombia(geo, colombia_rows(first_table, 13), colombia_rows(second_table, 2)))):
        raw = (DATA / file).read_bytes().decode("utf-8")
        geo = json.loads(raw)
        fill(geo)
        done[file] = geo, raw
        print(f"{file}: {len(geo['features'])} departments matched")
    for label, rows in (("Colombia consulates, round 1", colombia_rows(first_table, 13)), ("Colombia consulates, round 2", colombia_rows(second_table, 2))):
        marker = 319988 if "round 1" in label else 390949
        print(label, [row for row in rows if marker in row])
    if not apply:
        print("Dry run: nothing written.")
        return
    for file, (geo, raw) in done.items():
        compact = '": ' not in raw[:2000]
        text = json.dumps(geo, ensure_ascii="\\u" in raw, separators=(",", ":") if compact else (", ", ": "))
        (DATA / file).write_bytes(text.encode("utf-8"))
        print("written", file)


if __name__ == "__main__":
    main("--apply" in sys.argv)
