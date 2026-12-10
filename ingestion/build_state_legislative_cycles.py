"""The 2027 and 2028 state legislative elections, built to be shown by the same map as 2026's.

Two steps:

  python -m ingestion.build_state_legislative_cycles build     writes, from the sources below, which seats are up and who has declared:
        app/static/data/legislative/manifest_2027.json, manifest_2028.json
        app/static/data/state_legislature_control_<year>.json, state_legislature_balance_<year>.json
        ingestion/state_legislative_2027_declared.json
  python -m ingestion.build_state_legislative_cycles load      adds those races and candidates to the database (only adds; safe to re-run).
                                                               It changes the database: run it on the server too.

Sources
  2027: four states elect every seat of both chambers (Louisiana, Mississippi, New Jersey, Virginia). Candidates are the ones Wikipedia's district-by-district articles list under "Declared".
  2028: seat counts come from the summary table of "2024 United States state legislative elections" -- a chamber's seats come round again four years later. Which districts of a
  staggered chamber are up is read off the database: the ones with no 2026 general election (or, where odd and even districts alternate, the half that did not have its regular election in 2026).
  A chamber is only filled in when that list has exactly the number of seats the table gives.
  NOT built: the senates with 2-4-4 year terms (Arkansas, Delaware, Florida, Hawaii, Illinois, Texas), whose 2024 seats do not say which are up in 2028, and any staggered
  chamber whose 2026 districts are incomplete. Those are marked "unsourced" and shown as such, never guessed. Boundaries are the 2026 ones.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, RaceStatus
from app.services.wikipedia_legislative import norm_district_id
from ingestion.atomic_write import atomic_write_json
from ingestion.build_us_2028 import primaries as primaries_2028

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static" / "data"
LEG = STATIC / "legislative"
DECLARED = ROOT / "ingestion" / "state_legislative_2027_declared.json"

SUMMARY_PAGE = "2024 United States state legislative elections"
FOUR_YEAR_ODD = {"LA", "MS", "NJ", "VA"}
IRREGULAR_UPPER = {"AR", "DE", "FL", "HI", "IL", "TX"}          # 2-4-4 year terms: 2024's seats are not 2028's
ELECTIONS_2027 = {
    # abbr: general election day, primary day (None: Louisiana's one all-party ballot, with a later runoff only where needed)
    "LA": ("2027-10-09", None),
    "MS": ("2027-11-02", "2027-08-03"),
    "NJ": ("2027-11-02", "2027-06-08"),
    "VA": ("2027-11-02", "2027-06-15"),
}
GENERAL_2028 = "2028-11-07"
DECLARED_PAGES = {
    ("NJ", "upper"): "2027 New Jersey Senate election",
    ("NJ", "lower"): "2027 New Jersey General Assembly election",
    ("VA", "upper"): "2027 Virginia Senate election",
    ("VA", "lower"): "2027 Virginia House of Delegates election",
    ("MS", "upper"): "2027 Mississippi State Senate election",
    ("MS", "lower"): "2027 Mississippi House of Representatives election",
    ("LA", "upper"): "2027 Louisiana State Senate election",
    ("LA", "lower"): "2027 Louisiana House of Representatives election",
}
PARTY = {"democratic": "DEM", "republican": "REP", "libertarian": "LIB", "green": "GRN", "independent": "IND"}


def fetch(title: str, cache: Path | None) -> str:
    path = cache / (title.replace(" ", "_") + ".txt") if cache else None
    if path and path.exists():
        return path.read_text(encoding="utf-8")
    from ingestion.load_wikipedia_polls import fetch_wikitext

    text = fetch_wikitext(title)
    text = text if isinstance(text, str) or text is None else text[0]
    if not text:
        raise RuntimeError(f"Wikipedia has no page '{title}'")
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    time.sleep(2)
    return text


# ---- which seats are up ------------------------------------------------------------------------------------------------------------------------------------

def parse_summary(text: str) -> dict[str, dict[str, tuple[int, int]]]:
    """{state name: {"upper": (seats up, seats), "lower": (...)}} from the summary table of an "<year> United States state legislative elections" article."""
    start = text.index("==Summary table==")
    table = text[start:text.index("\n|}", start)]
    out: dict[str, dict[str, tuple[int, int]]] = {}
    for row in re.split(r"^\|-.*$", table, flags=re.M):
        name = re.search(r'^!\s*scope="row"\s*\|\s*\[\[(?:[^\]|]*\|)?([^\]]+)\]\]', row, flags=re.M)
        if not name:
            continue
        cells = []
        for line in row.splitlines():
            if line.startswith("|"):
                cell = re.sub(r"\{\{.*\}\}|<ref.*?(</ref>|/>)", "", line[1:]).strip()
                cells.append(cell)
        if len(cells) < 4:
            continue
        chambers = {"upper": (int(cells[0]), int(cells[1]))}
        if len(cells) >= 8:
            chambers["lower"] = (int(cells[4]), int(cells[5]))
        out[name.group(1).strip()] = chambers
    if len(out) < 49:
        raise RuntimeError(f"only {len(out)} states read from the summary table")
    return out


def district_ids(fips: str, key: str) -> list[str]:
    return [f["id"] for f in json.loads((LEG / f"{fips}_{key}.geojson").read_text(encoding="utf-8"))["features"]]


def office_type(fips: str, key: str) -> OfficeType:
    if key.startswith("lower"):
        return OfficeType.STATE_HOUSE if fips == "02" else OfficeType.STATE_LEG_LOWER
    return OfficeType.STATE_LEG_UPPER


def districts_voted_2026(db, fips: str, key: str) -> set[str]:
    rows = (db.query(Office.district).join(Race, Race.office_id == Office.id)
            .filter(Office.state_fips == fips, Office.type == office_type(fips, key), Race.election_type == ElectionType.GENERAL,
                    Race.is_special.is_(False), Race.election_date >= date(2026, 1, 1), Race.election_date <= date(2026, 12, 31)).distinct().all())
    return {norm_district_id(d) for (d,) in rows if d}


def seats_in(ids: list[str], all_ids: list[str], total: int, abbr: str) -> int | None:
    """Seats those districts elect. North Dakota's House has two a district, one where a district is split into A and B."""
    if abbr == "ND" and total > len(all_ids):
        return sum(1 if re.search(r"[A-Za-z]$", i) else 2 for i in ids)
    return None if total % len(all_ids) else len(ids) * (total // len(all_ids))


def staggered_districts(all_ids: list[str], voted: set[str], up: int, total: int, up_2026: int, abbr: str = "") -> list[str] | None:
    """The districts of a staggered chamber that vote in 2028, or None unless the answer comes to exactly `up` seats.

    Normally: those that did not vote in 2026. Some also held a mid-term vacancy election in 2026, which hides them from that rule; where the chamber alternates by district
    number (every odd district voted in 2026, or every even one), 2028's are the whole other half."""
    if up == len(all_ids) and up < total:                      # two seats a district, one of them each time (West Virginia's Senate)
        return list(all_ids)
    rest = [i for i in all_ids if norm_district_id(i) not in voted]
    if seats_in(rest, all_ids, total, abbr) == up and total - up == up_2026:
        return rest
    number = {i: int(m.group(0)) for i in all_ids if (m := re.search(r"\d+", i))}
    if len(number) != len(all_ids):
        return None
    for parity in (0, 1):
        voted_half = [i for i in all_ids if number[i] % 2 == parity]
        other_half = [i for i in all_ids if number[i] % 2 != parity]
        extra = [i for i in other_half if norm_district_id(i) in voted]
        if all(norm_district_id(i) in voted for i in voted_half) and len(extra) * 4 <= len(other_half) and seats_in(other_half, all_ids, total, abbr) == up:
            return other_half
    return None


def manifest_for(year: int, base: dict, summary: dict | None, db) -> dict:
    states = []
    for s in base["states"]:
        chambers = []
        for c in s["chambers"]:
            entry = {k: c[k] for k in ("key", "layer", "name", "descriptor", "seats_total")}
            entry["seats_up"] = 0
            upper = c["key"] != "lower"
            if year == 2027 and s["abbr"] in FOUR_YEAR_ODD:
                entry.update(seats_up=c["seats_total"], districts=district_ids(s["fips"], c["key"]))
            elif year == 2028 and s["abbr"] not in FOUR_YEAR_ODD:
                if upper and s["abbr"] in IRREGULAR_UPPER:
                    entry["unsourced"] = "Which seats are up in 2028 is not sourced yet"
                else:
                    up, total = summary[s["name"]]["upper" if upper else "lower"]
                    if total != c["seats_total"]:
                        raise RuntimeError(f"{s['abbr']} {c['key']}: table says {total} seats, the map has {c['seats_total']}")
                    if up:
                        ids = district_ids(s["fips"], c["key"])
                        if up != total:
                            ids = staggered_districts(ids, districts_voted_2026(db, s["fips"], c["key"]), up, total, c["seats_up"], s["abbr"])
                        if ids is None:
                            entry.update(seats_up=up, unsourced="Which districts are up in 2028 is not sourced yet")
                        else:
                            entry.update(seats_up=up, districts=ids)
            chambers.append(entry)
        state = {"abbr": s["abbr"], "fips": s["fips"], "name": s["name"], "chambers": chambers}
        if year == 2027 and s["abbr"] in ELECTIONS_2027:
            state["general_date"] = ELECTIONS_2027[s["abbr"]][0]
        states.append(state)
    return {"year": year, "general_date": "2027-11-02" if year == 2027 else GENERAL_2028,
            "source": "https://en.wikipedia.org/wiki/" + f"{year}_United_States_state_legislative_elections".replace(" ", "_") if year == 2027
            else "https://en.wikipedia.org/wiki/" + SUMMARY_PAGE.replace(" ", "_"),
            "source_updated": date.today().isoformat(), "boundary_version": base["boundary_version"],
            "note": "Regularly scheduled elections only. Boundaries are the 2026 districts.", "states": states}


# ---- who held the seats going in -----------------------------------------------------------------------------------------------------------------------------

def holdings(db, base: dict) -> dict[str, dict]:
    """Each chamber's seats by party once 2026's winners are seated: seats that were not up plus the 2026 calls. Chambers with a 2026 seat still uncalled are left out."""
    from app.api import routes_state_legislative as sleg

    control = json.loads((STATIC / "state_legislature_control.json").read_text(encoding="utf-8"))
    balance = json.loads((STATIC / "state_legislature_balance.json").read_text(encoding="utf-8"))
    out = {}
    for s in base["states"]:
        for c in s["chambers"]:
            key = f"{s['fips']}_{c['key']}"
            if key not in control or control[key].get("nonpartisan"):
                continue
            now = control[key]
            bal = balance.get(key)
            if not c["seats_up"]:
                out[key] = {"totalSeats": now["totalSeats"], "majoritySeats": now["majoritySeats"], "democratic": now["democratic"], "republican": now["republican"],
                            "other": now["other"], "elected2026": {"DEM": 0, "REP": 0, "OTHER": 0}}
                continue
            if not bal or not bal.get("seatsUp"):
                continue
            called, _total, _keys = sleg._called_seats(db, s["fips"], c)
            if sum(called.values()) != bal["seatsUp"]:
                continue
            dem = bal["democratic"]["notUp"] + called.get("DEM", 0)
            rep = bal["republican"]["notUp"] + called.get("REP", 0)
            if dem + rep > now["totalSeats"]:
                continue
            out[key] = {"totalSeats": now["totalSeats"], "majoritySeats": now["majoritySeats"], "democratic": dem, "republican": rep,
                        "other": now["totalSeats"] - dem - rep, "elected2026": {k: called.get(k, 0) for k in ("DEM", "REP", "OTHER")}}
    return out


def control_and_balance(year: int, manifest: dict, db, base: dict) -> tuple[dict, dict]:
    current = json.loads((STATIC / "state_legislature_control.json").read_text(encoding="utf-8"))
    held = holdings(db, base) if year == 2028 else {}
    control, balance = {}, {}
    for s in manifest["states"]:
        for c in s["chambers"]:
            key = f"{s['fips']}_{c['key']}"
            if key not in current:
                continue
            if current[key].get("nonpartisan"):
                control[key] = current[key]
                continue
            source = current[key] if year == 2027 else held.get(key)
            if source is None:
                continue
            control[key] = {k: source[k] for k in ("totalSeats", "majoritySeats", "democratic", "republican", "other")}
            if c.get("unsourced"):
                continue
            up = c["seats_up"]
            total = source["totalSeats"]
            sides = {}
            if up == total:
                for name in ("democratic", "republican", "other"):
                    sides[name] = {"before": source[name], "up": source[name], "notUp": 0}
            elif up:
                kept = source["elected2026"]                   # a staggered chamber: the seats filled in 2026 are the ones not on this ballot
                if sum(kept.values()) != total - up:
                    continue
                for name, short in (("democratic", "DEM"), ("republican", "REP"), ("other", "OTHER")):
                    if source[name] - kept[short] < 0:
                        break
                    sides[name] = {"before": source[name], "up": source[name] - kept[short], "notUp": kept[short]}
                if len(sides) != 3:
                    continue
            else:
                continue
            vacant = max(0, total - sum(sides[n]["before"] for n in sides))
            balance[key] = {"totalSeats": total, "seatsUp": up, "majoritySeats": source["majoritySeats"], **sides, "vacantSeats": vacant}
    return control, balance


# ---- who has declared (2027) ----------------------------------------------------------------------------------------------------------------------------------

def parse_declared(text: str) -> list[dict]:
    """[{district, party, name, incumbent}] for every bullet under a "Declared" heading inside "District N" -> "<Party> primary". Special elections are skipped."""
    out, district, party, declared = [], None, None, False
    district_level = party_level = declared_level = 99
    for line in text.splitlines():
        heading = re.match(r"^(=+)\s*(.+?)\s*\1\s*$", line)
        if heading:
            level, title = len(heading.group(1)), heading.group(2).strip()
            if level <= district_level:
                district, district_level = None, 99
            if level <= party_level:
                party, party_level = None, 99
            if level <= declared_level:
                declared, declared_level = False, 99
            number = re.fullmatch(r"District (\d+)", title)
            if number and level == 2:                           # the regular list of districts; special elections sit at level 3
                district, district_level = number.group(1), level
            elif district and (found := re.fullmatch(r"(\w+) (?:primary|convention)", title, flags=re.I)) and found.group(1).lower() in PARTY:
                party, party_level = PARTY[found.group(1).lower()], level
            elif district and party and title.lower() in ("declared", "nominee", "announced"):
                declared, declared_level = True, level
            continue
        if not (declared and line.startswith("*") and not line.startswith("**")):
            continue
        body = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>|<ref.*$|<!--.*?-->|\{\{[^{}]*\}\}|'{2,}", "", line.lstrip("* ")).strip()
        link = re.match(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", body)
        name = (link.group(1) if link else re.split(r"[,(]", body)[0]).strip()
        if name and 3 <= len(name) <= 60 and "[" not in name:
            out.append({"district": district, "party": party, "name": name, "incumbent": bool(re.search(r"\bincumbent\b", body, flags=re.I))})
    return out


def declared_2027(cache: Path | None) -> list[dict]:
    rows = []
    for (abbr, chamber), title in DECLARED_PAGES.items():
        found = parse_declared(fetch(title, cache))
        print(f"  {title}: {len(found)} declared")
        rows += [{"state": abbr, "chamber": chamber, **r} for r in found]
    return rows


# ---- loading ---------------------------------------------------------------------------------------------------------------------------------------------------

def _race(db, office: Office, kind: ElectionType, day: date, party: str | None, made: dict) -> Race:
    race = (db.query(Race).filter(Race.office_id == office.id, Race.election_type == kind, Race.election_date == day,
                                  Race.party == party, Race.is_runoff.is_(False)).first())
    if race is None:
        race = Race(office_id=office.id, election_type=kind, party=party, election_date=day, is_runoff=False, is_special=False, status=RaceStatus.UPCOMING)
        db.add(race)
        db.flush()
        made["races"] += 1
    return race


def load_year(db, manifest: dict, declared: list[dict]) -> dict:
    year = manifest["year"]
    db.info["election_year"] = year
    made = {"offices": 0, "races": 0, "candidates": 0}
    systems = primaries_2028() if year == 2028 else {}
    by_seat: dict[tuple, list[dict]] = {}
    for row in declared:
        by_seat.setdefault((row["state"], row["chamber"], norm_district_id(row["district"])), []).append(row)
    for s in manifest["states"]:
        for c in s["chambers"]:
            if not c.get("districts"):
                continue
            kind = office_type(s["fips"], c["key"])
            existing: dict[str, list[Office]] = {}
            for o in db.query(Office).filter(Office.state_fips == s["fips"], Office.type == kind).order_by(Office.id).all():
                if o.district:
                    existing.setdefault(norm_district_id(o.district), []).append(o)
            wanted = list(c["districts"])
            if s["abbr"] == "NH" and c["key"] == "lower":      # New Hampshire's overlapping floterial districts vote with the rest of the House
                wanted += district_ids(s["fips"], "lower_floterial")
            per_district = c["seats_total"] // len(c["districts"]) if s["abbr"] == "NJ" and c["key"] == "lower" else None
            general = date.fromisoformat(s.get("general_date") or manifest["general_date"])
            if year == 2027:
                primary_day = ELECTIONS_2027[s["abbr"]][1]
                parties = ["DEM", "REP"]
            else:
                row = systems.get(s["abbr"])
                primary_day = row["election_date"] if row else None
                one_ballot = (row and row["system"] != "PARTISAN") or s["abbr"] == "NE"
                parties = [None] if one_ballot else ["DEM", "REP"]
            for district in wanted:
                offices = existing.get(norm_district_id(district))
                if not offices:
                    office = Office(state_fips=s["fips"], type=kind, district=district, seats=per_district)
                    db.add(office)
                    db.flush()
                    made["offices"] += 1
                    offices = existing[norm_district_id(district)] = [office]
                for office in offices:
                    races = {None: _race(db, office, ElectionType.GENERAL, general, None, made)}
                    contests = {}
                    if primary_day:
                        for party in parties:
                            contests[party] = _race(db, office, ElectionType.PRIMARY, date.fromisoformat(primary_day), party, made)
                    for person in by_seat.get((s["abbr"], c["key"], norm_district_id(district)), []):
                        targets = [races[None]] + ([contests[person["party"]]] if person["party"] in contests else [])
                        for race in targets:
                            if not db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.name == person["name"]).first():
                                db.add(Candidate(race_id=race.id, name=person["name"], party=person["party"], incumbent=person["incumbent"], withdrawn=False))
                                made["candidates"] += 1
        db.flush()
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=["build", "load"])
    parser.add_argument("--cache", help="folder for the Wikipedia pages (build)")
    parser.add_argument("--dry-run", action="store_true", help="load: count what would be added, write nothing")
    args = parser.parse_args()
    init_db()
    base = json.loads((LEG / "manifest.json").read_text(encoding="utf-8"))
    db = SessionLocal()
    try:
        if args.step == "build":
            cache = Path(args.cache) if args.cache else None
            summary = parse_summary(fetch(SUMMARY_PAGE, cache))
            for year in (2027, 2028):
                manifest = manifest_for(year, base, summary, db)
                control, balance = control_and_balance(year, manifest, db, base)
                atomic_write_json(LEG / f"manifest_{year}.json", manifest)
                atomic_write_json(STATIC / f"state_legislature_control_{year}.json", control)
                atomic_write_json(STATIC / f"state_legislature_balance_{year}.json", balance)
                up = [(s["abbr"], c["key"]) for s in manifest["states"] for c in s["chambers"] if c.get("districts")]
                blank = [(s["abbr"], c["key"]) for s in manifest["states"] for c in s["chambers"] if c.get("unsourced")]
                print(f"{year}: {len(up)} chambers with their districts, {len(blank)} not sourced {blank}, {len(balance)} seat bars")
            atomic_write_json(DECLARED, declared_2027(cache))
        else:
            declared = json.loads(DECLARED.read_text(encoding="utf-8"))
            for year in (2027, 2028):
                manifest = json.loads((LEG / f"manifest_{year}.json").read_text(encoding="utf-8"))
                made = load_year(db, manifest, declared if year == 2027 else [])
                print(year, "would add" if args.dry_run else "added", made)
                if args.dry_run:
                    db.rollback()
                else:
                    db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    main()
