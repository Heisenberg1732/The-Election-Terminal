"""Seed only SOS-announced House runoffs, without changing first-round votes.

Public protocol verified 2026-11-09. Run after reloading the main race CSV too:
  python -m ingestion.load_louisiana_runoffs
The target date is the already-sourced PollClose row, not a calculated offset.
"""

from datetime import date, datetime, timezone
import json
from pathlib import Path

import requests
from sqlalchemy import select

from app.models.election import Office, OfficeType, Race, Candidate, ElectionType, RaceStatus, PollClose
from app.services.louisiana_results import BASE, items, choice_identity, key, number
from ingestion.atomic_write import atomic_write_json

FIRST_DATE = date(2026, 11, 3)
RUNOFF_DATE = date(2026, 12, 12)
ROSTERS = Path(__file__).with_name("louisiana_runoff_rosters_2026.json")


def announced_rosters(index, meta, votes):
    if not any(datetime.strptime(r["ElectionDate"], "%m/%d/%Y").date() == FIRST_DATE for r in items(index["Dates"]["Date"])):
        raise ValueError("Source does not list the first-round election date")
    results = {str(r["ID"]): r for r in items(votes["Races"]["Race"])}
    out = []
    import re

    for contest in items(meta["Races"]["Race"]):
        match = re.fullmatch(r"U\.?\s*S\.?\s*Representative\s*--\s*(\d+)(?:st|nd|rd|th) Congressional District", contest["SpecificTitle"], re.I)
        if not match:
            continue
        result = results.get(str(contest["ID"]))
        if not result:
            raise ValueError("House source result missing")
        roster = {str(c["ID"]): c for c in items(contest["Choice"])}
        rows = items(result["Choice"])
        if len(rows) != len(roster) or {str(c["ID"]) for c in rows} != set(roster):
            raise ValueError("Incomplete source choices")
        advances = [c for c in rows if c.get("Outcome") == "Runoff"]
        if not advances:
            continue
        if (
            len(advances) != 2
            or any(c.get("Outcome") == "Elected" for c in rows)
            or str(contest.get("CanHaveRunoff")) != "1"
            or number(contest["NumberToBeElected"]) != 1
            or not all(number(c["VoteTotal"]) > 0 for c in advances)
        ):
            raise ValueError("Ambiguous source runoff decision")
        out.append(
            {
                "district": str(int(match[1])).zfill(2),
                "sourceContestId": str(contest["ID"]),
                "choices": [{"sourceChoiceId": str(c["ID"]), "sourceLabel": roster[str(c["ID"])]["Desc"]} for c in advances],
            }
        )
    return out


def apply_rosters(db, rosters):
    """One transaction owned by caller; never create/delete snapshots or calls."""
    polls = db.scalars(select(PollClose).where(PollClose.state_fips == "22", PollClose.election_date == RUNOFF_DATE)).all()
    if not any("runoff" in (p.notes or "").lower() and "house" in (p.notes or "").lower() for p in polls):
        raise ValueError("No sourced Louisiana House runoff calendar row")
    touched = []
    for row in rosters:
        offices = db.scalars(select(Office).where(Office.state_fips == "22", Office.type == OfficeType.HOUSE)).all()
        matches = [o for o in offices if str(o.district or "").zfill(2) == row["district"]]
        if len(matches) != 1:
            raise ValueError("House office missing or ambiguous")
        office = matches[0]
        firsts = db.scalars(select(Race).where(Race.office_id == office.id, Race.election_date == FIRST_DATE, Race.election_type == ElectionType.GENERAL, Race.is_runoff.is_(False))).all()
        if len(firsts) != 1:
            raise ValueError("First-round race missing or ambiguous")
        candidates = []
        for choice in row["choices"]:
            name, party = choice_identity(choice["sourceLabel"])
            matches = [c for c in firsts[0].candidates if key(c.name) == name and c.party == party and not c.withdrawn]
            if len(matches) != 1:
                raise ValueError("Official runoff candidate needs database roster review")
            candidates.append(matches[0])
        if len({c.id for c in candidates}) != 2:
            raise ValueError("Duplicate runoff candidate")
        existing = db.scalars(select(Race).where(Race.office_id == office.id, Race.election_date == RUNOFF_DATE)).all()
        if len(existing) > 1:
            raise ValueError("Duplicate runoff race")
        race = existing[0] if existing else None
        expected = {(c.name, c.party) for c in candidates}
        if race is not None:
            if not race.is_runoff or race.election_type != ElectionType.GENERAL or {(c.name, c.party) for c in race.candidates} != expected:
                raise ValueError("Existing runoff differs; refusing destructive roster changes")
        else:
            race = Race(office_id=office.id, election_date=RUNOFF_DATE, election_type=ElectionType.GENERAL, status=RaceStatus.UPCOMING, is_runoff=True, is_rcv=False)
            db.add(race)
            db.flush()
            for c in candidates:
                db.add(Candidate(race_id=race.id, name=c.name, party=c.party, incumbent=c.incumbent, photo_url=c.photo_url, withdrawn=False))
            db.flush()
        touched.append({"raceId": race.id, "district": row["district"], "candidates": sorted(name for name, party in expected)})
    return touched


def fetch_rosters():
    documents = {}
    for blob in ["ElectionDates.htm", "20261103/RacesCandidates_Multiparish.htm", "20261103/Votes_Multiparish.htm"]:
        response = requests.get(BASE, params={"blob": blob}, timeout=(4, 12))
        response.raise_for_status()
        documents[blob] = response.json()
    rows = announced_rosters(*documents.values())
    return {
        "sourceUrls": [requests.Request("GET", BASE, params={"blob": blob}).prepare().url for blob in documents],
        "checkedAt": datetime.now(timezone.utc).isoformat(),
        "firstDate": FIRST_DATE.isoformat(),
        "runoffDate": RUNOFF_DATE.isoformat(),
        "runoffDateSource": "https://www.sos.la.gov/elections-voting/election-dates",
        "contests": rows,
    }


def main():
    from app.db import SessionLocal

    data = fetch_rosters()
    # Keep the reviewed, sourced roster available for reproducible reloads.
    atomic_write_json(ROSTERS, data)
    with SessionLocal() as db:
        with db.begin():
            report = apply_rosters(db, data["contests"])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
