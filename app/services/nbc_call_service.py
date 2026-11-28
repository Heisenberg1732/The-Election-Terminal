"""Real, live NBC News vote data for a race's candidates (see
app/services/nbc_client.py) -- fetched fresh from nbcnews.com's own public
results API on every call, matching this app's other live-external-signal
services (app/services/fec_service.py's OpenFEC totals, app/services/
polling_service.py's polling average).

Used only as a real, independent data-quality cross-check for this app's
own AP-style statistical projection (see app/services/
ap_style_call_service.py) -- confirming that this app's own scraped
provider data for the current leader roughly agrees with NBC's own,
separately-scraped real vote counts before committing to a projected call.
Deliberately never surfaces NBC's own editorial callStatus/isWinner
judgment anywhere in this app -- see nbc_client.py's module docstring:
only the real `votes` figures are used here, never NBC's own call.
"""
from __future__ import annotations

import httpx
from sqlalchemy.orm import Session

from app.models.election import OfficeType, Race, State
from app.services import nbc_client


def fetch_corroboration_votes_for_race(db: Session, race: Race) -> dict[int, int] | None:
    """{candidate_id: NBC's own real, independently-scraped vote count},
    for whichever of this race's real candidates could be confidently
    matched -- None whenever NBC has no real, live page for this race's
    office type, election season (see nbc_client's module docstring:
    general-election pages aren't published on NBC's site yet as of this
    app's current cycle), or state, or when none of this race's real
    candidates could be confidently matched to NBC's own real per-candidate
    data. Deliberately drops NBC's own callStatus/isWinner fields entirely
    here -- see module docstring: only real vote counts are ever used.
    """
    office_type = race.office.type
    if not nbc_client.is_supported_office(office_type):
        return None

    state = db.query(State).filter(State.fips == race.office.state_fips).first()
    if state is None:
        return None

    url = nbc_client.race_url(state.name, office_type, race.election_type)
    if url is None:
        return None

    try:
        data = nbc_client.fetch_race_json(url)
    except httpx.HTTPError:
        return None
    if data is None:
        return None

    if office_type == OfficeType.HOUSE and race.office.district is not None:
        result = nbc_client.extract_house_district_calls(data, race.office.district)
    else:
        result = nbc_client.extract_calls(data)
    if result is None:
        return None

    active = [c for c in race.candidates if not c.withdrawn]
    votes_by_candidate_id: dict[int, int] = {}
    for call in result.calls:
        if call.votes is None:
            continue
        candidate = nbc_client.match_candidate(call, active)
        if candidate is None:
            continue
        votes_by_candidate_id[candidate.id] = call.votes
    return votes_by_candidate_id or None
