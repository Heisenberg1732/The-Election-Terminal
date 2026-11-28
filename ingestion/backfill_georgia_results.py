"""Discover official Georgia 2026 contests; dry-run by default, --apply writes.

Captured official JSON and provenance are retained under output/audits. Existing
candidate/result rows are never deleted or reassigned to a different person.
The official-roster ledger excludes obsolete identities from active returns.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

import httpx
from sqlalchemy.orm import joinedload

from app.db import SessionLocal
from app.models.election import Candidate, CallBasis, ElectionType, Office, OfficeType, Race, RaceStatus
from app.services import enhanced_voting_client as ev, georgia_results as ga
from app.services.results_provider import GeorgiaResultsProvider

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://results.sos.ga.gov/results/public/api"


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(6):
        try:
            temp.replace(path)
            break
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


def office_key(kind, district, title):
    district = str(int(district)) if district and str(district).isdigit() else district
    return kind, district, title if kind == OfficeType.OTHER_STATEWIDE else None


def prepare_plan(db, payloads):
    offices = db.query(Office).options(joinedload(Office.races).joinedload(Race.candidates)).filter(Office.state_fips == "13").all()
    by_office = {office_key(o.type, o.district, o.title): o for o in offices}
    plan = []
    for election_id, data in payloads.items():
        metadata = data["election"]
        event_date = date.fromisoformat(metadata["electionDate"][:10])
        title = ev._english_text(metadata.get("name"))
        if metadata.get("isProduction") is not True:
            raise ValueError("Not a production election: " + election_id)
        primary = metadata.get("isPrimary") is True
        runoff = "runoff" in title.lower()
        special = "special" in title.lower() and "general & special" not in title.lower()
        for contest in data["ballotItems"]:
            identity = ga.classify(contest)
            if not identity:
                continue
            kind, district, office_title = identity
            if kind == OfficeType.HOUSE and special and not primary:
                kind = OfficeType.HOUSE_SPECIAL
            stage = ElectionType.PRIMARY if primary else ElectionType.GENERAL
            ballot_party = ga.party(contest.get("partyName")) if primary else None
            if primary and ballot_party not in ("DEM", "REP"):
                continue
            office = by_office.get(office_key(kind, district, office_title))
            matches = [r for r in office.races if r.election_date == event_date and (not primary or r.party == ballot_party)] if office else []
            if len(matches) > 1:
                raise ValueError(f"Ambiguous installed race: {election_id} {contest['name']}")
            race = matches[0] if matches else None
            candidates = list(race.candidates) if race else []
            additions = []
            options = (contest.get("summaryResults") or {}).get("ballotOptions") or []
            for option in options:
                one = {"summaryResults": {"ballotOptions": [option]}}
                if ga.bind_candidates(one, candidates):
                    continue
                name = ev.clean_georgia_candidate_name(ev._english_text(option.get("name")))
                if not name:
                    raise ValueError("Empty official candidate name")
                source_party = ga.option_party(option) or ballot_party or "OTHER"
                if kind == OfficeType.BALLOT_MEASURE:
                    source_party = name.upper() if name in ("Yes", "No") else "OTHER"
                additions.append({"name": name, "party": source_party, "incumbent": "(I)" in ev._english_text(option.get("name"))})
                candidates.append(SimpleNamespace(id=None, name=name, party=source_party))
            bindings = ga.bind_candidates(contest, candidates)
            if not bindings:
                raise ValueError("Cannot uniquely map official roster: " + str(contest["name"]))
            bound = {c.id for c in bindings.values() if c.id is not None}
            excluded = [{"id": c.id, "name": c.name} for c in (race.candidates if race else []) if c.id not in bound]
            entry = {
                "election_id": election_id,
                "election_date": event_date.isoformat(),
                "election_type": stage.value,
                "office_type": kind.value,
                "district": district,
                "title": office_title,
                "party": ballot_party,
                "is_runoff": runoff,
                "is_special": special,
                "office_id": office.id if office else None,
                "race_id": race.id if race else None,
                "contest_id": contest["id"],
                "contest_name": ev._english_text(contest["name"]),
                "add_candidates": additions,
                "excluded_legacy_candidates": excluded,
                "official_candidates": len(options),
                "source_official": metadata.get("isOfficialResults") is True,
            }
            if race:
                entry["election_type"] = race.election_type.value  # retain established special-election modeling
            plan.append(entry)
    # A certified recount supersedes the same date/office/party's original tally.
    chosen = {}
    for entry in plan:
        key = (entry["election_date"], entry["office_type"], entry["district"], entry["title"], entry["party"])
        previous = chosen.get(key)
        if previous is None or "recount" in entry["election_id"].lower() and entry["source_official"]:
            chosen[key] = entry
    return list(chosen.values())


class ArchiveTransport(httpx.AsyncBaseTransport):
    """Serve captured official responses; save only the relevant detail object.

    These are real source responses, not test fixtures. Unknown URLs still use
    verified HTTPS. Every stored object includes its exact URL/body hash/time.
    """

    def __init__(self, folder, payloads, jurisdiction, refresh=False):
        self.folder = folder
        self.payloads = payloads
        self.jurisdiction = jurisdiction
        self.refresh = refresh
        self.delegate = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request):
        url = str(request.url)
        if url == BASE + "/jurisdictions/Georgia":
            return httpx.Response(200, json=self.jurisdiction)
        for election_id, data in self.payloads.items():
            endpoint = BASE + "/elections/Georgia/" + election_id
            if url == endpoint:
                return httpx.Response(200, json=data["election"])
            if url == endpoint + "/data":
                return httpx.Response(200, json=data)
        if "/data/ballot-item/" not in url or not url.startswith(BASE + "/elections/Georgia/"):
            raise ValueError("Unexpected official source URL: " + url)
        path = self.folder / "details" / (hashlib.sha256(url.encode()).hexdigest() + ".json")
        if path.exists() and not self.refresh:
            archive = json.loads(path.read_text(encoding="utf-8"))
            if archive["url"] != url:
                raise ValueError("Archive URL mismatch")
            return httpx.Response(200, json={"ballotItemWithBreakdown": archive["detail"]})
        response = await self.delegate.handle_async_request(request)
        body = await response.aread()
        if response.status_code != 200:
            return httpx.Response(response.status_code, content=body, headers=response.headers)
        from app.services.feed_decoder import decode_response

        decoded = await asyncio.to_thread(decode_response, httpx.Response(200, content=body))
        detail = decoded.get("ballotItemWithBreakdown")
        if detail is not None:
            await asyncio.to_thread(save_json, path, {"url": url, "retrieved_at": datetime.now(timezone.utc).isoformat(), "response_sha256": hashlib.sha256(body).hexdigest(), "detail": detail})
        return httpx.Response(200, json={"ballotItemWithBreakdown": detail})

    async def aclose(self):
        await self.delegate.aclose()


async def main(args):
    folder = ROOT / args.output
    folder.mkdir(parents=True, exist_ok=True)
    payloads = {}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        response = await client.get(BASE + "/jurisdictions/Georgia")
        response.raise_for_status()
        jurisdiction = response.json()
        save_json(folder / "official_jurisdiction.json", jurisdiction)
        for event in jurisdiction.get("elections", []):
            day = event.get("electionDate", "")
            if not ("2026-01-01" <= day <= min("2026-12-31", date.today().isoformat())):
                continue
            election_id = event["publicElectionId"]
            path = folder / "events" / (election_id + ".json")
            if path.exists() and not args.refresh:
                data = json.loads(path.read_text(encoding="utf-8"))
            else:
                response = await client.get(BASE + "/elections/Georgia/" + election_id + "/data")
                response.raise_for_status()
                data = response.json()
                save_json(path, data)
            if data.get("election", {}).get("electionDate", "")[:10] != day:
                raise ValueError("Wrong official election date")
            payloads[election_id] = data
            print("Official event:", day, election_id, len(data.get("ballotItems", [])), flush=True)
    with SessionLocal() as db:
        plan = prepare_plan(db, payloads)
    save_json(folder / "plan.json", plan)
    print(
        "Plan:",
        len(plan),
        "contests;",
        sum(p["race_id"] is None for p in plan),
        "new races;",
        sum(len(p["add_candidates"]) for p in plan),
        "new sourced candidates;",
        sum(bool(p["excluded_legacy_candidates"]) for p in plan),
        "legacy roster discrepancies",
        flush=True,
    )
    if not args.apply:
        return
    if args.general_only:
        plan = [entry for entry in plan if entry["election_date"] == "2026-11-03"]
    if args.race_id:
        plan = [entry for entry in plan if entry["race_id"] in args.race_id]
    checkpoint = "applied-selection.json" if args.race_id else "applied-general.json" if args.general_only else "applied.json"
    backup = ROOT / args.reuse_backup if args.reuse_backup else ROOT / "data/backups" / ("georgia_before_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".sqlite")
    if args.reuse_backup:
        with backup.open("rb") as existing_backup:
            if existing_backup.read(16) != b"SQLite format 3\x00":
                raise ValueError("Not an existing SQLite backup")
    else:
        backup.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(f"file:{(ROOT / 'data/election.db').as_posix()}?mode=ro", uri=True) as source, sqlite3.connect(backup) as target:
            source.backup(target)
    print("Consistent database backup:", backup, flush=True)
    from app.services.live_updater import _write_matched_snapshots, _decide_call_from_records, _requires_runoff_majority_for_call
    from app.services import race_calling_service

    review = json.loads(ga.CONFIG.read_text(encoding="utf-8"))
    transport = ArchiveTransport(folder, payloads, jurisdiction, refresh=args.refresh)
    completed = []
    if args.race_id and (folder / checkpoint).exists():
        completed = [entry for entry in json.loads((folder / checkpoint).read_text(encoding="utf-8")) if entry["race_id"] not in args.race_id]
    async with httpx.AsyncClient(transport=transport, timeout=30) as client:
        # Download before opening write transactions: a slow source must not
        # hold SQLite's writer lock and delay the running application.
        semaphore = asyncio.Semaphore(3)
        captured = 0

        async def capture(entry):
            nonlocal captured
            url = BASE + "/elections/Georgia/" + entry["election_id"] + "/data/ballot-item/" + entry["contest_id"]
            async with semaphore:
                for attempt in range(3):
                    try:
                        response = await client.get(url)
                        response.raise_for_status()
                        break
                    except (httpx.TransportError, httpx.HTTPStatusError):
                        if attempt == 2:
                            raise
                        await asyncio.sleep(1 + attempt)
                captured += 1
                if captured % 50 == 0:
                    print("Official local details captured:", captured, "/", len(plan), flush=True)

        await asyncio.gather(*(capture(entry) for entry in plan))
        print("Official local detail captured for every planned contest", flush=True)
        provider = GeorgiaResultsProvider(session_factory=SessionLocal, http_client=client)
        for index, entry in enumerate(plan):
            with SessionLocal() as db:
                office = (
                    db.get(Office, entry["office_id"])
                    if entry["office_id"]
                    else db.query(Office).filter_by(state_fips="13", type=OfficeType(entry["office_type"]), district=entry["district"], title=entry["title"]).first()
                )
                if office is None:
                    office = Office(state_fips="13", type=OfficeType(entry["office_type"]), district=entry["district"], title=entry["title"])
                    db.add(office)
                    db.flush()
                race = (
                    db.get(Race, entry["race_id"])
                    if entry["race_id"]
                    else db.query(Race)
                    .filter_by(office_id=office.id, election_date=date.fromisoformat(entry["election_date"]), party=entry["party"], election_type=ElectionType(entry["election_type"]))
                    .first()
                )
                if race is None:
                    race = Race(
                        office=office,
                        election_date=date.fromisoformat(entry["election_date"]),
                        party=entry["party"],
                        election_type=ElectionType(entry["election_type"]),
                        is_runoff=entry["is_runoff"],
                        is_special=entry["is_special"],
                    )
                    db.add(race)
                    db.flush()
                for choice in entry["add_candidates"]:
                    if not any(c.name == choice["name"] for c in race.candidates):
                        db.add(Candidate(race=race, **choice))
                db.flush()
                data = payloads[entry["election_id"]]
                contest = next(c for c in data["ballotItems"] if c["id"] == entry["contest_id"])
                bindings = ga.bind_candidates(contest, race.candidates)
                if not bindings:
                    raise ValueError("Roster changed during apply")
                for option in contest["summaryResults"]["ballotOptions"]:
                    candidate = bindings[ev._english_text(option["name"])]
                    # Strip explicit ballot annotations from this same person's
                    # display name; never reassign an ID to another identity.
                    candidate.name = ev.clean_georgia_candidate_name(candidate.name)
                    source_party = ga.option_party(option)
                    if source_party and ga.party(candidate.party) in ("", "OTHER"):
                        candidate.party = source_party
                db.flush()
                # Pin the exact captured election, including a certified recount.
                provider._jurisdiction_cache = {**jurisdiction, "elections": [{"publicElectionId": entry["election_id"], "electionDate": entry["election_date"]}]}
                provider._jurisdiction_cache_at = __import__("time").monotonic()
                records = await provider.fetch_results(race)
                if not records:
                    completed.append({**entry, "applied": False, "reason": "No coherent official returns"})
                    db.rollback()
                    continue
                old_status, old_basis = race.status, race.call_basis
                active_ids = {c.id for c in bindings.values()}
                old_winners = {s.candidate_id for s in race_calling_service.statewide_latest_snapshots(db, race.id) if s.winner is True}
                matched, final = _write_matched_snapshots(db, race, records, "Georgia official backfill")
                if not matched:
                    raise ValueError(f"Official batch quarantined for race {race.id}")
                status, basis = _decide_call_from_records(race, matched, final, _requires_runoff_majority_for_call(race))
                statewide = [r for r in matched if r.county_fips is None and r.votes is not None]
                top = max((r.votes for r in statewide), default=0)
                leaders = {r.candidate_id for r in statewide if r.votes == top} if top > 0 else set()
                if len(statewide) == 1 and top > 0:
                    status, basis = RaceStatus.CALLED, CallBasis.MATH_CLINCHED
                # A former arithmetic call must pass the current arithmetic
                # and majority rules again. Preserving it blindly kept GA-151
                # "won" at 47.88%, despite its scheduled runoff.
                if (
                    old_status == RaceStatus.CALLED
                    and old_basis == CallBasis.NETWORK_PROJECTION
                    and status != RaceStatus.CALLED
                    and len(leaders) == 1
                    and old_winners == leaders
                    and (not _requires_runoff_majority_for_call(race) or top > sum(r.votes for r in statewide) / 2)
                ):
                    status, basis = old_status, old_basis
                race.status = status
                race.call_basis = basis
                if status == RaceStatus.CALLED:
                    race.called_at = race.called_at or datetime.now(timezone.utc)
                else:
                    race.called_at = None
                # Use this complete official batch, not the legacy duplicate
                # candidate rows that the roster ledger will hide after commit.
                if race.election_type == ElectionType.GENERAL:
                    db.flush()
                    for (county, candidate_id), snapshot in race_calling_service.latest_snapshot_map(db, race.id).items():
                        if county is None and candidate_id in active_ids:
                            snapshot.winner = (candidate_id in leaders) if status == RaceStatus.CALLED and len(leaders) == 1 else None
                db.commit()
                roster = {
                    "election_date": entry["election_date"],
                    "office_type": entry["office_type"],
                    "candidate_ids": sorted(c.id for c in bindings.values()),
                    "contest_id": entry["contest_id"],
                    "source_url": BASE + "/elections/Georgia/" + entry["election_id"] + "/data",
                }
                review.setdefault("official_rosters", {})[str(race.id)] = roster
                save_json(ga.CONFIG, review)
                ga._seen.update(data=None)
                completed.append(
                    {
                        **entry,
                        "race_id": race.id,
                        "applied": True,
                        "records": len(matched),
                        "counties": len({r.county_fips for r in matched if r.county_fips}),
                        "status": race.status.value,
                        "call_basis": race.call_basis.value if race.call_basis else None,
                    }
                )
                save_json(folder / checkpoint, completed)
                print(f"{index + 1}/{len(plan)} race {race.id}: {entry['contest_name']}: {len(matched)} rows / {race.status.value}", flush=True)
    save_json(folder / checkpoint, completed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--reuse-backup", help="Resume using a named existing pre-import SQLite backup")
    parser.add_argument("--general-only", action="store_true", help="Refresh November 3 after a complete import")
    parser.add_argument("--race-id", type=int, action="append", help="Resume specific installed contests")
    parser.add_argument("--output", default="output/audits/georgia_2026-11-11/backfill")
    asyncio.run(main(parser.parse_args()))
