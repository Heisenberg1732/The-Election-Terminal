"""Static reference: which states require a primary candidate to win an
outright majority to avoid a runoff, and that real majority threshold.

Permanent legal fact (like state boundaries or timezones — see
app/geo/state_timezones.py), not election-cycle data, so it's appropriate
to keep as code rather than an ingested/curated table.

Scoped to the states with a straightforward, well-documented ">50% to
avoid a runoff" rule (source: NCSL's primary-runoff-states reference,
cross-checked against each state's own election code): Alabama, Arkansas,
Georgia, Mississippi, Oklahoma, South Carolina, Texas.

Deliberately EXCLUDES North Carolina, which also has a primary runoff
system but with a genuinely different, harder-to-model trigger (a trailing
candidate may REQUEST a runoff if the leader won less than 30% — not a
simple ">50% avoids it" rule symmetric with the states above). Modeling NC
with the same 50% threshold as everyone else would misrepresent its real
rule, so it's left out entirely rather than represented with a guessed
number — this list is used only to gate a live "guaranteed top-two"
runoff projection (see race_calling_service.is_top_two_clinched), and a
state simply not appearing here means that projection is never shown for
it, not that no runoff system exists.
"""
from __future__ import annotations

from datetime import date

RUNOFF_MAJORITY_THRESHOLD: dict[str, float] = {
    "AL": 0.50,
    "AR": 0.50,
    "GA": 0.50,
    "MS": 0.50,
    "OK": 0.50,
    "SC": 0.50,
    "TX": 0.50,
}


def requires_runoff_majority(state_abbr: str) -> bool:
    return state_abbr in RUNOFF_MAJORITY_THRESHOLD


# A November contest that is really an OPEN PRIMARY, decided by a December runoff when nobody wins a majority. Louisiana's U.S. House races in 2026 only: Act 7 of the 2026 session cancelled
# the House party primaries and moved the races to an all-party open primary on 3 November, with the top two meeting in a 12 December runoff unless one candidate wins more than half
# (sources: the Louisiana Secretary of State's 2026 calendar as reported by WAFB/KALB, 14 May 2026; the Green Papers' Louisiana page). Keyed by (state, office type, election date) so the
# rule never leaks into another year, when Louisiana's House returns to closed party primaries and a plurality general.
GENERAL_RUNOFF_DATES: dict[tuple[str, str, date], date] = {
    ("LA", "HOUSE", date(2026, 11, 3)): date(2026, 12, 12),
    # Georgia SOS's 2026 election calendar: a Nov 3 candidate contest
    # without an outright majority proceeds to the December 1 runoff.
    **{('GA',kind,date(2026,11,3)):date(2026,12,1) for kind in (
        'SENATE','HOUSE','GOVERNOR','LIEUTENANT_GOVERNOR','ATTORNEY_GENERAL',
        'SECRETARY_OF_STATE','OTHER_STATEWIDE','STATE_LEG_UPPER','STATE_LEG_LOWER')},
}


# November contests decided by ranked-choice tabulation when no candidate wins a majority of first choices: Alaska's U.S. Senate, U.S. House and Governor general elections (the top four from the
# August primary appear on the ballot, and the lowest are eliminated round by round until one holds a majority). Keyed like GENERAL_RUNOFF_DATES so the rule never leaks into another year.
GENERAL_RCV_RACES: frozenset[tuple[str, str, date]] = frozenset({
    ("AK", "SENATE", date(2026, 11, 3)),
    ("AK", "HOUSE", date(2026, 11, 3)),
    ("AK", "GOVERNOR", date(2026, 11, 3)),
})


def general_uses_rcv(state_abbr: str | None, office_type, election_date) -> bool:
    """True when this November race goes to ranked-choice tabulation if nobody wins a first-choice majority."""
    return (state_abbr or "", getattr(office_type, "value", office_type), election_date) in GENERAL_RCV_RACES


def general_runoff_date(state_abbr: str | None, office_type, election_date) -> date | None:
    """The runoff date when this November race is decided by a majority-or-runoff rule, else None."""
    return GENERAL_RUNOFF_DATES.get((state_abbr or "", getattr(office_type, "value", office_type), election_date))
