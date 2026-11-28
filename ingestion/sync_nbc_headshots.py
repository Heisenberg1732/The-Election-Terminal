"""Source real candidate headshots from NBC News's own live election-results
feed (nbcnews.com/firecracker -- see app/services/nbc_client.py) instead of
the Wikimedia+rembg fallback pipeline (ingestion/find_candidate_photos.py).

NBC's own per-candidate `headshotUrl` (media-cldnry.s-nbcnews.com/.../
firecracker/headshots/{year}/...) is already a real, background-removed,
pre-sized (confirmed live: 512x256 RGBA, transparent) photo -- the exact
same convention this app's own /static/images/candidates/{id}.png files
already use, so a matched real NBC headshot needs no further processing at
all, just a download. Preferred over the Wikimedia+rembg pipeline wherever
NBC has a real one: it's the same source NBC's own broadcast/site graphics
use, cropped and lit consistently candidate-to-candidate, rather than
whatever candid/press photo Wikipedia happened to have on file.

Matching reuses nbc_client.match_candidate exactly as-is (the same real,
surname-first, never-guess-across-ambiguity logic app/services/
nbc_call_service.py already trusts for vote corroboration) -- never a new,
separately-maintained matching rule. NBC's own generic silhouette
(candidate_fallback_light.png, see nbc_client.is_real_headshot) is treated
as "no real photo," same as no headshotUrl at all: this script only ever
writes a photo when NBC's own page shows a genuine one, and simply leaves
Candidate.photo_url untouched otherwise (never overwrites an existing
Wikimedia+rembg photo with nothing).

A statewide office (Senate/Governor/Attorney General/Secretary of State)
serves every party's real primary for that office from ONE url (see
nbc_client.extract_all_calls); this script fetches that url once and
matches every real PRIMARY Race under that (state, office) against the
combined pool. House is handled separately via NBC's own bulk per-state
house-results page (nbc_client.extract_all_house_calls), one real fetch
covering every real district's delegation at once.

Once a real candidate's photo is sourced, the exact same image is also
applied to that same real person's GENERAL-race Candidate row under the
same Office (matched the same way general_candidate_derivation.py links
them: an exact Candidate.name match within the same office_id) -- so a
primary winner's real NBC photo carries through to their general-election
listing without a second, separate NBC lookup.

Usage:
  python -m ingestion.sync_nbc_headshots [--state SC] [--office GOVERNOR] [--dry-run]
"""
from __future__ import annotations

import argparse
import time

import httpx
from sqlalchemy.orm import Session

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, State
from app.services import nbc_client
from ingestion.portrait_manifest import is_verified_studio_photo, is_reviewed_centered_photo

STATIC_DIR = "app/static/images/candidates"
HEADERS = {"User-Agent": nbc_client.USER_AGENT}

# Candidate ids already fixed by hand this session (real NBC headshot
# already applied) -- explicitly left alone rather than silently re-fetched.
# 245/409/688 (GA Governor's real "Rick Jackson", REP, all three of the
# primary + both general rows) are a confirmed real name collision: NBC's
# own feed apparently carries a DIFFERENT real "Rick Jackson" elsewhere
# (surname-matched by nbc_client.match_candidate with no state/office
# disambiguation available from the name alone), whose photo then
# propagated to all three of these rows via this script's own
# _propagate_to_general. Fixed 2026-09-03 by fetching Georgia's own
# real, race-scoped NBC headshot directly (GA_G00_R_R_JACKSON.png, from
# the real GA Governor PRIMARY race's own NBC results page -- the same
# real source/convention this whole script already uses, just applied by
# hand here instead of via the generic cross-state name match that got
# it wrong the first time).
_SKIP_CANDIDATE_IDS = {586, 731, 245, 409, 688}

_STATEWIDE_OFFICE_TYPES = (
    OfficeType.SENATE, OfficeType.GOVERNOR, OfficeType.ATTORNEY_GENERAL, OfficeType.SECRETARY_OF_STATE,
)


def _download(url: str, attempts: int = 3) -> bytes | None:
    for attempt in range(attempts):
        try:
            resp = httpx.get(url, headers=HEADERS, timeout=20.0, follow_redirects=True)
        except httpx.HTTPError:
            time.sleep(2.0 * (attempt + 1))
            continue
        if resp.status_code == 200:
            return resp.content
        if resp.status_code in (429, 503):
            time.sleep(3.0 * (attempt + 1))
            continue
        return None
    return None


def _save_photo(candidate_id: int, image_bytes: bytes) -> str:
    path = f"{STATIC_DIR}/{candidate_id}.png"
    with open(path, "wb") as f:
        f.write(image_bytes)
    return f"/static/images/candidates/{candidate_id}.png"


def _propagate_to_general(db: Session, candidate: Candidate, image_bytes: bytes, stats: dict, dry_run: bool) -> None:
    """Same real person's GENERAL-race row under the same Office, matched
    the exact way general_candidate_derivation.py links primary winner ->
    general candidate (an exact Candidate.name match within the same
    office_id) -- see this module's own docstring."""
    office_id = candidate.race.office_id
    siblings = (
        db.query(Candidate)
        .join(Race, Race.id == Candidate.race_id)
        .filter(
            Race.office_id == office_id,
            Race.election_type == ElectionType.GENERAL,
            Candidate.name == candidate.name,
            Candidate.id != candidate.id,
        )
        .all()
    )
    for sib in siblings:
        if sib.id in _SKIP_CANDIDATE_IDS or is_verified_studio_photo(sib.photo_url) or is_reviewed_centered_photo(sib.photo_url):
            continue
        stats["propagated_to_general"] += 1
        if dry_run:
            continue
        sib.photo_url = _save_photo(sib.id, image_bytes)


def _process_race(db: Session, race: Race, calls: list, dry_run: bool, stats: dict, verbose: bool) -> None:
    # NBC result data and portrait reuse permissions are separate. These races
    # now use reviewed public-use portraits or the local person placeholder.
    from app.services.us_portrait_policy import OFFICES
    if race.office.type.value in OFFICES:
        stats["blocked_unlicensed_photo_import"] = stats.get("blocked_unlicensed_photo_import", 0) + len(calls)
        return
    active = [c for c in race.candidates if not c.withdrawn and c.id not in _SKIP_CANDIDATE_IDS]
    if not active:
        return
    for call in calls:
        if not nbc_client.is_real_headshot(call.headshot_url):
            continue
        candidate = nbc_client.match_candidate(call, active)
        if candidate is None:
            continue
        if is_verified_studio_photo(candidate.photo_url):
            stats["preserved_studio"] = stats.get("preserved_studio", 0) + 1
            continue
        if is_reviewed_centered_photo(candidate.photo_url):
            stats["preserved_centering"] = stats.get("preserved_centering", 0) + 1
            continue
        stats["matched"] += 1
        image_bytes = _download(call.headshot_url)
        if image_bytes is None:
            stats["download_failed"] += 1
            continue
        stats["downloaded"] += 1
        if verbose:
            print(f"    {candidate.name} <- {call.headshot_url}")
        if not dry_run:
            candidate.photo_url = _save_photo(candidate.id, image_bytes)
            db.commit()
        _propagate_to_general(db, candidate, image_bytes, stats, dry_run)
        if not dry_run:
            db.commit()
        time.sleep(0.15)  # polite to NBC's image CDN, one request at a time


def sync_statewide(db: Session, state: State, office_type: OfficeType, dry_run: bool, verbose: bool, stats: dict) -> None:
    races = (
        db.query(Race)
        .join(Office, Office.id == Race.office_id)
        .filter(
            Office.state_fips == state.fips,
            Office.type == office_type,
            Race.election_type == ElectionType.PRIMARY,
            Race.is_special.is_(False),
        )
        .all()
    )
    if not races:
        return

    url = nbc_client.race_url(state.name, office_type, ElectionType.PRIMARY)
    if url is None:
        return
    try:
        data = nbc_client.fetch_race_json(url)
    except httpx.HTTPError as exc:
        stats["fetch_errors"] += 1
        print(f"  {state.abbr} {office_type.value}: fetch error ({exc.__class__.__name__})")
        return
    if data is None:
        return
    calls = nbc_client.extract_all_calls(data)
    if not calls:
        return
    if verbose:
        print(f"  {state.abbr} {office_type.value}: {len(calls)} NBC candidates, {len(races)} real race(s)")
    for race in races:
        _process_race(db, race, calls, dry_run, stats, verbose)


def sync_house(db: Session, state: State, dry_run: bool, verbose: bool, stats: dict) -> None:
    races = (
        db.query(Race)
        .join(Office, Office.id == Race.office_id)
        .filter(
            Office.state_fips == state.fips,
            Office.type == OfficeType.HOUSE,
            Race.election_type == ElectionType.PRIMARY,
            Race.is_special.is_(False),
        )
        .all()
    )
    if not races:
        return

    url = nbc_client.race_url(state.name, OfficeType.HOUSE, ElectionType.PRIMARY)
    if url is None:
        return
    try:
        data = nbc_client.fetch_race_json(url)
    except httpx.HTTPError as exc:
        stats["fetch_errors"] += 1
        print(f"  {state.abbr} HOUSE: fetch error ({exc.__class__.__name__})")
        return
    if data is None:
        return
    calls = nbc_client.extract_all_house_calls(data)
    if not calls:
        return
    if verbose:
        print(f"  {state.abbr} HOUSE: {len(calls)} NBC candidates, {len(races)} real district race(s)")
    for race in races:
        _process_race(db, race, calls, dry_run, stats, verbose)


def main(state_filter: list[str] | None, office_filter: list[str] | None, dry_run: bool, verbose: bool) -> None:
    init_db()
    db = SessionLocal()
    stats = {
        "matched": 0, "downloaded": 0, "download_failed": 0,
        "propagated_to_general": 0, "fetch_errors": 0,
    }
    try:
        states = db.query(State).order_by(State.abbr).all()
        if state_filter:
            states = [s for s in states if s.abbr in state_filter]

        offices = [OfficeType[o] for o in office_filter] if office_filter else list(_STATEWIDE_OFFICE_TYPES) + [OfficeType.HOUSE]
        from app.services.us_portrait_policy import OFFICES
        offices = [office for office in offices if office.value not in OFFICES]
        if not offices:
            print("Photo imports disabled for Senate, House and governor: use the reviewed public-use portrait workflow.")
            return

        for state in states:
            print(f"[{state.abbr}] matched={stats['matched']} downloaded={stats['downloaded']} propagated={stats['propagated_to_general']}", flush=True)
            for office_type in offices:
                if office_type == OfficeType.HOUSE:
                    sync_house(db, state, dry_run, verbose, stats)
                elif office_type in _STATEWIDE_OFFICE_TYPES:
                    sync_statewide(db, state, office_type, dry_run, verbose, stats)
                time.sleep(0.3)  # polite to NBC's API

        print("\n=== Summary ===")
        for k, v in stats.items():
            print(f"{k}: {v}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", action="append", dest="states", help="Limit to specific state abbr(s)")
    parser.add_argument(
        "--office", action="append", dest="offices",
        choices=["SENATE", "GOVERNOR", "ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "HOUSE"],
        help="Limit to specific office type(s)",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    main(args.states, args.offices, args.dry_run, args.verbose)
