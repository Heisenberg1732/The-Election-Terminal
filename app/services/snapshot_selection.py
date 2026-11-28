"""Indexed selection of current returns without sorting every historical row.

Constants are SQL literals so SQLite can use the matching expression index.
No result cache: each request sees newly committed returns and corrections;
only the immutable, parameterized SQL structure is reused.
"""
from functools import lru_cache

from sqlalchemy import bindparam, case, func, literal_column, select


def authority_order(snapshot):
    return (
        snapshot.votes.isnot(None).desc(),
        snapshot.is_final.desc(),
        case(
            (snapshot.reporting_basis == literal_column("'source_progress'"), literal_column("-1.0")),
            else_=func.coalesce(snapshot.pct_reporting, literal_column("-1.0")),
        ).desc(),
        snapshot.timestamp.desc(),
    )


def _statement(snapshot, statewide, provider_filter=None):
    filters = [snapshot.race_id == bindparam('authority_race_id')]
    if statewide:
        filters.append(snapshot.county_fips.is_(None))
    if provider_filter is not None:
        filters.append(provider_filter)
    keys = (select(snapshot.county_fips, snapshot.candidate_id)
            .where(*filters).distinct().subquery())
    tip = (select(snapshot.id).where(
        *filters,
        snapshot.county_fips.is_not_distinct_from(keys.c.county_fips),
        snapshot.candidate_id == keys.c.candidate_id,
    ).order_by(*authority_order(snapshot)).limit(1).correlate(keys).scalar_subquery())
    return select(snapshot).where(snapshot.id.in_(select(tip).select_from(keys)))


@lru_cache(maxsize=8)
def _unfiltered_statement(snapshot, statewide):
    # SQL structure only, never rows, sessions or a particular race's ID.
    # Polling thousands of races must not repeatedly clone the same columns
    # and foreign-key metadata while foreground requests are trying to run.
    return _statement(snapshot, statewide)


def authoritative_snapshots(db, snapshot, race_id, *, statewide=False, provider_filter=None):
    """Read current indexed tips; reuse SQL structure, never election data.

    The source filter still applies to both keys and selected rows. Every
    execution observes newly committed batches, retractions and corrections.
    """
    statement = (_unfiltered_statement(snapshot, statewide) if provider_filter is None
                 else _statement(snapshot, statewide, provider_filter))
    rows = db.execute(statement, {'authority_race_id': race_id}).scalars().all()
    from app.services.reviewed_candidate_aliases import deduplicate_snapshots
    return deduplicate_snapshots(rows)
