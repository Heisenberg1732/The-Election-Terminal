"""Loads New Jersey's municipal results for 3 November 2026 from the Division of Elections' official results PDFs (certified, dated 12/2/2026).

The Division publishes one PDF per county for the U.S. Senate race and one per congressional district for the U.S. House, each a table of municipalities with one column per candidate.
https://www.nj.gov/state/elections/election-information-2026.shtml lists them. Every file's rows must add up to its own totals (a "Federal Overseas" row is unassigned and is kept out
of the municipalities, but is part of the totals), every municipality must match exactly one on the map, and every candidate exactly one in the app, or nothing is stored.

    python -m ingestion.load_new_jersey_municipal                  # download the PDFs, check them, write nothing
    python -m ingestion.load_new_jersey_municipal --apply          # store the rows (safe to re-run; run it on the server too)
    python -m ingestion.load_new_jersey_municipal --dir PATH       # use PDFs saved in PATH instead of downloading them (senate_<county>.pdf, house_<n>.pdf)
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path

import pdfplumber
import requests
from sqlalchemy.orm import joinedload

from app.geo.municipal_boundaries import state_path
from app.models.election import Office, OfficeType, Race, ResultSnapshot
from ingestion.load_municipal_results import fold, load_rows

STATE = "34"
ELECTION_DATE = date(2026, 11, 3)
BASE = "https://www.nj.gov/state/elections/assets/pdf/election-results/2026/"
COUNTIES = ("atlantic", "bergen", "burlington", "camden", "capemay", "cumberland", "essex", "gloucester", "hudson", "hunterdon", "mercer", "middlesex", "monmouth", "morris", "ocean",
            "passaic", "salem", "somerset", "sussex", "union", "warren")
SOURCE_NAME = "New Jersey Division of Elections official general election results (by municipality)"
SOURCE_URL = "https://www.nj.gov/state/elections/election-information-2026.shtml"
KINDS = {"boro": "borough", "borough": "borough", "twp": "township", "township": "township", "townshp": "township", "city": "city", "town": "town", "village": "village"}
ALIASES = {                                                                       # how a county's own printed name differs from the Census name (spelling slips and short forms)
    "orange": "cityoforange", "southorange": "southorangevillage", "peapackgladstone": "peapackandgladstone", "hacketstown": "hackettstown",
    "cityoftrenton": "trenton", "margate": "margatecity", "ventnor": "ventnorcity", "phillpsburg": "phillipsburg", "tavistok": "tavistock", "estellemanor": "estellmanor",
}
OVERRIDES = {("hunterdon", "Clinton"): ("town", "clinton")}                         # House 7 prints the town as just "Clinton" beside "Clinton Twp"
UNALLOCATED = re.compile(r"Federal Over\w+|Emergency")                                # votes the county does not tie to a municipality: kept in the totals, never put on the map
NUMBER = re.compile(r"^[\d,]+$")


HEADING_OFFSET = 38.0        # a candidate's heading is centred about this many points left of the right edge of the figures under it


def _lines(page) -> list[list[dict]]:
    grouped: list[list[dict]] = []
    for word in sorted(page.extract_words(), key=lambda w: (w["top"], w["x0"])):               # words whose tops differ by under 2 points are on one line
        if grouped and abs(word["top"] - grouped[-1][0]["top"]) < 2:
            grouped[-1].append(word)
        else:
            grouped.append([word])
    merged: list[list[dict]] = []
    for line in grouped:                                                                  # a figure printed a few points off its row's line (New Brunswick's first column) belongs to that row
        if merged and all(NUMBER.match(w["text"]) for w in line) and line[0]["x0"] > 100 and 0 < line[0]["top"] - merged[-1][0]["top"] < 5:
            merged[-1].extend(line)
        else:
            merged.append(line)
    return [sorted(line, key=lambda w: w["x0"]) for line in merged]


def parse(path: str) -> dict:
    """{title, district (House files), columns: [heading text per candidate column], rows: [(county, label, [votes])], totals: [votes]}.
    Columns are found by position, since the House files stagger and wrap candidate headings and leave a figure blank where a column has none; the rows must add up to the file's own totals."""
    cells: list[tuple[str, str, list[tuple[float, int]]]] = []                                # (county, label, [(right edge, votes)])
    heading_words: list[dict] = []
    title = district = county = None
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            ordered = _lines(page)
            text = [" ".join(w["text"] for w in line) for line in ordered]
            head = text.index("General Election Results")
            title = title or text[0]
            place = text[head + 1]
            if place.endswith(" County"):
                county = place[: -len(" County")]
            else:
                found = re.fullmatch(r"Congressional District (\d+)", place)
                if not found:
                    raise ValueError(f"{path}: unexpected heading {place!r}")
                district = found.group(1)
            first = next(i for i in range(head + 2, len(ordered)) if any(NUMBER.match(w["text"]) for w in ordered[i]))
            if page is pdf.pages[0]:
                heading_words += [w for line, t in zip(ordered[head + 2:first], text[head + 2:first]) if not t.startswith("MUNICIPALITIES") and not t.endswith(" County") for w in line]
            for line, t in zip(ordered[head + 2:], text[head + 2:]):
                if t.startswith(("NJDOE", "Page")):
                    continue
                if len(line) == 1 and NUMBER.match(line[0]["text"]) and line[0]["x0"] < 100:             # a page number in the margin, not a figure
                    continue
                numbers: list[dict] = []
                for word in reversed(line):
                    if not NUMBER.match(word["text"]):
                        break
                    numbers.insert(0, word)
                label = " ".join(w["text"] for w in line[: len(line) - len(numbers)]).strip()
                if not numbers:
                    if label.endswith(" County"):
                        county = label[: -len(" County")]
                    continue
                cells.append((county, label, [(w["x1"], int(w["text"].replace(",", ""))) for w in numbers]))
    total_line = next((c for c in cells if c[1] == "Total" or re.fullmatch(r"District( \d+)? Totals", c[1])), None)
    if total_line is None:
        raise ValueError(f"{path}: no total line")
    edges = [x for x, _ in total_line[2]]
    width = len(edges)

    def row_values(figures):
        values = [0] * width
        for x, votes in figures:
            nearest = min(range(width), key=lambda k: abs(edges[k] - x))
            if abs(edges[nearest] - x) > 20 or values[nearest]:
                raise ValueError(f"{path}: a figure at {x:.0f} does not belong to one column")
            values[nearest] = votes
        return values

    rows, overseas, county_totals, totals = [], {}, {}, None
    for county, label, figures in cells:
        values = row_values(figures)
        if label == "Total" or re.fullmatch(r"District( \d+)? Totals", label):
            totals = values
        elif label.endswith(" Totals"):
            county_totals[label[: -len(" Totals")]] = values
        elif UNALLOCATED.fullmatch(label):
            overseas[county] = [a + b for a, b in zip(overseas.get(county, [0] * width), values)]
        else:
            rows.append((county, label, values))
    everything = [r[2] for r in rows] + list(overseas.values())
    if [sum(col) for col in zip(*everything)] != totals:
        raise ValueError(f"{path}: the rows do not add up to the file's total")
    for name, expected in county_totals.items():
        mine = [r[2] for r in rows if r[0] == name] + [v for k, v in overseas.items() if k == name]
        if [sum(col) for col in zip(*mine)] != expected:
            raise ValueError(f"{path}: {name} County's rows do not add up to its total")
    headings: list[list[dict]] = [[] for _ in range(width)]
    for word in heading_words:
        k = min(range(width), key=lambda k: abs(edges[k] - (word["x0"] + word["x1"]) / 2 - HEADING_OFFSET))
        headings[k].append(word)
    columns = [" ".join(w["text"] for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"]))) for words in headings]
    return {"title": title, "district": district, "columns": columns, "rows": rows, "totals": totals}


def municipalities() -> dict[str, list[dict]]:
    """county name (folded) -> the municipalities on the map in it, with their GEOID, kind and bare name."""
    out: dict[str, list[dict]] = {}
    for feature in json.loads(state_path(STATE).read_text(encoding="utf-8"))["features"]:
        p = feature["properties"]
        base = p["name"].split(" (")[0]
        if base.lower().endswith(" " + p["kind"]):
            base = base[: -len(p["kind"]) - 1]
        out.setdefault(fold(p["county_name"]), []).append({"geoid": p["fips"], "kind": p["kind"], "bare": _bare(base)})
    return out


def _bare(name: str) -> str:
    name = re.sub(r"\bmt\b\.?", "mount", name.lower())
    name = re.sub(r"\bst\b\.?", "saint", name)
    return re.sub("[^a-z0-9]", "", name)


def resolve(county: str, label: str, index: dict[str, list[dict]]) -> str:
    """The GEOID of the one municipality in `county` the PDF's label names ("Buena Boro", "Galloway Twp.", or a bare name where the county's list leaves out the type)."""
    words = label.replace(".", "").split()
    if len(words) > 2 and words[-1].lower() == "of":
        words = words[:-1]                                                        # "Bridgeton City of"
    kind = KINDS.get(words[-1].lower()) if len(words) > 1 else None
    bare = ALIASES.get(_bare(" ".join(words[:-1] if kind else words)), _bare(" ".join(words[:-1] if kind else words)))
    whole = ALIASES.get(_bare(" ".join(words)), _bare(" ".join(words)))
    units = index[fold(county)]
    if (fold(county), label) in OVERRIDES:
        wanted_kind, wanted_bare = OVERRIDES[(fold(county), label)]
        units = [u for u in units if u["kind"] == wanted_kind and u["bare"] == wanted_bare]
        kind, bare, whole = None, wanted_bare, wanted_bare
    hits = [u for u in units if u["bare"] == bare and (kind is None or u["kind"] == kind)]
    if not hits:                                                    # the printed name is the whole name ("Atlantic City", "Egg Harbor City"): tried before the name alone, or it would find "Egg Harbor" township
        hits = [u for u in units if u["bare"] == whole]
    if not hits and kind:                                           # "Washington Twp" where the map calls it a town, and the like: the name alone, if one place has it
        hits = [u for u in units if u["bare"] == bare]
    if len(hits) != 1:
        raise ValueError(f"{label!r} in {county} County matches {len(hits)} municipalities")
    return hits[0]["geoid"]


def _tokens(name: str) -> list[str]:
    return [w for w in re.sub(r"[^a-z0-9 ]", " ", name.lower().replace("-", " ")).split() if w not in {"jr", "sr", "ii", "iii"}]


def _held(db, race_id: int) -> dict[int, int]:
    rows = (db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.is_(None)).order_by(ResultSnapshot.timestamp, ResultSnapshot.id).all())
    return {row.candidate_id: row.votes or 0 for row in rows}


def columns_for(race: Race, columns: list[str], totals: list[int], held: dict[int, int]) -> dict[int, int]:
    """candidate id -> column index. A person entered twice in the app ("Chris Smith" / "Christopher Smith") is the one with votes; each match is checked against the votes the app holds."""
    found: dict[int, int] = {}
    for index, heading in enumerate(columns):
        words = set(_tokens(heading))
        hits = []
        for c in race.candidates:
            want = _tokens(c.name or "")
            if c.withdrawn or not want or (c.name or "").lower() == "write-in" or want[-1] not in words:
                continue
            if want[0] in words or any(w.startswith(want[0]) or want[0].startswith(w) for w in words if len(w) > 2):
                hits.append(c)
            elif held.get(c.id) and abs(held[c.id] - totals[index]) <= 0.02 * totals[index]:                   # same surname and the app's own votes agree ("Nellie" / "Nelida" Pou)
                hits.append(c)
        if hits:
            best = max(hits, key=lambda c: (held.get(c.id, 0), -c.id))
            if held.get(best.id) and abs(held[best.id] - totals[index]) > 0.02 * totals[index]:
                raise ValueError(f"race {race.id}: {best.name} is {held[best.id]:,} in the app but column {index + 1} ({heading!r}) adds to {totals[index]:,}")
            found[best.id] = index
    return found


def rows_for(db, files: list[tuple[str, dict]]) -> tuple[list[dict], list[str]]:
    index = municipalities()
    races = db.query(Race).options(joinedload(Race.office), joinedload(Race.candidates)).join(Office).filter(Office.state_fips == STATE, Race.election_date == ELECTION_DATE,
                                                                                                           Race.election_type == "GENERAL").all()
    out, notes, seen, statewide, problems = [], [], set(), {}, set()
    for path, parsed in files:
        if parsed["district"]:
            wanted = [r for r in races if r.office.type == OfficeType.HOUSE and r.office.district == parsed["district"].zfill(2)]
        else:
            wanted = [r for r in races if r.office.type == OfficeType.SENATE]
        if len(wanted) != 1:
            raise ValueError(f"{path}: {len(wanted)} races in the app")
        race = wanted[0]
        held = _held(db, race.id)
        columns = columns_for(race, parsed["columns"], parsed["totals"], {} if not parsed["district"] else held)     # a county file holds one county's votes: the whole-state check is below
        if not parsed["district"]:
            for candidate_id, column in columns.items():
                statewide[(race.id, candidate_id)] = statewide.get((race.id, candidate_id), 0) + parsed["totals"][column]
        named = [c.name for c in race.candidates if not c.withdrawn and c.id not in columns and (c.name or "").lower() != "write-in" and c.party not in ("other",)]
        if named:
            notes.append(f"race {race.id} ({parsed['title']} {parsed['district'] or Path(path).stem}): not in the PDF: {', '.join(named)}")
        unmatched = [h for i, h in enumerate(parsed["columns"]) if i not in columns.values() and parsed["totals"][i] >= 0.01 * sum(parsed["totals"])]
        if unmatched:
            raise ValueError(f"{path}: {unmatched} is on the ballot but not in the app")
        for county, label, values in parsed["rows"]:
            try:
                geoid = resolve(county, label, index)
            except ValueError as error:
                problems.add(str(error))
                continue
            key = (race.id, geoid)
            if key in seen:
                raise ValueError(f"{path}: {label} in {county} appears twice for race {race.id}")
            seen.add(key)
            for candidate_id, column in columns.items():
                out.append({"race_id": str(race.id), "geoid": geoid, "candidate_id": str(candidate_id), "votes": str(values[column]), "total_votes": str(sum(values)),
                            "pct_reporting": "1", "is_final": "true", "source_name": SOURCE_NAME, "source_url": SOURCE_URL})
    if problems:
        raise ValueError("unplaced municipalities:\n  " + "\n  ".join(sorted(problems)))
    for (race_id, candidate_id), votes in statewide.items():
        stored = _held(db, race_id).get(candidate_id)
        if stored and abs(stored - votes) > 0.02 * votes:
            raise ValueError(f"race {race_id}: candidate {candidate_id} is {stored:,} in the app but the 21 county files add to {votes:,}")
    return out, notes


def fetch(directory: Path | None) -> list[tuple[str, dict]]:
    names = [f"senate_{c}" for c in COUNTIES] + [f"house_{n}" for n in range(1, 13)]
    urls = {f"senate_{c}": f"2026-official-general-results-us-senate-{c}.pdf" for c in COUNTIES} | {f"house_{n}": f"2026-official-general-results-us-house-district{n}.pdf" for n in range(1, 13)}
    files = []
    for name in names:
        if directory is not None:
            path = str(directory / f"{name}.pdf")
        else:
            import tempfile
            response = requests.get(BASE + urls[name], timeout=60, headers={"User-Agent": "ElectionTerminal/1.0"})
            response.raise_for_status()
            handle = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
            handle.write(response.content)
            handle.close()
            path = handle.name
        files.append((name, parse(path)))
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="store the rows (otherwise only check)")
    parser.add_argument("--dir", type=Path, help="a folder of saved PDFs named senate_<county>.pdf and house_<n>.pdf")
    args = parser.parse_args(argv)
    files = fetch(args.dir)
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        rows, notes = rows_for(db, files)
        result = load_rows(db, rows, dry_run=not args.apply)
    finally:
        db.close()
    print(f"{len(files)} files: {'stored' if args.apply else 'would store'} {result['loaded']} rows for {result['municipalities']} municipalities in races {result['races']}")
    for note in notes:
        print("  note:", note)
    for reason in result["rejected"][:20]:
        print("  rejected:", reason)
    return 1 if result["rejected"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
