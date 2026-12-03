"""Indexed selection of current returns without sorting every historical row.

Constants are SQL literals so SQLite can use the matching expression index.
No result cache: each request sees newly committed returns and corrections;
only the immutable, parameterized SQL structure is reused.
"""
from functools import lru_cache

from sqlalchemy import bindparam, case, func, literal_column, null, select, union_all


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


def _places(snapshot, filters):
    """The race's reporting places (None is the statewide total), found by seeking from one to the next in the (race, place) index. Listing them with
    DISTINCT read every history row, which took seconds for a race with a long count."""
    first = select(func.min(snapshot.county_fips)).where(*filters).scalar_subquery()
    walk = select(first.label('county_fips')).cte('reporting_places', recursive=True)
    following = (select(func.min(snapshot.county_fips)).where(*filters, snapshot.county_fips > walk.c.county_fips)
                 .correlate(walk).scalar_subquery())
    walk = walk.union_all(select(following).where(walk.c.county_fips.isnot(None)))
    return union_all(select(null().label('county_fips')),
                     select(walk.c.county_fips).where(walk.c.county_fips.isnot(None))).subquery()


def _keys(snapshot, filters, places):
    """The (place, candidate) pairs with any row, walked the same way: one index seek per pair instead of one read per history row."""
    def candidate(source, *after):
        return (select(func.min(snapshot.candidate_id))
                .where(*filters, snapshot.county_fips.is_not_distinct_from(source.c.county_fips), *after)
                .correlate(source).scalar_subquery().label('candidate_id'))
    walk = select(places.c.county_fips, candidate(places)).cte('reporting_pairs', recursive=True)
    following = select(func.min(snapshot.candidate_id)).where(
        *filters, snapshot.county_fips.is_not_distinct_from(walk.c.county_fips),
        snapshot.candidate_id > walk.c.candidate_id).correlate(walk).scalar_subquery()
    walk = walk.union_all(select(walk.c.county_fips, following).where(walk.c.candidate_id.isnot(None)))
    return select(walk.c.county_fips, walk.c.candidate_id).where(walk.c.candidate_id.isnot(None)).subquery()


def _statement(snapshot, statewide, provider_filter=None):
    filters = [snapshot.race_id == bindparam('authority_race_id')]
    if statewide:
        filters.append(snapshot.county_fips.is_(None))
        places = select(null().label('county_fips')).subquery()
    if provider_filter is not None:
        filters.append(provider_filter)
    if not statewide:
        places = _places(snapshot, filters)
    keys = _keys(snapshot, filters, places)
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
