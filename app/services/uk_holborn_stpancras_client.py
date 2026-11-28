"""Client for the 2026 Holborn and St Pancras by-election, sourced from
Democracy Club's public Elections API (candidates.democracyclub.org.uk) --
the same structured, community-maintained open-data source
WhoCanIVoteFor.co.uk itself runs on, and the standard source UK civic-tech
and newsroom tooling uses for candidate lists and by-election results.

Confirmed live 2026-09-14 via
  GET https://candidates.democracyclub.org.uk/api/next/ballots/parl.holborn-and-st-pancras.by.2026-10-08/
Real, no API key required. Ballot id follows Democracy Club's own stable
"parl.<constituency-slug>.by.<election-date>" scheme.

This by-election was triggered by Keir Starmer's real resignation from the
House of Commons on 2026-09-01 (having already left the premiership in
July 2026 -- see UK_PARTY_LEADERS's own comment in map_app.js for that
part of the timeline); polling day is 2026-10-08, confirmed both here and
via Camden Council's own notice of election.

The SAME ballot endpoint serves this app for the whole real lifecycle of
the by-election, not just the pre-election candidate list:
  - `sopn`: null until the real Statement of Persons Nominated is
    published (Camden's own official nomination deadline is 2026-09-15,
    SOPN due 2026-09-16) -- non-null afterward.
  - `candidates_locked`: false until nominations close, confirming no
    more real candidates can be added; true afterward.
  - `candidacies[i].elected` / `candidacies[i].result`: both null until
    the count is declared; `result.num_ballots` (real vote count) and
    top-level `elected` (real bool) populate once it is -- confirmed
    directly against an already-decided real 2026 by-election on this
    exact same endpoint (Makerfield, 2026-06-18: Andy Burnham's real
    result.num_ballots there is 24927, matching the real hand-sourced
    figure already in UK_BYELECTIONS.E14001350 in map_app.js exactly).
  - top-level `results`: null until declared; once it is, carries real
    `num_turnout_reported`/`turnout_percentage`/`num_spoilt_ballots`/
    `total_electorate` plus a real `source` URL citing the actual
    returning officer's own results page (Democracy Club's own citation,
    not this app's), matching this app's own "always cite the real
    source" convention.

No candidate photos are sourced by this client (unlike UK_BYELECTIONS'
existing five entries, whose photos were separately, manually processed
from Wikimedia Commons) -- candidates for a still-upcoming by-election are
too likely to change before nominations lock for that manual step to be
worth doing early; NO_PHOTO_AVATAR_URL is what actually renders for a
candidate with no photo, same as everywhere else in this app.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import httpx

BALLOT_ID = "parl.holborn-and-st-pancras.by.2026-10-08"
BASE_URL = "https://candidates.democracyclub.org.uk/api/next"
BALLOT_URL = f"{BASE_URL}/ballots/{BALLOT_ID}/"
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}


@dataclass(frozen=True)
class Candidate:
    name: str
    party_name: str  # Democracy Club's own official party name, e.g. "Labour Party"
    party_ec_id: str  # Electoral Commission party id, e.g. "PP53"
    person_id: int | None
    elected: bool | None  # None until the real count is declared
    votes: int | None  # None until the real count is declared


@dataclass(frozen=True)
class BallotResult:
    election_date: str
    sopn_published: bool
    candidates_locked: bool
    declared: bool
    candidates: list[Candidate] = field(default_factory=list)
    turnout: int | None = None
    turnout_pct: float | None = None
    total_electorate: int | None = None
    spoilt_ballots: int | None = None
    source_url: str | None = None  # real returning-officer source, once declared


def parse_ballot(data: dict) -> BallotResult:
    """Pure parse of one real Democracy Club ballot JSON payload (see
    fetch_ballot) into this module's own typed shape. Never fetches
    anything itself, so it's directly testable against a real captured
    fixture (see tests/fixtures and tests/test_uk_holborn_stpancras_client.py)."""
    candidacies = data.get("candidacies") or []
    candidates = []
    for c in candidacies:
        party = c.get("party") or {}
        person = c.get("person") or {}
        result = c.get("result") or {}
        candidates.append(
            Candidate(
                name=person.get("name", ""),
                party_name=party.get("name", ""),
                party_ec_id=party.get("ec_id", ""),
                person_id=person.get("id"),
                elected=c.get("elected"),
                votes=result.get("num_ballots"),
            )
        )
    # Once real votes are in, the real winner/highest-vote candidate leads
    # the list (same "sorted by real total" convention as every other
    # country's own results.json in this app); before that, Democracy
    # Club's own candidacies order (roughly nomination order) is kept
    # as-is rather than reordered on nothing.
    if any(c.votes is not None for c in candidates):
        candidates.sort(key=lambda c: -(c.votes or 0))

    results = data.get("results") or {}
    # Real declaration requires an actual elected candidate, not merely a
    # non-null top-level `results` object -- confirmed-live gap (see
    # improvements.txt's own "HOLBORN AND ST PANCRAS" plan): Democracy
    # Club's own real schema can in principle publish `results` with
    # real turnout/metadata filled in while counting is still underway,
    # before any real candidacy.elected is actually set -- a placeholder/
    # in-progress results object must never be read as "the real winner
    # is known" (see REAL_MAKERFIELD_DECLARED in tests/fixtures, whose
    # own real declared shape DOES have exactly one candidacy.elected ==
    # True; this is the same real signal checked here).
    declared = any(c.get("elected") is True for c in candidacies)
    return BallotResult(
        election_date=(data.get("election") or {}).get("election_date", ""),
        sopn_published=data.get("sopn") is not None,
        candidates_locked=bool(data.get("candidates_locked")),
        declared=declared,
        candidates=candidates,
        turnout=results.get("num_turnout_reported"),
        turnout_pct=results.get("turnout_percentage"),
        total_electorate=results.get("total_electorate"),
        spoilt_ballots=results.get("num_spoilt_ballots"),
        source_url=results.get("source"),
    )


async def fetch_ballot(client: httpx.AsyncClient) -> dict | None:
    """Real live fetch -- None (never guessed) if Democracy Club genuinely
    doesn't have this ballot yet."""
    resp = await client.get(BALLOT_URL, headers=HEADERS)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()
