"""Loads 2026 state legislative primaries and general-election contests into the database.

Source: English Wikipedia's per-chamber articles ("2026 Maryland Senate election", ...). Each carries,
per district, the candidates and -- once an election has been held -- the vote totals of every party
primary / runoff / the general election as MediaWiki "Election box" templates (parsed by
app/services/wikipedia_legislative.py; Wikipedia cites each state's own election authority). That is
the one source that covers every chamber in a single format, but it is volunteer-maintained: coverage
differs by chamber and some articles do not carry district-level boxes at all. Those chambers load
nothing (their districts show "not sourced yet" in the app) -- nothing is estimated or invented. The
run prints a per-chamber coverage table.

What is written, per chamber district that a page covers:
  - Office (STATE_LEG_UPPER / STATE_LEG_LOWER; Office.district = the Census district id)
  - Race per contest: PRIMARY (Race.party = the party for a party primary, None for top-two /
    nonpartisan), PRIMARY with is_runoff, GENERAL
  - Candidates, and statewide-style (county_fips NULL) ResultSnapshot rows ONLY for a contest whose
    election date has passed and whose box actually lists vote counts; a race is CALLED only when the
    box marks a winner.
Alaska's State House is loaded from the state's own election feed (ingestion/load_ak_state_house_races.py)
and is skipped here. Special elections are skipped (different contests). Contests on numbered
"Position"/seat sub-sections (e.g. Washington) are not modeled yet and are skipped.

Usage: python -m ingestion.load_state_legislative_races [--chambers 24_upper,26_lower] [--dry-run]
"""
from __future__ import annotations

import argparse
import collections
import json
import time
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import requests

from app.db import SessionLocal, init_db
from app.models.election import (
    STATE_LEGISLATIVE_OFFICE_TYPES, CallBasis, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot,
)
from app.services.wikipedia_legislative import Contest, norm_district_id, parse_chamber

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data" / "legislative"
GENERAL_DATE = date(2026, 11, 3)
HEADERS = {"User-Agent": "election-map-builder/1.0"}                      # a generic client name: no personal contact detail goes to Wikipedia
LOWER_NAMES = {
    "CA": ["State Assembly", "Assembly"], "NV": ["Assembly"], "NY": ["State Assembly", "Assembly"],
    "WI": ["State Assembly", "Assembly"], "MD": ["House of Delegates"], "WV": ["House of Delegates"],
}
REPORTING_BASIS = "wikipedia_election_box"


def page_titles(state_name: str, abbr: str, chamber_key: str) -> list[str]:
    if chamber_key == "legislature":
        return [f"2026 {state_name} Legislature election"]
    if chamber_key == "upper":
        return [f"2026 {state_name} Senate election", f"2026 {state_name} State Senate election"]
    return [f"2026 {state_name} {n} election" for n in LOWER_NAMES.get(abbr, ["House of Representatives"])]


def fetch_wikitext(titles: list[str], cache: Path | None, key: str) -> tuple[str, str] | None:
    if cache is not None and (cache / f"{key}.txt").exists():
        text = (cache / f"{key}.txt").read_text(encoding="utf-8")
        return text.split("\n", 1)[0].removeprefix("<!-- title: ").removesuffix(" -->"), text
    for title in titles:
        r = requests.get("https://en.wikipedia.org/w/index.php", params={"title": title, "action": "raw"}, headers=HEADERS, timeout=60)
        if r.status_code == 200 and len(r.text) > 3000 and not r.text.lstrip().upper().startswith("#REDIRECT"):
            if cache is not None:
                cache.mkdir(parents=True, exist_ok=True)
                (cache / f"{key}.txt").write_text(f"<!-- title: {title} -->\n" + r.text, encoding="utf-8")
            time.sleep(0.3)
            return title, r.text
    return None


def state_primary_dates(db, fips: str) -> tuple[date | None, date | None]:
    """(primary date, runoff date) of the state's 2026 regular primaries, from the congressional/
    gubernatorial primary races already in the database."""
    rows = (
        db.query(Race.election_date, Race.is_runoff)
        .join(Office)
        .filter(Office.state_fips == fips, Race.election_type == ElectionType.PRIMARY,
                Office.type.in_([OfficeType.HOUSE, OfficeType.SENATE, OfficeType.GOVERNOR]), Race.is_special.is_(False))
        .all()
    )
    dates = [d for d, runoff in rows if not runoff and d.year == 2026]
    runoffs = [d for d, runoff in rows if runoff and d.year == 2026]
    primary = Counter(dates).most_common(1)[0][0] if dates else None
    return primary, (min(runoffs) if runoffs else None)


def _get_office(db, fips: str, office_type: OfficeType, district: str) -> Office:
    office = db.query(Office).filter(Office.state_fips == fips, Office.type == office_type, Office.district == district).first()
    if office is None:
        office = Office(state_fips=fips, type=office_type, district=district)
        db.add(office)
        db.flush()
    return office


def _get_race(db, office: Office, election_type: ElectionType, when: date, party: str | None, runoff: bool) -> Race:
    race = (
        db.query(Race)
        .filter(Race.office_id == office.id, Race.election_type == election_type, Race.election_date == when,
                Race.party == party, Race.is_runoff == runoff)
        .first()
    )
    if race is None:
        race = Race(office_id=office.id, election_type=election_type, party=party, election_date=when,
                    is_runoff=runoff, is_special=False, status=RaceStatus.UPCOMING)
        db.add(race)
        db.flush()
    return race


def _best(contests: list[Contest]) -> Contest:
    """Pages can repeat a contest (summary + detail): keep the one with the most real vote counts."""
    return max(contests, key=lambda c: (sum(1 for x in c.candidates if x.votes), len(c.candidates)))


def load_contest(db, office: Office, contest: Contest, when: date, nonpartisan: bool, today: date, seats: int = 1, open_only: bool = False) -> tuple[bool, bool]:
    """Write one contest. Returns (has_results, called). `open_only`: a race the database already holds as CALLED is left exactly as it is."""
    kind = ElectionType.GENERAL if contest.kind == "GENERAL" else ElectionType.PRIMARY
    race = _get_race(db, office, kind, when, contest.party if kind == ElectionType.PRIMARY else None, contest.kind == "RUNOFF")
    if open_only and race.status == RaceStatus.CALLED:
        return False, False
    by_name = {c.name: c for c in db.query(Candidate).filter(Candidate.race_id == race.id).all()}
    rows = []
    for c in contest.candidates:
        cand = by_name.get(c.name)
        party = c.party or contest.party or ("NP" if nonpartisan else "OTHER")
        if cand is None:
            cand = Candidate(race_id=race.id, name=c.name, party=party, incumbent=c.incumbent, withdrawn=False)
            db.add(cand)
            db.flush()
        else:
            cand.party, cand.incumbent = party, c.incumbent
        rows.append((cand, c))

    blanket = kind == ElectionType.PRIMARY and contest.party is None and contest.kind == "PRIMARY" and (contest.open_primary or nonpartisan)
    # A combined all-party primary box (Arizona's): each party's finishers advance, so "advanced" there too.
    combined = kind == ElectionType.PRIMARY and contest.party is None and contest.kind == "PRIMARY" and not blanket
    # A multi-member district (several seats): a party primary's top finishers ADVANCE to the general (not
    # "win"), and in the general the top finishers -- one per seat -- ALL win.
    multi = seats > 1
    advancing = blanket or combined or (multi and kind == ElectionType.PRIMARY)
    has_results = when <= today and any(c.votes is not None for _, c in rows)
    if has_results and multi and kind == ElectionType.GENERAL and not any(c.winner for _, c in rows):
        for _, c in sorted(rows, key=lambda rc: -(rc[1].votes or 0))[:seats]:
            c.winner = True
    called = False
    if has_results:
        total = sum(c.votes or 0 for _, c in rows)
        db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None)).delete(synchronize_session=False)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        counted = total and all(c.votes is not None for _, c in rows)
        for cand, c in rows:
            # The share comes from the votes, never copied from the page (its own percentages are sometimes mistyped); a page that disagrees is reported, since
            # the vote figure may be the mistyped one (400,388 for 40,088).
            if counted and c.pct is not None and abs(c.votes / total - c.pct) > 0.02:
                print(f"  CHECK {office.state_fips} {office.district} {cand.name}: {c.votes:,} votes is {c.votes / total:.1%} of this box, which says {c.pct:.1%}")
            pct = c.votes / total if counted else c.pct
            db.add(ResultSnapshot(
                race_id=race.id, county_fips=None, candidate_id=cand.id, votes=c.votes, vote_pct=pct, pct_reporting=1.0,
                timestamp=now, is_final=True, winner=(True if c.winner else None) if not advancing else None,
                advanced=(bool(c.winner) if advancing else None), reporting_basis=REPORTING_BASIS,
            ))
        called = any(c.winner for _, c in rows)
        # Arithmetic certainties the page does not flag itself: an unopposed candidate wins, and a top-two
        # primary with at most two candidates sends all of them on.
        if not called and all(c.votes is not None for _, c in rows):
            if multi and len(rows) <= seats:
                # fewer candidates than seats: every one of them is certain to go on / win
                for _, c in rows:
                    c.winner = True
                called = True
                db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).update(
                    {"advanced": True} if advancing else {"winner": True})
            elif not blanket and len(rows) == 1:
                rows[0][1].winner = called = True
                db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).update({"winner": True})
            elif blanket and 1 <= len(rows) <= 2:
                for _, c in rows:
                    c.winner = True
                called = True
                db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).update({"advanced": True})
        if blanket and called:
            # Top-two / nonpartisan primary: whoever the page marks as advancing is the real general-election
            # field (California, Washington, Nebraska). Put them on the GENERAL race.
            general = _get_race(db, office, ElectionType.GENERAL, GENERAL_DATE, None, False)
            have = {c.name for c in db.query(Candidate).filter(Candidate.race_id == general.id).all()}
            for cand, c in rows:
                if c.winner and cand.name not in have:
                    db.add(Candidate(race_id=general.id, name=cand.name, party=cand.party, incumbent=cand.incumbent, withdrawn=False))
        if called:
            race.status, race.call_basis = RaceStatus.CALLED, CallBasis.PROVIDER_FINAL
            race.called_at = race.called_at or now
    return has_results, called


def propagate_incumbency(db, state_fips: str, office_type: OfficeType) -> int:
    """A page marks "(incumbent)" in some of a person's contests but not others (often only the primary box).
    Someone flagged incumbent in any contest of a district is the incumbent in all of that district's contests."""
    changed = 0
    offices = db.query(Office).filter(Office.state_fips == state_fips, Office.type == office_type).all()
    for office in offices:
        cands = [c for r in db.query(Race).filter(Race.office_id == office.id).all() for c in r.candidates]
        names = {c.name for c in cands if c.incumbent}
        for c in cands:
            if c.name in names and not c.incumbent:
                c.incumbent = True
                changed += 1
    return changed


def reset(db) -> None:
    """Remove every STATE_LEG_* office with its races, candidates and results (Alaska's STATE_HOUSE is never touched)."""
    office_ids = [o for (o,) in db.query(Office.id).filter(Office.type.in_(STATE_LEGISLATIVE_OFFICE_TYPES)).all()]
    for i in range(0, len(office_ids), 500):
        chunk = office_ids[i:i + 500]
        race_ids = [r for (r,) in db.query(Race.id).filter(Race.office_id.in_(chunk)).all()]
        for j in range(0, len(race_ids), 500):
            rc = race_ids[j:j + 500]
            db.query(ResultSnapshot).filter(ResultSnapshot.race_id.in_(rc)).delete(synchronize_session=False)
            db.query(Candidate).filter(Candidate.race_id.in_(rc)).delete(synchronize_session=False)
            db.query(Race).filter(Race.id.in_(rc)).delete(synchronize_session=False)
        db.query(Office).filter(Office.id.in_(chunk)).delete(synchronize_session=False)
    db.commit()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chambers", default="", help="comma list like 24_upper,26_lower (default: all)")
    ap.add_argument("--cache-dir", default=str(ROOT / "ingestion" / "wikipedia_cache"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--open-only", action="store_true", help="leave every race the database already holds as CALLED untouched (a re-run to fill holes, not to rewrite results)")
    ap.add_argument("--reset", action="store_true", help="first delete every previously loaded state legislative office/race/candidate/result")
    args = ap.parse_args()
    wanted = {c for c in args.chambers.split(",") if c}
    cache = Path(args.cache_dir)
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    init_db()
    db = SessionLocal()
    today = date.today()
    if args.reset and not args.dry_run:
        reset(db)
    totals = Counter()
    report = []
    try:
        for s in manifest["states"]:
            primary_date, runoff_date = state_primary_dates(db, s["fips"])
            for ch in s["chambers"]:
                key = f"{s['fips']}_{ch['key']}"
                if ch["seats_up"] == 0 or (wanted and key not in wanted):
                    continue
                if s["fips"] == "02" and ch["key"] == "lower":
                    continue  # loaded from Alaska's own election feed
                office_type = OfficeType.STATE_LEG_LOWER if ch["key"] == "lower" else OfficeType.STATE_LEG_UPPER
                got = fetch_wikitext(page_titles(s["name"], s["abbr"], ch["key"]), cache, key)
                if got is None:
                    report.append((s["abbr"], ch["key"], "no article", 0, 0, 0, 0))
                    continue
                _title, text = got
                ids = {norm_district_id(f["id"]): f["id"] for f in json.loads((DATA / f"{key}.geojson").read_text(encoding="utf-8"))["features"]}
                grouped: dict[tuple, list[Contest]] = {}
                unmapped = set()
                for c in parse_chamber(text):
                    did = ids.get(norm_district_id(c.district))
                    if did is None:
                        unmapped.add(c.district)
                        continue
                    grouped.setdefault((did, c.kind, c.party), []).append(c)
                n_contests = n_results = n_called = 0
                districts = set()
                seats_by_district: dict[str, int] = {}
                # Only a chamber with fewer districts than seats has multi-member districts: elsewhere a
                # primary that flags two people (the two who go to a runoff) is not a two-seat district.
                chamber_multi = len(ids) < ch["seats_total"]
                for (did, _kind, _party), group in grouped.items():
                    if not chamber_multi:
                        break
                    if _kind == "RUNOFF" or (_kind == "PRIMARY" and _party is None and any(c.open_primary for c in group)):
                        continue  # a runoff, or a top-two/nonpartisan primary, flags the advancers, not the seat count
                    # seats = the most winners any one party has in a contest (a combined box mixes parties)
                    flagged = max(
                        (max(collections.Counter(x.party for x in c.candidates if x.winner).values(), default=0) for c in group),
                        default=0,
                    )
                    seats_by_district[did] = max(seats_by_district.get(did, 1), flagged)
                for (did, kind, party), group in sorted(grouped.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2] or "")):
                    contest = _best(group)
                    when = GENERAL_DATE if kind == "GENERAL" else (runoff_date if kind == "RUNOFF" else primary_date)
                    if when is None:
                        continue
                    if args.dry_run:
                        n_contests += 1
                        districts.add(did)
                        continue
                    office = _get_office(db, s["fips"], office_type, did)
                    seats = seats_by_district.get(did, 1)
                    office.seats = seats if seats > 1 else None
                    has_results, called = load_contest(db, office, contest, when, ch["key"] == "legislature", today, seats, args.open_only)
                    n_contests += 1
                    n_results += has_results
                    n_called += called
                    districts.add(did)
                if not args.dry_run:
                    propagate_incumbency(db, s["fips"], office_type)
                    db.commit()
                report.append((s["abbr"], ch["key"], "ok", len(districts), n_contests, n_results, len(unmapped)))
                totals["contests"] += n_contests
                totals["with_results"] += n_results
        print(f"{'state':5} {'chamber':11} {'status':10} {'districts':>9} {'contests':>8} {'w/results':>9} {'unmapped':>8}")
        for r in report:
            print(f"{r[0]:5} {r[1]:11} {r[2]:10} {r[3]:>9} {r[4]:>8} {r[5]:>9} {r[6]:>8}")
        print(dict(totals))
    finally:
        db.close()


if __name__ == "__main__":
    main()
