"""Loads New Hampshire's real per-town/per-ward party registration data
(see app/services/new_hampshire_voter_registration_client.py) into
CountyVoterRegistration, keyed by this app's real town-level County.fips
(NH's 259 real towns/cities -- see ingestion/migrate_nh_to_towns.py).

Async (unlike this app's usual plain-CSV loaders) since it fetches live
over the network, matching new_hampshire_client.py's own async client --
load_latest is a plain async function so
app/services/voter_registration_updater.py's recurring scheduler can await
it directly from its own already-running event loop; main() is the only
place that wraps it in asyncio.run(), for standalone/manual use:

  python -m ingestion.load_nh_voter_registration

Idempotent re-run by design (upsert keyed by County.fips, the same pattern
ingestion/load_county_voter_registration.py already uses) -- re-running
against the same report just re-writes the same real numbers; running it
after sos.nh.gov posts a genuinely newer report updates every matched town
in place. A handful of NH's real, sparsely-populated North Country towns
have no row in sos.nh.gov's own report at all (see the client module's own
docstring) -- those stay a disclosed gap, never backfilled with a guess.
"""
from __future__ import annotations

import asyncio

import httpx
from sqlalchemy.orm import Session

from app.db import SessionLocal, init_db
from app.models.election import County, CountyVoterRegistration
from app.services import new_hampshire_voter_registration_client as nh_client

NEW_HAMPSHIRE_FIPS = "33"


async def load_latest(db: Session) -> tuple[int, int, str | None]:
    """Fetches NH's real, currently-latest party-registration report and
    upserts every real matched town's CountyVoterRegistration row.

    Returns (n_loaded, n_unmatched, as_of_date_iso). as_of_date_iso is None
    if no report could be fetched at all right now -- sos.nh.gov being
    briefly unreachable (network blip, Akamai hiccup) is never treated as
    an error, matching the client's own None-return convention; the caller
    (voter_registration_updater) just tries again at its next scheduled check.
    """
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        html = await nh_client.fetch_page_html(client)
        if html is None:
            return 0, 0, None
        report = nh_client.find_latest_report(html)
        if report is None:
            return 0, 0, None
        xlsx_bytes = await nh_client.fetch_workbook_bytes(client, report.url)
        if xlsx_bytes is None:
            return 0, 0, None

    counties = db.query(County).filter(County.state_fips == NEW_HAMPSHIRE_FIPS).all()
    county_by_upper = {c.name.upper(): c.name for c in counties}
    county_by_name = {c.name: c for c in counties}

    rows = nh_client.parse_workbook(xlsx_bytes, county_by_upper)
    matched = [r for r in rows if r.matched_county_name]
    unmatched = [r for r in rows if not r.matched_county_name]

    n_loaded = 0
    for row in matched:
        county = county_by_name[row.matched_county_name]
        existing = db.get(CountyVoterRegistration, county.fips)
        if existing is None:
            db.add(CountyVoterRegistration(
                county_fips=county.fips,
                registered_voters=row.total,
                dem_registered_voters=row.dem,
                rep_registered_voters=row.rep,
                as_of_date=report.as_of_date,
                source_url=report.url,
            ))
        else:
            existing.registered_voters = row.total
            existing.dem_registered_voters = row.dem
            existing.rep_registered_voters = row.rep
            existing.as_of_date = report.as_of_date
            existing.source_url = report.url
        n_loaded += 1

    db.commit()
    return n_loaded, len(unmatched), report.as_of_date.isoformat()


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        n_loaded, n_unmatched, as_of = asyncio.run(load_latest(db))
        if as_of is None:
            print("Could not fetch NH's party-registration report right now (source unreachable) -- no data changed.")
        else:
            print(f"Loaded {n_loaded} real NH towns/cities as of {as_of} ({n_unmatched} unmatched).")
    finally:
        db.close()


if __name__ == "__main__":
    main()
