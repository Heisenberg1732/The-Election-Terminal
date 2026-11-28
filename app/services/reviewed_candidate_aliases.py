"""Resolve individually reviewed duplicate imports without rewriting returns.

These are database identities, not fuzzy name matches. Gregg Hull's campaign
biography explicitly identifies him as Greggory D. Hull:
https://gregghull.com/meet-the-team/
The 2026 NM governor imports created both names in each round. Their vote
counts are alternative observations of one person, never additive votes.
"""

# (race ID, legacy candidate ID, canonical candidate ID, exact imported names)
_REVIEWED = (
    (115, 336, 582, "Gregg Hull", "Greggory Hull"),
    (186, 19433, 2409, "Gregg Hull", "Greggory Hull"),
)


def deduplicate_snapshots(rows):
    """Prefer a numeric canonical return in the same race and geographic unit.

    Keep legacy-only locations/history available. Exact IDs AND names must
    agree; no surname guesses, summing, or cross-county replacements. Original
    database snapshots remain intact for provenance and later corrections.
    """
    rows = list(rows)
    races = {getattr(r, "race_id", None) for r in rows}
    rules = [rule for rule in _REVIEWED if rule[0] in races]
    if not rules:
        return rows
    suppress = set()
    for race_id, legacy, canonical, legacy_name, canonical_name in rules:
        units = {
            r.county_fips for r in rows
            if r.race_id == race_id and r.candidate_id == canonical
            and r.votes is not None and r.candidate is not None
            and r.candidate.name == canonical_name
        }
        for r in rows:
            if (r.race_id == race_id and r.candidate_id == legacy
                    and r.county_fips in units and r.candidate is not None
                    and r.candidate.name == legacy_name):
                suppress.add(id(r))
    return [r for r in rows if id(r) not in suppress]
