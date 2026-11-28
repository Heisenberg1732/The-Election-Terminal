"""The "Too Early to Call" / "Too Close to Call" label for a contest whose results are coming in live -- one rule shared by every election in the app (the U.S. race summaries
and each country whose live results feed has a count in progress).

Three situations, and only the first two are labelled:
  * TOO EARLY: not enough of the vote is in to say anything yet. Either too small a share of the expected vote is counted, or too few separate batches of votes have arrived for the
    way the vote is breaking to mean anything (early batches are rarely a fair sample: mail vs. in-person, city vs. rural, one region reporting first).
  * TOO CLOSE: plenty of vote is in, from several batches, and the system's own calling rules (the projection, the arithmetic of the votes still to come) still cannot call it.
  * Neither -- nothing is labelled -- when the contest is already called (a projection or the authority's own result), is final, has no votes counted yet, has only one
    contender, or is not live (no fresh results are coming in: a months-old partial snapshot is not a count in progress).

This module only characterises. It never makes or changes a call, and it never invents a number: every input is a figure the source or the app's own calling rules already produced,
and an input that is unknown is treated as unknown (never as satisfied).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

TOO_EARLY = "too_early"
TOO_CLOSE = "too_close"

# Less than half of the expected vote counted: early batches are not a fair sample of the whole electorate (same floor race_calling_service uses before it will clinch a call).
MIN_FRACTION_COUNTED = 0.50
# Fewer separate vote batches than this say too little about how the remaining vote will break.
MIN_BATCHES = 3
# At or above this share counted the data is plentiful on its own, even from a source that publishes the count in one or two drops (a statewide PDF, a single results file).
PLENTIFUL_FRACTION_COUNTED = 0.90
# Results older than this are not "coming in": a stale partial snapshot is no longer a live count (Alaska's extended absentee count runs about ten days).
LIVE_WINDOW = timedelta(days=14)


@dataclass(frozen=True)
class Characterization:
    state: str                     # TOO_EARLY | TOO_CLOSE
    reasons: tuple[str, ...]

    @property
    def label(self) -> str:
        return "Too Early to Call" if self.state == TOO_EARLY else "Too Close to Call"


    def to_json(self) -> dict:
        return {"state": self.state, "label": self.label, "reasons": list(self.reasons)}


def as_json(characterization: Characterization | None) -> dict | None:
    """The shape the maps read from a results file: {state, label, reasons}, or null when nothing is labelled."""
    return characterization.to_json() if characterization else None


def leader_decided(votes, fraction_counted: float | None) -> bool:
    """The app's own arithmetic calling rule (race_calling_service.is_mathematically_clinched): the counted lead already exceeds every vote still realistically to come. Used for a
    country whose feed has no call engine of its own, so the label is withheld once the leader is out of reach and "too close" is only said of a count that is not."""
    from app.services.race_calling_service import is_mathematically_clinched

    return is_mathematically_clinched([int(v) for v in votes if v is not None], fraction_counted)


def results_are_live(last_update: datetime | None, *, now: datetime | None = None) -> bool:
    """True when the newest result for the contest is recent enough to be a count in progress. Naive datetimes are read as UTC (what the database stores)."""
    if last_update is None:
        return False
    now = now or datetime.now(timezone.utc)
    if last_update.tzinfo is None:
        last_update = last_update.replace(tzinfo=timezone.utc)
    return now - last_update <= LIVE_WINDOW


def distinct_batches(timestamps) -> int:
    """How many separate vote batches a contest has received: the distinct moments at which a counted-votes row was recorded (the writer skips rows identical to the one it already
    holds, so each moment is a genuine change in the count)."""
    return len({t for t in timestamps if t is not None})


def usable_fraction(pct_reporting: float | None, counted_votes: int | None, expected_votes_left: int | None = None, basis: str | None = None) -> float | None:
    """The share of the expected vote that is in, for the label, when the source's own reporting figure cannot be trusted. A reporting figure is NOT usable when it is missing, reads 0 while
    votes are counted (the source simply does not give one), is out of range, or counts counties-with-any-votes (reaches 100% minutes after polls close). The app's own expected-votes-left
    estimate (a sourced historical-turnout baseline) then gives counted / (counted + left). Used ONLY to choose between "Too Early" and "Too Close"; it never feeds a call, which keeps
    using the source's real figure. None when neither is available (the label then stays "Too Early": never a guessed share)."""
    counted = counted_votes or 0
    if pct_reporting is not None and 0 < pct_reporting <= 1 and basis not in {"counties_reporting", "source_progress"}:
        return pct_reporting
    if pct_reporting is not None and pct_reporting == 0 and counted <= 0:
        return 0.0
    if counted > 0 and expected_votes_left is not None and expected_votes_left >= 0:
        return counted / (counted + expected_votes_left)
    return None


def characterize(
    *,
    live: bool,
    called: bool,
    is_final: bool = False,
    counted_votes: int | None,
    fraction_counted: float | None,
    batches: int | None = None,
    contenders: int = 2,
) -> Characterization | None:
    """None when nothing should be labelled (see the module docstring); otherwise TOO_EARLY or TOO_CLOSE.

    `fraction_counted` is the share of the expected vote that is in (0..1) on whatever basis the source reports (precincts, sections, votes against an expected total); None means the
    source gives none, which is not enough data. `batches` is the number of distinct vote batches received; None means the app has no batch history for this contest, and then only the
    counted share is judged (so a source without history is never held at "too early" by a figure nobody has)."""
    if not live or called or is_final or contenders < 2:
        return None
    if not counted_votes or counted_votes <= 0:
        return None
    if fraction_counted is None or fraction_counted < MIN_FRACTION_COUNTED:
        return Characterization(TOO_EARLY, ("too little of the expected vote is counted to judge how the rest will break",))
    if batches is not None and batches < MIN_BATCHES and fraction_counted < PLENTIFUL_FRACTION_COUNTED:
        return Characterization(TOO_EARLY, (f"only {batches} batch(es) of votes so far; at least {MIN_BATCHES} are needed to see how the vote is breaking",))
    return Characterization(TOO_CLOSE, ("plenty of the vote is in, but the lead is not yet larger than the votes still to come could close",))
