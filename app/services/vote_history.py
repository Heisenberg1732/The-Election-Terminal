"""Recorded cumulative returns, never reconstructed election-night guesses.

The time axis is when this application observed a batch, in UTC. Candidates
unchanged in a batch carry forward within the SAME provider and RCV round.
Switching providers never combines their totals; missing candidates are null,
not zero. Downward corrections remain visible. County totals aren't added to
statewide rows. No writes, external requests or model calls occur here.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

from app.models.election import Candidate, OfficeType, RaceStatus, ResultSnapshot
from app.services.polling_service import party_family


def utc_iso(value):
    if value is None:
        return None
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)).isoformat()


def certified_complete(rows):
    """A projection or 100% precincts is not certified complete vote counting."""
    return bool(rows) and all(s.is_final and s.votes is not None and s.pct_reporting >= 1
        and s.reporting_basis not in {'source_progress', 'counties_reporting', 'precincts_reporting'} for s in rows)


def _call_time(race, rows):
    """When the chart's call line belongs: the call is evidenced from the first count that carries the winner (the source's call arrives with its own snapshot), so Race.called_at -- the moment this
    app recorded the status, which a restart, a late sweep or a backfilled call can push hours past the data -- is used only when it is EARLIER than that, or when no row carries a winner flag."""
    flagged = [r.timestamp for r in rows if getattr(r, "winner", None) and r.timestamp is not None]
    recorded = race.called_at
    if not flagged:
        return recorded
    first = min(flagged)
    if recorded is None:
        return first
    naive = lambda d: d.replace(tzinfo=None) if d.tzinfo is not None else d
    return recorded if naive(recorded) <= naive(first) else first


def history(db, race, *, round_number=None, max_points=1600):
    if race.office.type == OfficeType.HYPOTHETICAL_MARGIN:
        return dict(available=False, reason='Modeled scenarios have no live counting history.', series=[], points=[])
    query = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None))
    if race.is_rcv:
        # Different tabulation rounds are different tallies, not new ballots.
        from sqlalchemy import func
        actual = db.query(func.max(ResultSnapshot.round_number)).filter(
            ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None)).scalar()
        round_number = round_number if round_number is not None else actual
        query = query.filter(ResultSnapshot.round_number == round_number)
    rows = query.order_by(ResultSnapshot.timestamp, ResultSnapshot.id).all()
    local_only = False
    if not rows and not race.is_rcv:
        # Some providers only publish local totals. Sum those observed native
        # units, explicitly labelled partial; never invent unreported votes.
        rows = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id,
            ResultSnapshot.county_fips.isnot(None)).order_by(ResultSnapshot.timestamp, ResultSnapshot.id).all()
        local_only = bool(rows)
    candidates = {c.id: c for c in db.query(Candidate).filter(Candidate.race_id == race.id)}
    if race.office.type == OfficeType.BALLOT_MEASURE:
        from app.services.ballot_measure_calls import NONVOTES
        candidates = {cid: c for cid, c in candidates.items() if c.name.strip().lower() not in NONVOTES}
    groups = defaultdict(list)
    for row in rows:
        if row.timestamp is not None and row.candidate_id in candidates:
            groups[utc_iso(row.timestamp)].append(row)
    cohorts = defaultdict(dict)
    points = []
    latest = []
    prior_signature = None
    for stamp, batch in sorted(groups.items()):
        # Duplicate timestamps across sources are ordered by recorded row ID.
        for row in batch:
            cohorts[row.source_provider][(row.county_fips, row.candidate_id)] = row
        provider = batch[-1].source_provider
        current = cohorts[provider]
        votes = defaultdict(int)
        for s in current.values():
            if s.votes is not None:
                votes[str(s.candidate_id)] += s.votes
        votes = dict(votes)
        if not votes or not any(v > 0 for v in votes.values()):
            continue
        signature = (provider, tuple(sorted(votes.items())), certified_complete(list(current.values())))
        latest = list(current.values())
        if signature != prior_signature:
            points.append(dict(time=stamp, votes=votes, source=provider))
            prior_signature = signature
    # Bound the SVG payload while retaining endpoints, corrections and lead changes.
    total_points = len(points)
    if len(points) > max_points:
        essential = {0, len(points) - 1}
        def leader(point):
            v = point['votes']; top = max(v.values())
            return tuple(sorted(k for k, n in v.items() if n == top))
        for i in range(1, len(points)):
            a, b = points[i-1], points[i]
            if leader(a) != leader(b) or a['source'] != b['source'] or any(v < a['votes'].get(k, v) for k, v in b['votes'].items()):
                essential.update((i-1, i))
        # Preserve meaningful events even when they exceed the ordinary target.
        slots = max(0, max_points-len(essential))
        if slots:
            essential.update(round(i*(len(points)-1)/slots) for i in range(slots+1))
        points = [p for i, p in enumerate(points) if i in essential]
    present = {int(cid) for p in points for cid in p['votes']}
    series = [dict(id=c.id, name=c.name, party=c.party, family=party_family(c.party))
              for c in candidates.values() if c.id in present]
    called_at = utc_iso(_call_time(race, rows)) if race.status == RaceStatus.CALLED else None
    from app.services.race_calling_service import statewide_latest_snapshots
    final_rows = latest if race.is_rcv else statewide_latest_snapshots(db, race.id)
    certified = certified_complete(final_rows)
    return dict(available=bool(points), time_basis='observed_at', series=series, points=points,
        scope='reporting_localities' if local_only else 'racewide',
        total_points=total_points, sampled=len(points) != total_points, round_number=round_number if race.is_rcv else None,
        call=dict(time=called_at, basis=race.call_basis.value if race.call_basis else None) if called_at else None,
        certified=certified, tracking=not certified)
