"""State legislative elections: coverage manifest, chambers and district geography.

Data (see ingestion/build_state_legislative.py):
  - app/static/data/legislative/manifest.json -- NCSL's 2026 regular-election coverage (which
    states/chambers have contests, seats up vs. total). A reference check, not a results feed.
    manifest_2027.json / manifest_2028.json are the later cycles' (ingestion/build_state_legislative_cycles.py);
    they also list which districts are up. The year is the request's X-Election-Year (app/db.py).
  - app/static/data/legislative/<state fips>_<upper|lower|legislature>.geojson -- Census TIGERweb
    2026 State Legislative District boundaries, keyed by the official district code.

Races, candidates and results come only from the database (Office/Race/Candidate/ResultSnapshot).
Today only Alaska's State House has such rows (OfficeType.STATE_HOUSE); every other chamber's
districts are real geography whose contests are reported as "results unavailable", never invented.
Upper and lower chambers are always addressed by (state, chamber key) so same-numbered districts
never collide.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from app.geo.display_geometry import GeometryJSONResponse as JSONResponse
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api import routes_map
from app.db import get_db
from app.models.election import ElectionType, Office, OfficeType, PollClose, Race, RaceStatus, ResultSnapshot
from app.services import georgia_results
from app.services import election_night_summary
from app.services.polling_service import party_family
from app.services.wikipedia_legislative import norm_district_id

router = APIRouter()

DATA_DIR = Path(__file__).resolve().parent.parent / "static" / "data" / "legislative"
GENERAL_2026 = "2026-11-03"
SUPPORTED_YEAR = 2026
LATER_YEARS = (2027, 2028)


@lru_cache(maxsize=4)
def _manifest(year: int = SUPPORTED_YEAR) -> dict:
    name = f"manifest_{year}.json" if year in LATER_YEARS else "manifest.json"
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def _year_of(db) -> int:
    """The election cycle this request is about."""
    year = db.info.get("election_year", SUPPORTED_YEAR)
    return year if year in LATER_YEARS else SUPPORTED_YEAR


def _general_date(state: dict, year: int) -> str:
    if year == SUPPORTED_YEAR:
        return GENERAL_2026
    return state.get("general_date") or _manifest(year)["general_date"]


@lru_cache(maxsize=128)
def _geojson(fips: str, chamber_key: str) -> dict | None:
    path = DATA_DIR / f"{fips}_{chamber_key}.geojson"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _state_entry(fips: str, year: int = SUPPORTED_YEAR) -> dict:
    for s in _manifest(year)["states"]:
        if s["fips"] == fips:
            return s
    raise HTTPException(status_code=404, detail="Unknown state FIPS code")


def _chamber_entry(state: dict, chamber: str) -> dict:
    if state['fips']=='33' and chamber=='lower_floterial':
        counts=json.loads((DATA_DIR/'33_lower_seats.json').read_text())
        return dict(key='lower_floterial',layer='lower_floterial',name='House — Floterial Districts',
                    descriptor='overlapping House districts',seats_up=counts['floterial_seats'],seats_total=counts['floterial_seats'],is_layer=True)
    for c in state["chambers"]:
        if c["key"] == chamber:
            return c
    raise HTTPException(status_code=404, detail=f"{state['name']} has no '{chamber}' chamber")


def _special_rows(db: Session, state_fips: list[str]) -> dict[str, list]:
    """{state fips: [(office type, district, election day)]} of this year's special general elections for state legislative seats."""
    rows = (db.query(Office.state_fips, Office.type, Office.district, Race.election_date).join(Race, Race.office_id == Office.id)
            .filter(Office.state_fips.in_(state_fips), Office.type.in_([OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER]), Race.is_special.is_(True),
                    Race.election_type == ElectionType.GENERAL, Race.election_date.between(date(SUPPORTED_YEAR, 1, 1), date(SUPPORTED_YEAR, 12, 31))).all())
    out: dict[str, list] = {}
    for fips, office_type, district, day in rows:
        out.setdefault(fips, []).append((office_type, district, day))
    return out


def _with_special_elections(db: Session, state: dict, special_rows: dict[str, list] | None = None) -> dict:
    """A 2026 state entry with its special elections added: a chamber with no regular election still goes on the map for the districts holding a special
    general election this year (Louisiana's Senate District 14, 12 December 2026). Read from the races in the database; the manifest file keeps NCSL's
    regular-election counts, so control of the legislature is unaffected."""
    types = {"upper": OfficeType.STATE_LEG_UPPER, "lower": OfficeType.STATE_LEG_LOWER}
    idle = {types[c["key"]]: c["key"] for c in state["chambers"] if c["seats_up"] == 0 and c["key"] in types}
    if not idle:
        return state
    if special_rows is None:
        special_rows = _special_rows(db, [state["fips"]])
    rows = [r for r in special_rows.get(state["fips"], []) if r[0] in idle]
    if not rows:
        return state
    chambers = []
    for c in state["chambers"]:
        held = [(district, day) for office_type, district, day in rows if idle.get(office_type) == c["key"]]
        if held:
            districts = sorted({district for district, _ in held})
            c = {**c, "seats_up": len(districts), "districts": districts, "special_dates": sorted({day.isoformat() for _, day in held})}
        chambers.append(c)
    return {**state, "chambers": chambers}


def _norm(code: str) -> str:
    """Join key between a Census district code and a database Office.district value."""
    return norm_district_id(code)


def _office_type(fips: str, chamber: str) -> OfficeType:
    """Alaska's lower chamber predates the generic types and stays STATE_HOUSE."""
    if chamber.startswith("lower"):
        return OfficeType.STATE_HOUSE if fips == "02" else OfficeType.STATE_LEG_LOWER
    return OfficeType.STATE_LEG_UPPER  # upper chamber, or Nebraska's unicameral Legislature


def _db_offices(db: Session, fips: str, chamber: str) -> dict[str, Office]:
    offices = _all_offices(db, fips, chamber)
    return {_norm(o.district): o for o in offices if o.district}


def _all_offices(db, fips, chamber):
    offices=db.query(Office).filter(Office.state_fips == fips, Office.type == _office_type(fips, chamber)).order_by(Office.id).all()
    return _chamber_offices(offices, fips, chamber)


def _chamber_offices(offices: list[Office], fips: str, chamber: str) -> list[Office]:
    """The offices of one chamber out of a state's offices of that type (New Hampshire files its floterial districts beside the ordinary ones)."""
    if fips=='33' and chamber.startswith('lower'):
        import re
        want=chamber=='lower_floterial'
        offices=[o for o in offices if bool(re.fullmatch(r'[A-Z]{2}\d+',o.district or ''))==want]
    return offices


def _primary_dates(db: Session, year: int = SUPPORTED_YEAR) -> dict[str, list[str]]:
    """{state fips: its legislative primary days of the year}, for every state at once."""
    if year != SUPPORTED_YEAR:                       # a later cycle: the days its legislative primaries are actually set for
        legs = (OfficeType.STATE_HOUSE, OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER)
        rows = (db.query(Office.state_fips, Race.election_date).join(Race, Race.office_id == Office.id)
                .filter(Office.type.in_(legs), Race.election_type == ElectionType.PRIMARY).distinct().all())
    else:
        rows = [(fips, day) for fips, day in db.query(PollClose.state_fips, PollClose.election_date).distinct().all()
                if day.isoformat() < GENERAL_2026 and day.year == SUPPORTED_YEAR]
    out: dict[str, set] = {}
    for fips, day in rows:
        out.setdefault(fips, set()).add(day.isoformat())
    return {fips: sorted(days) for fips, days in out.items()}


def _districts_up(chamber: dict) -> str:
    """'all' when the whole chamber is on the ballot, 'none' when no regular seats are, else 'unknown'
    (a staggered chamber: which districts are up needs the state's own certified roster)."""
    if chamber.get("unsourced"):
        return "unknown"
    if chamber["seats_up"] == 0:
        return "none"
    if chamber["seats_up"] == chamber["seats_total"]:
        return "all"
    return "unknown"


@router.get("/api/state-legislative/states")
def state_legislative_states(
    year: int = Query(default=SUPPORTED_YEAR),
    election_type: str = Query(default="GENERAL"),
    db: Session = Depends(get_db),
):
    election_type = election_type.upper()
    if election_type not in ("GENERAL", "PRIMARY"):
        raise HTTPException(status_code=400, detail="election_type must be GENERAL or PRIMARY")
    if year in LATER_YEARS:
        db.info["election_year"] = year
    m = _manifest(year if year in LATER_YEARS else SUPPORTED_YEAR)
    supported = year == m["year"]
    legs = (OfficeType.STATE_HOUSE, OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER)
    with_races = {fp for (fp,) in db.query(Office.state_fips).filter(Office.type.in_(legs)).distinct().all()}
    out = []
    specials = _special_rows(db, [s["fips"] for s in m["states"]]) if supported and m["year"] == SUPPORTED_YEAR and election_type == "GENERAL" else None
    primaries = _primary_dates(db, m["year"]) if supported else {}
    for s in m["states"]:
        if specials is not None:
            s = _with_special_elections(db, s, specials)
        chambers = [c for c in s["chambers"] if c["seats_up"] > 0] if supported else []
        primary_dates = primaries.get(s["fips"], [])
        active = bool(chambers) and (election_type == "GENERAL" or bool(primary_dates))
        special_dates = sorted({d for c in chambers for d in c.get("special_dates", [])})
        general_dates = special_dates if chambers and all("special_dates" in c for c in chambers) else [_general_date(s, m["year"])]
        out.append({
            "fips": s["fips"], "abbr": s["abbr"], "name": s["name"],
            "status": "ACTIVE" if active else "NONE",
            "election_dates": (general_dates if election_type == "GENERAL" else primary_dates) if active else [],
            "chambers": [{"key": c["key"], "name": c["name"], "seats_up": c["seats_up"], "seats_total": c["seats_total"]}
                         for c in chambers],
            "has_results": active and s["fips"] in with_races,
            "reason": None if active else (
                f"No legislative elections in {s['name']} in {year}" if election_type == "GENERAL" or not chambers
                else f"No {year} legislative primary date on file for {s['name']}"),
        })
    return {"year": year, "election_type": election_type, "supported": supported, "source": m["source"],
            "source_updated": m["source_updated"], "states": out}


@router.get("/api/state/{fips}/legislature/chambers")
def legislature_chambers(fips: str, year: int = Query(default=SUPPORTED_YEAR), db: Session = Depends(get_db)):
    cycle = year if year in LATER_YEARS else SUPPORTED_YEAR
    s = _state_entry(fips, cycle)
    if year == SUPPORTED_YEAR and isinstance(db, Session):      # ingestion/prepare_navigation_geometry calls this without a database
        s = _with_special_elections(db, s)
    chambers = []
    entries=list(s['chambers'])
    if fips=='33' and (DATA_DIR/'33_lower_floterial.geojson').exists() and any(c['key']=='lower' and c['seats_up'] for c in s['chambers']):
        entries.append(_chamber_entry(s,'lower_floterial'))
    for c in entries:
        fc = _geojson(fips, c["key"])
        n = len(fc["features"]) if fc else None
        known = year == _manifest(cycle)["year"]
        chambers.append({
            **{k: v for k, v in c.items() if k != "districts"},
            "up_this_cycle": known and c["seats_up"] > 0,
            "districts": n,
            "districts_up": _districts_up(c) if known else "none",
            # Fewer geographic districts than seats means multi-member districts (or, for a few
            # states, a different district numbering); the per-district seat count is not audited yet.
            "multi_member": bool(n and c["seats_total"] and n < c["seats_total"]),
            "boundary_available": fc is not None,
        })
    return {"fips": fips, "name": s["name"], "abbr": s["abbr"], "year": year, "chambers": chambers,
            "boundary_version": _manifest()["boundary_version"]}


def _race_dict(r: Race, poll_closes, now) -> dict:
    from app.services import calendar_service

    next_close = calendar_service.effective_poll_close_et(r.election_date, poll_closes)
    return {
        "id": r.id, "office_type": r.office.type.value, "district": r.office.district, "title": r.office.title,
        "seat_position": r.office.seat_position, "term_label": r.office.term_label,
        "is_floterial": r.office.state_fips=='33' and (r.office.district or '')[:2] in {'BE','CA','CH','CO','GR','HI','ME','RO','ST','SU'},
        "election_type": r.election_type.value, "party": r.party, "is_runoff": r.is_runoff, "is_special": r.is_special,
        "is_key_race": r.office.is_key_race, "election_date": r.election_date.isoformat(),
        "status": calendar_service.effective_status(r, poll_closes, now).value,
        "next_poll_close_et": next_close.isoformat() if next_close else None,
        "poll_close_split": calendar_service.split_disclosure(r.election_date, poll_closes),
    }


def _district_statuses(db: Session, fips: str, chamber: str, election: str) -> dict[str, dict]:
    """District -> overall status of that chamber's contests of one election type (GENERAL / PRIMARY),
    from the database's own races and the shared poll-close state machine. One batched query per chamber."""
    from datetime import datetime, timezone

    offices = _db_offices(db, fips, chamber)
    if not offices:
        return {}
    by_office = {o.id: _norm(o.district) for o in _all_offices(db, fips, chamber) if o.district}
    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)
    from app.services import calendar_service

    found: dict[str, list[str]] = {}
    next_close: dict[str, str | None] = {}
    any_race: set[str] = set()
    shade_races: dict[str, list[Race]] = {}
    all_races: dict[str, list[Race]] = {}
    for r in db.query(Race).options(joinedload(Race.candidates)).filter(Race.office_id.in_(list(by_office))).order_by(Race.id).all():
        any_race.add(by_office[r.office_id])
        all_races.setdefault(by_office[r.office_id], []).append(r)
        if r.election_type.value != election:
            continue
        key = by_office[r.office_id]
        shade_races.setdefault(key, []).append(r)
        found.setdefault(key, []).append(calendar_service.effective_status(r, poll_closes, now).value)
        nc = calendar_service.effective_poll_close_et(r.election_date, poll_closes)
        next_close[key] = nc.isoformat() if nc else None
    out = {}
    for key, statuses in found.items():
        status = "LIVE" if "LIVE" in statuses else ("UPCOMING" if "UPCOMING" in statuses else "CALLED")
        out[key] = {"status": status, "next_poll_close_et": next_close.get(key)}
    # A district with a loaded contest of another type (its primary) but no general-election race entered yet
    # is still on the ballot: its general is simply pending.
    for key in any_race - set(out):
        out[key] = {"status": "UPCOMING", "next_poll_close_et": None}
    for key, info in _shading(db, shade_races, all_races, offices).items():
        out.setdefault(key, {}).update(info)
    if election == "GENERAL":
        for key, result in _election_results(db, shade_races, poll_closes, now).items():
            out.setdefault(key, {})["election_result"] = result
    return out


def _election_results(db: Session, races_by_key: dict[str, list[Race]], poll_closes, now) -> dict[str, dict]:
    """District -> the election-night result the U.S. House district map carries (see election_night_summary): called winner or vote leader as a party family, so the chamber map is
    filled by who won or leads. A district whose separate contests disagree, or whose multi-member race went to more than one party, is `mixed` (drawn neutral)."""
    general = {key: election_night_summary.displayed_general(races) for key, races in races_by_key.items()}
    flat = [r for races in general.values() for r in races]
    if not flat:
        return {}
    summaries = election_night_summary.summaries_for(db, flat, lambda r: poll_closes, now)
    split = _split_multi_member_calls(db, flat, summaries)
    for race in flat:                                                  # a called uncontested seat with no vote rows to carry a winner flag: the ballot itself names the winner
        families = _uncontested_families(race, summaries[race.id])
        if families is not None and len(families) == 1:
            summaries[race.id] = replace(summaries[race.id], phase="called", called_party=next(iter(families)))
        elif families is not None:
            split.add(race.id)
    out: dict[str, dict] = {}
    for key, races in general.items():
        if not races:
            continue
        result = election_night_summary.combine([summaries[r.id] for r in races])
        if result is None:
            continue
        if any(r.id in split for r in races):
            result.update(phase="mixed", leading_party=None, called_party=None, called_candidate_id=None, tied=False, flipped=False, previous_party=None)
        result["election_year"] = races[0].election_date.year
        result["election_type"] = "GENERAL"
        out[key] = result
    return out


def _uncontested_families(race: Race, summary) -> set[str] | None:
    """The party families of a CALLED race's candidates when it is uncontested (no more candidates than seats) and no result row names its winner; None when this does not apply."""
    if race.status != RaceStatus.CALLED or summary.called_candidate_id is not None:
        return None
    active = georgia_results.active_candidates(race)
    if not active or len(active) > (race.office.seats or 1):
        return None
    return {party_family(c.party) for c in active}


def _winner_families(snapshots: list[ResultSnapshot], families: dict[int, str], seats: int) -> list[str]:
    """The party family of each seat a race has awarded, from the latest accepted winner flags (at most `seats` of them, the most recently recorded first)."""
    stamped: dict[int, object] = {}
    for sn in snapshots:
        if sn.winner and (sn.candidate_id not in stamped or (sn.timestamp is not None and (stamped[sn.candidate_id] is None or sn.timestamp > stamped[sn.candidate_id]))):
            stamped[sn.candidate_id] = sn.timestamp
    ordered = sorted(stamped, key=lambda cid: (stamped[cid] is not None, stamped[cid] or 0), reverse=True)[:max(1, seats)]
    return [families.get(cid, "OTHER") for cid in ordered]


def _split_multi_member_calls(db: Session, races: list[Race], summaries) -> set[int]:
    """Ids of called multi-member races whose seats went to more than one party family."""
    multi = [r for r in races if (r.office.seats or 1) > 1 and summaries[r.id].phase == "called"]
    if not multi:
        return set()
    snaps = election_night_summary.latest_statewide_by_race(db, [r.id for r in multi])
    families = election_night_summary.party_families(db, [r.id for r in multi])
    return {r.id for r in multi if len(set(_winner_families(snaps.get(r.id, []), families.get(r.id, {}), r.office.seats or 1))) > 1}


def _ballot_order(candidate) -> tuple:
    """The order a district's names are listed in: alphabetical, whatever order the database happens to return them in."""
    return (candidate.name, candidate.party or "")


def _shading(db: Session, races_by_key: dict[str, list[Race]], all_races: dict[str, list[Race]],
             offices: dict[str, Office]) -> dict[str, dict]:
    """What colors a district on the chamber map, from sourced data only: the party of the candidate leading
    the district's contest once it has results (margin-tinted; solid for a multi-member district), or the one
    party on a ballot with no other party in it (uncontested by another party). Failing both, the party of the
    incumbent(s) seeking re-election in that district (any loaded contest of theirs), the pre-election holder.
    Plus the ballot's candidates, incumbents flagged, for the tooltip."""
    from app.services import race_calling_service

    race_ids = [r.id for rs in races_by_key.values() for r in rs]
    rosters = {r.id: georgia_results.roster_ids(r) for rs in races_by_key.values() for r in rs if r.office.state_fips == "13"}
    snaps_by_race: dict[int, list[ResultSnapshot]] = {}
    if race_ids:
        for sn in db.query(ResultSnapshot).options(joinedload(ResultSnapshot.candidate)).filter(
                ResultSnapshot.race_id.in_(race_ids), ResultSnapshot.county_fips.is_(None)).all():
            if rosters.get(sn.race_id) is None or (sn.candidate_id in rosters[sn.race_id] and sn.source_provider=='GeorgiaResultsProvider'):
                snaps_by_race.setdefault(sn.race_id, []).append(sn)
    out: dict[str, dict] = {}
    for key in set(all_races) | set(races_by_key):
        races = races_by_key.get(key, [])
        if races and all(r.election_type == ElectionType.GENERAL for r in races):
            races = election_night_summary.displayed_general(races)
        seats = offices[key].seats or 1
        cands = [c for r in races for c in sorted(georgia_results.active_candidates(r), key=_ballot_order)]
        info: dict = {"candidates": [
            {"name": c.name, "party": c.party, "incumbent": c.incumbent} for c in cands][:8]}
        led = False
        for r in races:
            snaps = snaps_by_race.get(r.id)
            if not snaps:
                continue
            latest = sorted(race_calling_service.best_snapshot_per_candidate(snaps).values(),
                            key=lambda x: x.vote_pct if x.vote_pct is not None else -1.0, reverse=True)
            if not any(x.votes for x in latest):
                continue
            pct = [x.vote_pct for x in latest if x.vote_pct is not None]
            info.update({
                "has_results": True, "leading_party": latest[0].candidate.party,
                "leading_candidate": latest[0].candidate.name,
                "margin": pct[0] - pct[1] if len(pct) >= 2 and seats == 1 else None,
                "is_final": all(x.is_final for x in latest),
            })
            led = True
            break
        if not led and cands:
            parties = {c.party for c in cands}
            if len(parties) == 1:
                info.update({"has_results": False, "uncontested_party": next(iter(parties))})
        if len({r.office_id for r in races})>1 and all(r.election_type.value=='GENERAL' for r in races):
            leaders=[]
            for r in races:
                rows=list(race_calling_service.best_snapshot_per_candidate(snaps_by_race.get(r.id,[])).values())
                counted=[row for row in rows if row.votes is not None]
                if counted and sum(row.votes for row in counted)>0:
                    leaders.append(max(counted,key=lambda row:row.votes).candidate.party)
            if leaders:
                info['leading_party']=leaders[0] if len(set(leaders))==1 else 'MIXED'
                info['margin']=None
                info.pop('leading_candidate',None)  # separate elections never become one combined candidate race
        # incumbents of this district across all its loaded contests (de-duplicated by name)
        incumbents = {c.name: c.party for r in all_races.get(key, []) for c in sorted(r.candidates, key=_ballot_order)
                      if c.incumbent and not c.withdrawn}
        if incumbents:
            counts = {}
            for party in incumbents.values():
                counts[party] = counts.get(party, 0) + 1
            top = max(counts.values())
            leaders = [pt for pt, n in counts.items() if n == top]
            info["incumbent_party"] = leaders[0] if len(leaders) == 1 else "MIXED"
            info["incumbents"] = [{"name": n, "party": pt} for n, pt in incumbents.items()][:6]
        out[key] = info
    return out


def _status_properties(db: Session, fips: str, c: dict, fc: dict, election: str) -> tuple[dict[str, dict], dict]:
    """Everything about a chamber's districts that changes with the election (status, shading inputs,
    candidates), keyed by the official district id -- separate from the (static) geometry."""
    up = _districts_up(c)
    live = _district_statuses(db, fips, c["key"], election)
    # A staggered chamber (some seats up) where every up-seat's district has loaded contests: the districts
    # with none are the ones NOT on the ballot -- read off the data, not guessed.
    inferred_not_up = up == "unknown" and not c.get("unsourced") and len(fc["features"]) == c["seats_total"] and len(live) == c["seats_up"]
    listed = {_norm(d) for d in c.get("districts") or []}      # a later cycle says outright which districts are up
    props: dict[str, dict] = {}
    for f in fc["features"]:
        p = dict(f["properties"])
        live_p = live.get(_norm(f["id"]))
        if live_p is not None:
            status, has_results_source = live_p["status"], True
            p["next_poll_close_et"] = live_p.get("next_poll_close_et")
            for k in ("has_results", "leading_party", "leading_candidate", "margin", "is_final",
                      "uncontested_party", "candidates", "incumbent_party", "incumbents", "election_result"):
                if k in live_p:
                    p[k] = live_p[k]
        elif listed and c["seats_up"] < c["seats_total"]:
            status, has_results_source = ("SCHEDULED" if _norm(f["id"]) in listed else "NOT_UP"), False
        elif up == "none" or inferred_not_up:
            status, has_results_source = "NOT_UP", False
        elif up == "all":
            status, has_results_source = "SCHEDULED", False
        else:
            status, has_results_source = "UNKNOWN", False
        p.update({"district_id": f["id"], "status": status, "has_results_source": has_results_source,
                  "chamber": c["key"], "chamber_name": c["name"]})
        props[f["id"]] = p
    meta = {"fips": fips, "chamber": c["key"], "chamber_name": c["name"], "election": election,
            "seats_up": c["seats_up"], "seats_total": c["seats_total"],
            "districts_up": "inferred" if inferred_not_up or (listed and up == "unknown") else up,
            "boundary_version": _manifest()["boundary_version"]}
    if fips=='33' and c['key']=='lower':
        counts=json.loads((DATA_DIR/'33_lower_seats.json').read_text())
        meta.update(map_seats_total=counts['base_seats'],has_floterials=True)
    return props, meta


@lru_cache(maxsize=128)
def _geometry_etag(fips: str, chamber_key: str) -> str:
    import hashlib
    from app.geo.display_geometry import VERSION

    raw = (DATA_DIR / f"{fips}_{chamber_key}.geojson").read_bytes()
    return f'"{hashlib.sha1(raw).hexdigest()[:16]}-{VERSION}-{_manifest()["boundary_version"][-8:]}"'.replace(" ", "")


@router.get("/api/state/{fips}/legislature/{chamber}/geometry.geojson")
def legislature_geometry(fips: str, chamber: str, request: Request):
    """The chamber's district shapes only (id + name), identical for every election and result: browsers cache
    it (ETag / long max-age) and never re-download it when the status or race selection changes."""
    s = _state_entry(fips)
    c = _chamber_entry(s, chamber)
    fc = _geojson(fips, c["key"])
    if fc is None:
        raise HTTPException(status_code=404, detail="No boundary file for this chamber")
    etag = _geometry_etag(fips, c["key"])
    headers = {"ETag": etag, "Cache-Control": "public, max-age=3600"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    body = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": f["id"], "geometry": f["geometry"],
         "properties": {"district_id": f["id"], "name": f["properties"]["name"]}} for f in fc["features"]]}
    return JSONResponse(body, headers=headers)


@router.get("/api/state/{fips}/legislature/{chamber}/statuses.json")
def legislature_statuses(
    fips: str, chamber: str, election: str = Query(default="GENERAL"), db: Session = Depends(get_db),
):
    """Per-district election properties (no geometry), keyed by district id: status, candidates, incumbents."""
    s = _state_entry(fips, _year_of(db))
    if _year_of(db) == SUPPORTED_YEAR:
        s = _with_special_elections(db, s)
    c = _chamber_entry(s, chamber)
    fc = _geojson(fips, c["key"])
    if fc is None:
        raise HTTPException(status_code=404, detail="No boundary file for this chamber")
    props, meta = _status_properties(db, fips, c, fc, election.upper())
    return JSONResponse({"districts": props, "meta": meta}, headers={"Cache-Control": "no-cache"})


def _general_day(fips: str, year: int) -> date:
    return date.fromisoformat(_general_date(_state_entry(fips, year), year))


def _general_races(db: Session, office_ids: list[int], days: list[date]) -> list[Race]:
    races: list[Race] = []
    for start in range(0, len(office_ids), 10000):
        races += (db.query(Race).options(joinedload(Race.office))
                  .filter(Race.office_id.in_(office_ids[start:start + 10000]), Race.election_type == ElectionType.GENERAL,
                          Race.election_date.in_(days)).all())
    return races


def _called_seats(db: Session, fips: str, c: dict, loaded: "_Chambers | None" = None) -> tuple[dict[str, int], int, list]:
    """(seats awarded by an accepted call per party family, seats on the ballot, [(race id, seats awarded)]) for one chamber's general election of the cycle.
    `loaded`: everything already read for many chambers at once (_load_chambers); without it this chamber is read on its own."""
    if loaded is None:
        loaded = _load_chambers(db, [(fips, c["key"])])
    seats = election_night_summary.displayed_general(loaded.races.get((fips, c["key"]), []))
    total = sum({r.office_id: (r.office.seats or 1) for r in seats}.values())
    called = [r for r in seats if r.status == RaceStatus.CALLED]
    snaps, families = loaded.snaps, loaded.families
    counts = {"DEM": 0, "REP": 0, "OTHER": 0}
    keys = []
    for race in called:
        awarded = _winner_families(snaps.get(race.id, []), families.get(race.id, {}), race.office.seats or 1)
        if not awarded:                                                # an uncontested seat with no result row to carry a winner flag: the ballot names the winner
            active = georgia_results.active_candidates(race)
            if active and len(active) <= (race.office.seats or 1):
                awarded = [party_family(x.party) for x in active]
        for fam in awarded:
            counts[fam] = counts.get(fam, 0) + 1
        keys.append((race.id, len(awarded)))
    return counts, total, keys


@router.get("/api/state/{fips}/legislature/{chamber}/call-counts")
def legislature_call_counts(fips: str, chamber: str, db: Session = Depends(get_db)):
    """Backs the chamber map's "seats up for grabs" bar -- the state counterpart of /api/us/chamber-call-counts: how many of this chamber's November 2026 seats have been called for each
    party, fresh from the DB on every request. A seat is awarded only by an accepted call (Race.status CALLED with winner-flagged snapshots); a multi-member race awards one seat per
    winner and any seat it has not yet awarded stays unresolved. Never a lead, never guessed."""
    s = _state_entry(fips, _year_of(db))
    c = _chamber_entry(s, chamber)
    counts, total, keys = _called_seats(db, fips, c)
    awarded_total = sum(counts.values())
    return JSONResponse({
        "totalRaces": total, "calledDem": counts["DEM"], "calledRep": counts["REP"], "calledOther": counts["OTHER"],
        "uncalled": max(0, total - awarded_total),
        "revision": hashlib.sha1(repr((counts, sorted(keys))).encode()).hexdigest()[:12],
    }, headers={"Cache-Control": "no-cache"})


# ---- control of each state's legislature (the national map's colours) ------------------------------------------------------------------------------------------

def _data_json(name: str) -> dict:
    try:
        return json.loads((Path(__file__).resolve().parent.parent / "static" / "data" / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def majority_party(dem: int, rep: int, majority: int) -> str:
    """DEM / REP when that party alone holds a majority of the seats, else NONE (a tie, or no party with a majority)."""
    return "DEM" if dem >= majority else "REP" if rep >= majority else "NONE"


def chamber_control(base: dict, balance: dict | None, called: dict[str, int] | None) -> dict:
    """Control of one chamber before the election and after it.

    before: the party holding a majority going in (`base`: state_legislature_control.json). after: a chamber with no seat up keeps it; otherwise a party has it once the seats it
    holds that were NOT up plus the seats awarded to it by accepted calls reach a majority (`decided`); when every seat is awarded and nobody has a majority it is `NONE`; until then
    the chamber is undecided and `after` is None. `flipped` is set only for a decided change between the two major parties."""
    if base.get("nonpartisan"):
        return {"before": "NONPARTISAN", "after": "NONPARTISAN", "decided": True, "flipped": False}
    majority = base["majoritySeats"]
    before = majority_party(base["democratic"], base["republican"], majority)
    if not balance or not balance.get("seatsUp"):
        return {"before": before, "after": before, "decided": True, "flipped": False, "seatsUp": 0}
    called = called or {"DEM": 0, "REP": 0, "OTHER": 0}
    dem = balance["democratic"]["notUp"] + called.get("DEM", 0)
    rep = balance["republican"]["notUp"] + called.get("REP", 0)
    awarded = sum(called.values())
    uncalled = max(0, balance["seatsUp"] - awarded)
    after = majority_party(dem, rep, majority) if (dem >= majority or rep >= majority) else ("NONE" if uncalled == 0 else None)
    flipped = after in ("DEM", "REP") and before in ("DEM", "REP") and after != before
    return {"before": before, "after": after, "decided": after is not None, "flipped": flipped, "seatsUp": balance["seatsUp"], "calledDem": called.get("DEM", 0),
            "calledRep": called.get("REP", 0), "calledOther": called.get("OTHER", 0), "uncalled": uncalled, "securedDem": dem, "securedRep": rep}


def state_control(chambers: list[dict]) -> dict:
    """The state's colour on the national map: control of every partisan chamber together (DEM = every chamber Democratic, REP = every one Republican, SPLIT = anything else).
    A chamber still undecided counts as it was before the election and sets `pending`. `flip` is the party that took control of the whole legislature by flipping a chamber."""
    partisan = [c for c in chambers if c["before"] != "NONPARTISAN"]
    if not partisan:
        return {"control": "NONPARTISAN", "pending": False, "flip": None, "flipped_chambers": []}
    effective = [c["after"] if c["decided"] else c["before"] for c in partisan]
    control = effective[0] if len(set(effective)) == 1 and effective[0] in ("DEM", "REP") else "SPLIT"
    flipped = [c["key"] for c in partisan if c["flipped"]]
    flip = control if control in ("DEM", "REP") and any(c["flipped"] and c["after"] == control for c in partisan) else None
    return {"control": control, "pending": any(not c["decided"] for c in partisan), "flip": flip, "flipped_chambers": flipped}


@dataclass
class _Chambers:
    races: dict          # (state fips, chamber key) -> the chamber's general-election races of the cycle
    snaps: dict          # race id -> newest statewide rows, called races only
    families: dict       # race id -> {candidate id: party family}, called races only


def _load_chambers(db: Session, chambers: list[tuple[str, str]]) -> _Chambers:
    """The offices, races, results and candidates of many chambers, in a handful of queries instead of several per chamber."""
    if not chambers:
        return _Chambers({}, {}, {})
    year = _year_of(db)
    rows = (db.query(Office).filter(Office.state_fips.in_(sorted({f for f, _ in chambers})), Office.type.in_(sorted({_office_type(f, k) for f, k in chambers}, key=str)))
            .order_by(Office.id).all())
    by_state: dict[tuple, list[Office]] = {}
    for o in rows:
        by_state.setdefault((o.state_fips, o.type), []).append(o)
    offices = {(f, k): _chamber_offices(by_state.get((f, _office_type(f, k)), []), f, k) for f, k in chambers}
    days = {f: _general_day(f, year) for f, _ in chambers}
    every = _general_races(db, sorted({o.id for group in offices.values() for o in group}), sorted(set(days.values())))
    by_office: dict[int, list[Race]] = {}
    for r in every:
        by_office.setdefault(r.office_id, []).append(r)
    races = {(f, k): sorted((r for o in group for r in by_office.get(o.id, []) if r.election_date == days[f]), key=lambda r: r.id)
             for (f, k), group in offices.items()}
    called = [r for group in races.values() for r in election_night_summary.displayed_general(group) if r.status == RaceStatus.CALLED]
    ids = sorted({r.id for r in called})
    snaps = election_night_summary.latest_statewide_by_race(db, ids)
    families = election_night_summary.party_families(db, ids)
    # An uncontested seat with no result row names its winner from its ballot: read those ballots together (the session keeps them on the races).
    unawarded = [r.id for r in called if not _winner_families(snaps.get(r.id, []), families.get(r.id, {}), r.office.seats or 1)]
    for start in range(0, len(unawarded), 500):
        db.query(Race).options(selectinload(Race.candidates)).filter(Race.id.in_(unawarded[start:start + 500])).all()
    return _Chambers(races, snaps, families)


def legislature_control_payload(db: Session) -> dict:
    year = _year_of(db)
    manifest = _manifest(year)
    suffix = "" if year == SUPPORTED_YEAR else f"_{year}"
    base = _data_json(f"state_legislature_control{suffix}.json")
    balance = _data_json(f"state_legislature_balance{suffix}.json")
    loaded = _load_chambers(db, [(s["fips"], c["key"]) for s in manifest["states"] for c in s["chambers"]
                                 if c["key"] in ("upper", "lower") and f"{s['fips']}_{c['key']}" in base
                                 and (balance.get(f"{s['fips']}_{c['key']}") or {}).get("seatsUp")])
    states = []
    for s in manifest["states"]:
        chambers = []
        for c in s["chambers"]:
            key = f"{s['fips']}_{c['key']}"
            if c["key"] not in ("upper", "lower") or key not in base:
                continue
            bal = balance.get(key)
            counts = None
            if bal and bal.get("seatsUp"):
                counts, _total, _keys = _called_seats(db, s["fips"], c, loaded)
            info = chamber_control(base[key], bal, counts)
            chambers.append({"key": c["key"], "name": c["name"], "totalSeats": base[key]["totalSeats"], "majoritySeats": base[key]["majoritySeats"],
                             **({"beforeSeats": {"DEM": base[key]["democratic"], "REP": base[key]["republican"], "OTHER": base[key]["other"]}} if not base[key].get("nonpartisan") else {}),
                             **info})
        states.append({"fips": s["fips"], "abbr": s["abbr"], "chambers": chambers, **state_control(chambers)})
    return {"year": manifest["year"], "states": states}


@router.get("/api/state-legislative/control")
def state_legislative_control(db: Session = Depends(get_db)):
    """Who controls each state's legislature -- before the cycle's election and, as seats are called, after it -- for the State Legislative national map's colours
    (blue / red / purple, with the deeper shade and a FLIP label where control changed hands). Every figure comes from the sourced baseline plus accepted calls."""
    return JSONResponse(legislature_control_payload(db), headers={"Cache-Control": "no-cache"})


@router.get("/api/state/{fips}/legislature/{chamber}/districts.geojson")
def legislature_districts_geojson(
    fips: str, chamber: str, election: str = Query(default="GENERAL"), db: Session = Depends(get_db),
):
    """Geometry and properties together (the original combined shape); the map itself now loads
    geometry.geojson (cached) and statuses.json separately."""
    s = _state_entry(fips, _year_of(db))
    if _year_of(db) == SUPPORTED_YEAR:
        s = _with_special_elections(db, s)
    c = _chamber_entry(s, chamber)
    fc = _geojson(fips, c["key"])
    if fc is None:
        raise HTTPException(status_code=404, detail="No boundary file for this chamber")
    props, meta = _status_properties(db, fips, c, fc, election.upper())
    features = [{"type": "Feature", "id": f["id"], "geometry": f["geometry"], "properties": props[f["id"]]}
                for f in fc["features"]]
    return JSONResponse({"type": "FeatureCollection", "features": features, "meta": meta})


@router.get("/api/state/{fips}/legislature/{chamber}/district/{district_id}/races")
def legislature_district_races(
    fips: str, chamber: str, district_id: str, election: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    s = _state_entry(fips, _year_of(db))
    c = _chamber_entry(s, chamber)
    fc = _geojson(fips, c["key"])
    feature = next((f for f in fc["features"] if f["id"] == district_id), None) if fc else None
    if feature is None:
        raise HTTPException(status_code=404, detail="Unknown district for this chamber")
    from datetime import datetime, timezone

    races: list[dict] = []
    selected_offices = [o for o in _all_offices(db, fips, c["key"]) if _norm(o.district or '') == _norm(district_id)]
    office = selected_offices[0] if selected_offices else None
    if office is not None:
        poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
        now = datetime.now(timezone.utc)
        db_races = db.query(Race).filter(Race.office_id.in_([o.id for o in selected_offices])).order_by(Race.election_date, Race.party, Race.office_id).all()
        races = [_race_dict(r, poll_closes, now) for r in db_races]
        # The ballot itself, for contests whose results are not sourced (the results endpoint has nothing then).
        for r, d in zip(db_races, races):
            d["candidates"] = [{"name": c.name, "party": c.party, "incumbent": c.incumbent}
                               for c in georgia_results.active_candidates(r)]
    if election:
        races = [r for r in races if r["election_type"] == election.upper()]
    return {
        "seats": (sum(o.seats or 1 for o in selected_offices) if any(o.seat_position for o in selected_offices) else (office.seats if office is not None else None)) or 1,
        "district_id": district_id, "name": feature["properties"]["name"], "chamber": c["key"],
        "chamber_name": c["name"], "state": s["name"], "races": races,
        "results_source": "database" if races else None,
        "note": None if races else (
            f"No {s['name']} {c['name']} candidate or result data has been sourced for this district yet."),
    }


_CLIPPED_COUNTIES: dict[tuple[str, str, str], list[dict]] = {}
CLIP_VERSION = "clip-v2"  # bump when the clipping/cleanup algorithm changes: stored artifacts are then recomputed
CLIP_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "clip_cache" / "legislative"


def clip_artifact_key() -> str:
    """A stored clip is valid only for this boundary version + algorithm version."""
    return f"{_manifest()['boundary_version']}|{CLIP_VERSION}"


def _clip_path(fips: str, chamber: str, district_id: str) -> Path:
    return CLIP_DIR / f"{fips}_{chamber}" / f"{district_id}.json"


@lru_cache(maxsize=8)
def _counties_frame(fips: str):
    """The state's county (town, for town-level states) frame with display names, prepared once per state and
    spatially indexed, instead of loaded/copied/named again for every district."""
    from app.geo import load_boundaries as lb

    counties = (lb.load_county_subdivisions(fips) if fips in lb.TOWN_LEVEL_STATE_FIPS else lb.load_counties(state_fips=fips)).copy()
    counties["DISPLAY_NAME"] = lb._county_display_names(counties)
    counties.sindex  # build the spatial index now
    return counties


def compute_county_clip(fips: str, geometry: dict) -> list[dict]:
    """Counties cut down to the piece inside one legislative district -- the same clip-and-clean the House
    district map uses. Only counties whose box meets the district are intersected (spatial index)."""
    import geopandas as gpd
    from shapely.geometry import shape

    from app.geo import load_boundaries as lb

    counties = _counties_frame(fips)
    district = gpd.GeoSeries([shape(geometry)], crs="EPSG:4326").to_crs(counties.crs).iloc[0]
    candidates = counties.iloc[counties.sindex.query(district, predicate="intersects")]
    clipped = gpd.clip(candidates, district)
    clipped = clipped[~clipped.geometry.is_empty]
    clipped = clipped.copy()
    clipped["geometry"] = clipped["geometry"].apply(lb._largest_polygon)
    clipped = lb._drop_clip_sliver_rows(clipped)
    return [{
        "type": "Feature", "id": row["GEOID"], "geometry": row["geometry"].__geo_interface__,
        # County-level results for state legislative races are not sourced anywhere yet: has_results stays
        # False (the map shows "no results reported", never a statewide or whole-county number).
        "properties": {"fips": row["GEOID"], "name": row["DISPLAY_NAME"], "has_results": False},
    } for _, row in clipped.iterrows()]


def _clipped_county_features(fips: str, chamber: str, district_id: str, geometry: dict) -> list[dict]:
    """Hot process cache, then the prepared on-disk artifact (ingestion/prepare_legislative_clips.py), then --
    only for a district nobody prepared -- a live clip that is persisted for next time. A failure is never
    cached: it propagates and the next request retries."""
    key = (fips, chamber, district_id)
    if key in _CLIPPED_COUNTIES:
        return _CLIPPED_COUNTIES[key]
    path = _clip_path(fips, chamber, district_id)
    features = None
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if stored.get("key") == clip_artifact_key():
            features = stored["features"]
    except (OSError, ValueError):
        pass
    if features is None:
        features = compute_county_clip(fips, geometry)
        try:
            from ingestion.atomic_write import atomic_write_json

            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, {"key": clip_artifact_key(), "features": features})
        except OSError:
            pass  # a read-only disk costs only the persistence, never the response
    if len(_CLIPPED_COUNTIES) > 2000:  # bounded hot layer
        _CLIPPED_COUNTIES.pop(next(iter(_CLIPPED_COUNTIES)))
    _CLIPPED_COUNTIES[key] = features
    return features

def _parish_votes_left(latest, leader):
    """The precinct-share estimate, except in Louisiana: its early votes are counted apart from precincts, so the share of precincts in says nothing about the share of the vote."""
    if leader.source_provider == "LouisianaSOS" and not leader.is_final:
        return None
    return routes_map._precinct_ratio_votes_left(latest, leader.is_final, leader.pct_reporting)


def _district_wide_props(db: Session, race: Race | None) -> dict | None:
    """The race's own district-level result, in the shape the House district map shades its counties with.
    Legislative county-level results are not sourced, so every county piece carries the district-wide result
    (flagged district_wide_only so tooltips say so) -- never a number invented for a county."""
    if race is None:
        return None
    from app.services import race_calling_service

    from app.services.snapshot_selection import authoritative_snapshots
    snaps = race_calling_service.statewide_latest_snapshots(db, race.id) if race.office.state_fips == "13" else authoritative_snapshots(db, ResultSnapshot, race.id, statewide=True)
    if not snaps:
        return None
    latest = sorted(
        race_calling_service.best_snapshot_per_candidate(snaps).values(),
        key=lambda x: x.vote_pct if x.vote_pct is not None else -1.0, reverse=True,
    )
    leader = latest[0]
    if not (any(x.votes for x in latest) or leader.pct_reporting):
        return None
    ranked = [x.vote_pct for x in latest if x.vote_pct is not None]
    final = race_calling_service.is_statewide_final(db, race.id)
    return {
        "has_results": True,
        "leading_candidate": leader.candidate.name,
        "leading_party": leader.candidate.party,
        "leading_vote_pct": leader.vote_pct,
        # No lead-over-second-place margin when several seats are filled: the top finishers all advance/win.
        "margin": ranked[0] - ranked[1] if len(ranked) >= 2 and not (race.office.seats and race.office.seats > 1) else None,
        "pct_reporting": leader.pct_reporting,
        "is_final": leader.is_final,
        "candidates": routes_map._sorted_candidates(latest, routes_map._runoff_advanced_names(db, race), routes_map._is_blanket_primary(race)),
        "district_wide_only": True,
        "reporting_basis": leader.reporting_basis,
        "votes_left": 0 if final else _parish_votes_left(latest, leader),
    }


@router.get("/api/state/{fips}/legislature/{chamber}/district/{district_id}/counties.geojson")
def legislature_district_counties(
    fips: str, chamber: str, district_id: str, race_id: int | None = None, db: Session = Depends(get_db),
    subdivision: str = "COUNTY",
):
    if subdivision not in {"COUNTY", "MUNICIPALITY"}:
        raise HTTPException(status_code=400, detail="Unknown legislative subdivision")
    s = _state_entry(fips)
    c = _chamber_entry(s, chamber)
    fc = _geojson(fips, c["key"])
    feature = next((f for f in fc["features"] if f["id"] == district_id), None) if fc else None
    if feature is None:
        raise HTTPException(status_code=404, detail="Unknown district for this chamber")
    race = db.get(Race, race_id) if race_id is not None else None
    if race_id is not None and race is None:
        raise HTTPException(status_code=404, detail="Unknown race")
    if race is not None and (race.office.state_fips != fips or race.office.type != _office_type(fips, c["key"])
                             or _norm(race.office.district or "") != _norm(district_id)):
        raise HTTPException(status_code=404, detail="That race is not in this district")
    if subdivision == 'MUNICIPALITY':
        from app.api.routes_municipal import municipal_collection
        from app.services import municipal_service
        if not municipal_service.is_municipal_state(fips):
            raise HTTPException(status_code=404, detail='This state has no municipal map')
        try:
            collection = municipal_service.clipped_geometry(fips, feature['geometry'])
        except OSError:
            raise HTTPException(status_code=404, detail='Municipal boundaries are not built for this state')
        return municipal_collection(db, fips, collection, race, district_scope=True)
    wide = _district_wide_props(db, race)
    local = {}
    if race is not None:
        from app.services import race_calling_service
        from app.services.us_general_results import request_local_refresh
        request_local_refresh(race.id)
        groups = race_calling_service.best_snapshots_by_county(db, race.id)
        for code,rows in groups.items():
            latest=sorted(race_calling_service.best_snapshot_per_candidate(rows).values(),key=lambda s: s.votes if s.votes is not None else -1,reverse=True)
            if not latest or not any(s.votes for s in latest):
                continue
            leader=latest[0]
            percentages=[s.vote_pct for s in latest if s.vote_pct is not None]
            local[code]=dict(has_results=True,leading_candidate=leader.candidate.name,leading_party=leader.candidate.party,
                leading_vote_pct=leader.vote_pct,margin=percentages[0]-percentages[1] if len(percentages)>1 and (race.office.seats or 1)==1 else None,
                pct_reporting=leader.pct_reporting,is_final=all(s.is_final for s in latest),
                candidates=routes_map._sorted_candidates(latest,routes_map._runoff_advanced_names(db,race),routes_map._is_blanket_primary(race)),
                district_wide_only=False,reporting_basis=leader.reporting_basis,
                votes_left=_parish_votes_left(latest,leader))
            routes_map.vote_shares.restate_leader(local[code])
    features = []
    for f in _clipped_county_features(fips, c["key"], district_id, feature["geometry"]):
        props = dict(f["properties"])
        if str(f['id']) in local:
            props.update(local[str(f['id'])])
        elif race is not None and wide is not None and wide.get('reporting_basis')!='source_progress':
            props.update(wide)
        features.append({**f, "properties": props})
    return JSONResponse({
        "type": "FeatureCollection", "features": features,
        "meta": {"district_id": district_id, "district_name": feature["properties"]["name"], "chamber": c["key"],
                 "county_results_available": bool(local), "district_wide_result": wide is not None},
    })
