"""Static reference: which states run a genuine nonpartisan blanket/jungle
primary, and how many top finishers advance to the general regardless of
vote share -- a permanent legal fact (like app/services/runoff_states.py's
majority-runoff threshold or app/geo/state_timezones.py's zone mapping),
not per-cycle data, so it's appropriate to keep as code rather than an
ingested/curated table.

Real, sourced facts (cross-checked against ingestion/state_primary_types.csv's
own BLANKET rows, which record the same three states but only as free-text
notes, not a structured advance count):
  - Alaska: top FOUR advance (2020 Ballot Measure 2's nonpartisan top-four
    primary -- https://ballotpedia.org/Top-four_primary).
  - California: top TWO advance (Prop 14, 2010 -- NCSL's primary-types
    reference).
  - Washington: top TWO advance (same top-two model as California -- NCSL's
    primary-types reference).

Used only to gate this app's own live "guaranteed top-N advance" projection
(see race_calling_service.is_top_n_clinched, wired in routes_map._round_summary)
-- a state simply not appearing here means that projection is never shown for
it, not that its primary isn't a real blanket primary at all
(routes_map._is_blanket_primary detects that generically, from Race.party
being None, and still shows any real provider-sourced "advanced" flag
regardless of whether this module has an entry for the state).
"""

BLANKET_PRIMARY_ADVANCE_COUNT: dict[str, int] = {
    "AK": 4,
    "CA": 2,
    "WA": 2,
}


def advance_count(state_abbr: str) -> int | None:
    return BLANKET_PRIMARY_ADVANCE_COUNT.get(state_abbr)
