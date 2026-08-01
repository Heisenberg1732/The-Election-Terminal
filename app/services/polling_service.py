"""Aggregate polling averages — a plain mean across every Poll (or
GenericBallotPoll) row on file (see ingestion/load_polls.py and
ingestion/load_generic_ballot_polls.py). Not computed on the fly from
arbitrary web data — only ever reflects polls someone has actually loaded,
so a race (or the national generic ballot) nobody has researched yet
honestly reports unavailable rather than silently showing nothing.

A poll from a pollster with a known partisan lean is corrected first (see
_apply_house_effect) using that pollster's independently-measured bias
rather than trusted at face value — the "adjusted" values (not the
pollster's raw topline) are both what's averaged into the aggregate and
what's shown per-poll, with the correction disclosed via house_effect_*
fields so callers can label it rather than presenting it as unadjusted.

average_polling (per-race, keyed by Candidate) and average_generic_ballot
(national, keyed directly by party) share the same _apply_house_effect —
a generic-ballot response's "candidate" IS its party, so the correction
logic only needed a party-lookup argument generalized from "look up a
Candidate row's party" to "any key -> party mapping" to serve both.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.election import Candidate, GenericBallotPoll, GenericBallotResponse, Poll, PollResponse, Race


def party_family(party: str | None) -> str:
    """Source data mixes full party names ("Democratic", "Republican") from
    some ingestion paths with abbreviations ("DEM", "REP") from others —
    this normalizes either to one consistent family so a comparison against
    Poll.house_effect_party ("DEM"/"REP") works regardless of which form a
    given Candidate row happens to use. Mirrors the frontend's
    partyColorFamily() in map_app.js.
    """
    if not party:
        return "OTHER"
    p = party.strip().lower()
    if p.startswith("dem"):
        return "DEM"
    if p.startswith("rep"):
        return "REP"
    return "OTHER"


def _apply_house_effect(
    responses: dict, party_of: dict, party: str | None, pts: float | None
) -> dict:
    """Shift `pts` of vote share from the response(s) sharing the pollster's
    known-lean party to the response(s) of other parties, proportionally on
    each side — correcting a pollster's independently-measured historical
    bias (see Poll.house_effect_party/pts) before its numbers are averaged
    in, rather than either trusting them at face value or leaving the poll
    out entirely.

    `responses` and `party_of` share the same keys — a Candidate.id for a
    per-race poll, or a party code ("DEM"/"REP") directly for a generic-
    ballot poll, where the "candidate" and its party are the same thing.
    `party_of` maps each key to its already-normalized party family (see
    party_family), decoupling this correction from what a key actually is.

    A no-op (returns responses unchanged) when there's no house effect to
    apply, or when every response is the same party as the lean (e.g. a
    same-party primary) — a pollster's general-election R/D lean isn't a
    coherent adjustment to make within an all-Republican or all-Democratic
    field.
    """
    if not party or not pts:
        return responses
    favored_keys = [k for k in responses if party_of[k] == party]
    other_keys = [k for k in responses if party_of[k] != party]
    if not favored_keys or not other_keys:
        return responses
    favored_total = sum(responses[k] for k in favored_keys)
    shift = min(pts, favored_total)
    other_total = sum(responses[k] for k in other_keys)
    adjusted = dict(responses)
    for k in favored_keys:
        share = (responses[k] / favored_total) if favored_total else (1 / len(favored_keys))
        adjusted[k] = responses[k] - shift * share
    for k in other_keys:
        share = (responses[k] / other_total) if other_total else (1 / len(other_keys))
        adjusted[k] = responses[k] + shift * share
    return adjusted


def average_polling(db: Session, race: Race) -> dict | None:
    """Everything a caller might need from this race's polling: the
    per-poll breakdown (adjusted responses) and the sorted, averaged
    per-candidate toplines. Returns None if no Poll rows exist for the
    race — callers decide how to report that (e.g. race_polling's
    {"available": False}, or the ticker simply skipping this race).
    """
    polls = db.query(Poll).filter(Poll.race_id == race.id).order_by(Poll.field_end_date.desc()).all()
    if not polls:
        return None

    poll_ids = [p.id for p in polls]
    responses = db.query(PollResponse).filter(PollResponse.poll_id.in_(poll_ids)).all()
    responses_by_poll: dict[int, list[PollResponse]] = {}
    for r in responses:
        responses_by_poll.setdefault(r.poll_id, []).append(r)

    candidate_ids = {r.candidate_id for r in responses}
    candidates_by_id = {c.id: c for c in db.query(Candidate).filter(Candidate.id.in_(candidate_ids)).all()}
    # A candidate who's since dropped out of the race (see Candidate.withdrawn
    # — e.g. Graham Platner's July 2026 withdrawal from ME's Senate general)
    # shouldn't keep appearing in the CURRENT polling topline just because an
    # old poll tested him — same convention as _sorted_candidates/
    # _ballot_preview in routes_map.py. The old poll rows themselves stay in
    # the DB untouched (real, historical data), just excluded from this
    # aggregate.
    active_ids = {cid for cid, c in candidates_by_id.items() if not c.withdrawn}
    party_of = {cid: party_family(c.party) for cid, c in candidates_by_id.items() if cid in active_ids}

    # Adjusted (not raw) per-poll responses, computed once and reused for
    # both the aggregate sums and the per-poll breakdown.
    adjusted_by_poll: dict[int, dict[int, float]] = {}
    for p in polls:
        raw = {r.candidate_id: r.pct for r in responses_by_poll.get(p.id, []) if r.candidate_id in active_ids}
        adjusted_by_poll[p.id] = _apply_house_effect(raw, party_of, p.house_effect_party, p.house_effect_pts)

    # A poll that no longer has at least 2 active candidates after the
    # withdrawn-candidate filter above (e.g. an old head-to-head poll of a
    # matchup where one side has since dropped out) can't represent a
    # meaningful comparison for the CURRENT race anymore — surfacing just
    # the remaining candidate's old number would read as current polling
    # when it isn't. Drop the whole poll from this aggregate rather than
    # show a one-sided fragment; the real poll data stays in the DB either
    # way, this only affects what this race's current topline reflects.
    polls = [p for p in polls if len(adjusted_by_poll[p.id]) >= 2]
    if not polls:
        return None
    # Keep adjusted_by_poll in sync with the filtered polls list — otherwise
    # the sums/counts pass below (which iterates adjusted_by_poll, not
    # polls) would still fold in the dropped one-sided fragments.
    adjusted_by_poll = {p.id: adjusted_by_poll[p.id] for p in polls}

    sums: dict[int, float] = {}
    counts: dict[int, int] = {}
    for adjusted in adjusted_by_poll.values():
        for cid, pct in adjusted.items():
            sums[cid] = sums.get(cid, 0.0) + pct
            counts[cid] = counts.get(cid, 0) + 1

    averaged = sorted(
        (
            {
                "name": candidates_by_id[cid].name,
                "party": candidates_by_id[cid].party,
                "photo_url": candidates_by_id[cid].photo_url,
                "avg_pct": sums[cid] / counts[cid],
                "n_polls": counts[cid],
            }
            for cid in sums
        ),
        key=lambda c: -c["avg_pct"],
    )

    return {
        "polls": polls,
        "candidates_by_id": candidates_by_id,
        "adjusted_by_poll": adjusted_by_poll,
        "averaged": averaged,
    }


GENERIC_BALLOT_PARTY_LABELS = {"DEM": "Generic Democrat", "REP": "Generic Republican"}


def average_generic_ballot(db: Session) -> dict | None:
    """Same house-effect-corrected averaging as average_polling, over
    GenericBallotPoll/GenericBallotResponse instead of a specific race's
    Poll/PollResponse — the national "would you vote for the Democrat or
    Republican in your district" tracker. Returns None if no
    GenericBallotPoll rows exist yet.
    """
    polls = db.query(GenericBallotPoll).order_by(GenericBallotPoll.field_end_date.desc()).all()
    if not polls:
        return None

    poll_ids = [p.id for p in polls]
    responses = db.query(GenericBallotResponse).filter(GenericBallotResponse.poll_id.in_(poll_ids)).all()
    responses_by_poll: dict[int, list[GenericBallotResponse]] = {}
    for r in responses:
        responses_by_poll.setdefault(r.poll_id, []).append(r)

    # A generic-ballot response's key IS already its party — no Candidate
    # lookup needed, party_of is just the identity mapping _apply_house_effect
    # expects.
    adjusted_by_poll: dict[int, dict[str, float]] = {}
    for p in polls:
        raw = {r.party: r.pct for r in responses_by_poll.get(p.id, [])}
        party_of = {party: party for party in raw}
        adjusted_by_poll[p.id] = _apply_house_effect(raw, party_of, p.house_effect_party, p.house_effect_pts)

    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for adjusted in adjusted_by_poll.values():
        for party, pct in adjusted.items():
            sums[party] = sums.get(party, 0.0) + pct
            counts[party] = counts.get(party, 0) + 1

    averaged = sorted(
        (
            {
                "name": GENERIC_BALLOT_PARTY_LABELS.get(party, party),
                "party": party,
                "photo_url": None,
                "avg_pct": sums[party] / counts[party],
                "n_polls": counts[party],
            }
            for party in sums
        ),
        key=lambda c: -c["avg_pct"],
    )

    return {
        "polls": polls,
        "adjusted_by_poll": adjusted_by_poll,
        "averaged": averaged,
    }
