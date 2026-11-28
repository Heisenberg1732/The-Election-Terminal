"""Calling a contest for Brazil and Israel from official counts: remaining-vote bounds, comeback arithmetic, vote-batch trajectories and one auditable decision.

Order of evidence, as the plan lays it out:
  1. real successive vote batches (a trajectory)            -> SHADOW ONLY until calibrated on held-out replays, so it never produces a call by itself;
  2. the remaining vote and the comebacks still possible    -> a HARD upper bound (an official inventory of who could still vote) can PROJECT a winner with its true basis;
  3. the authority's own status                             -> OFFICIAL_RESULT, shown at its exact official stage.
News counts and calls (news_evidence.py) corroborate or block; they never replace missing vote data and are not required for an official or hard-bound call.

Pure functions only: nothing here fetches, reads a clock for a decision, or touches a database, so every decision replays exactly from stored evidence. No U.S. Democrat/Republican
lean, 0.5% floor or 50%-reporting threshold is used, and none of it is the U.S. ratio formula.

Basics used throughout (D = the counted lead, R = valid votes still to come):
  * hard bound: with a complete upper bound R_max the trailer cannot catch the leader when D > R_max. D == R_max still allows a tie, so the test is strict;
  * with an estimated R > 0 the trailer needs MORE than (1 + D/R) / 2 of the remaining votes (two candidates). D = 10,000 and R = 50,000 -> more than 60%;
  * an outright majority of valid votes for A is guaranteed when A > (V + R_max) / 2, V being the counted valid votes (so R_max extra votes all for the others still leave A ahead);
  * advancing to a runoff (top N) needs each candidate to beat every outsider by more than R_max.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

MODEL_VERSION = "country-calls/1"

# call states and bases (kept separate from the authority's counting/totalisation stage and from isFinal)
UNCALLED, REVIEW_PENDING, PROJECTED, OFFICIAL_RESULT, RETRACTED = "UNCALLED", "REVIEW_PENDING", "PROJECTED", "OFFICIAL_RESULT", "RETRACTED"
BASIS_OFFICIAL, BASIS_HARD_BOUND, BASIS_TRAJECTORY, BASIS_EXTERNAL, BASIS_NONE = "OFFICIAL_RESULT", "HARD_BOUND", "TRAJECTORY_MODEL", "EXTERNAL_CALL_CONSENSUS", "NONE"
BASIS_PROJECTION = "STATISTICAL_PROJECTION"       # the decision-desk model of app/services/vote_projection.py (per-unit remaining vote, regional pooling, 99.5% probability)


# ---- remaining votes ------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RemainingVotes:
    """What is still to come, kept as three different things. `hard_upper_bound` is only set when it is defensible and complete; None means the hard-bound path is unavailable."""
    estimate: int | None
    low: int | None
    high: int | None
    hard_upper_bound: int | None
    source: str
    scope: str
    assumptions: tuple[str, ...] = ()


def remaining_from_brazil_inventory(registered_not_totalized: int, registered_totalized: int, turnout: int, scope: str = "br") -> RemainingVotes:
    """Brazil: TSE publishes how many registered voters sit in sections NOT yet totalised (e.esnt). Nobody in them can cast more than one valid vote, so that figure is a complete upper
    bound on the valid votes still to come from totalised-later sections, under the declared scope (counted-so-far totals; later judicial annulments and recounts are corrections, not
    new votes). The estimate and range use the turnout actually observed in the totalised sections (turnout / registered there), widened by +/-10 points -- an estimate, not a bound."""
    rate = (turnout / registered_totalized) if registered_totalized else None
    estimate = round(registered_not_totalized * rate) if rate is not None else None
    low = round(registered_not_totalized * max(0.0, rate - 0.10)) if rate is not None else None
    high = round(registered_not_totalized * min(1.0, rate + 0.10)) if rate is not None else None
    return RemainingVotes(
        estimate=estimate, low=low, high=high, hard_upper_bound=registered_not_totalized, source="TSE e.esnt (registered voters in sections not yet totalised)", scope=scope,
        assumptions=("every registered voter in a not-yet-totalised section could still cast one valid vote (a bound, not a forecast)",
                     "scope: counted-so-far totals; later annulments, recounts and judicial revisions are corrections, not remaining votes"),
    )


def remaining_from_israel_electorate(eligible: int | None, ballots_counted: int | None, scope: str = "national") -> RemainingVotes:
    """Israel: ballots still to come cannot exceed eligible voters minus ballots already counted (valid + invalid). Only valid when both national figures are official and complete for
    the scope; with either missing there is no bound, and the caller must not substitute one. (Double-envelope/special ballots are inside the eligible figure but are counted late, so
    they are part of this remainder, not an extra pool.)"""
    if eligible is None or ballots_counted is None or ballots_counted > eligible:
        return RemainingVotes(None, None, None, None, "CEC electorate and ballots counted", scope, ("official eligible-voter and counted-ballot totals are needed for a bound",))
    return RemainingVotes(None, None, None, eligible - ballots_counted, "CEC eligible voters minus ballots counted", scope,
                          ("every eligible voter who has not yet been counted could still cast one valid ballot",))


# ---- arithmetic -----------------------------------------------------------------------------------------------------------------------------------------------------
def comeback_share(lead: int, remaining: int) -> float | None:
    """The share of the remaining votes (two candidates) the trailer needs to take the lead: (1 + D/R) / 2. None when nothing remains (no comeback is possible) or the lead is
    not positive."""
    if remaining <= 0 or lead <= 0:
        return None
    return (1 + lead / remaining) / 2


def hard_bound_clinched(lead: int, remaining_hard_upper_bound: int | None) -> bool:
    """True only with a defensible complete bound and a lead strictly larger than it. D == R_max is a possible tie, so it does not clinch."""
    return remaining_hard_upper_bound is not None and lead > remaining_hard_upper_bound


def majority_guaranteed(candidate_votes: int, counted_valid: int, remaining_hard_upper_bound: int | None) -> bool:
    """An outright majority of the FINAL valid votes: candidate > (counted valid + R_max) / 2, strictly. 2*A > V + R_max avoids fractions."""
    return remaining_hard_upper_bound is not None and 2 * candidate_votes > counted_valid + remaining_hard_upper_bound


def advancement_guaranteed(votes: Sequence[int], places: int, remaining_hard_upper_bound: int | None) -> list[int]:
    """Indices (into `votes`) of candidates guaranteed to finish in the top `places`: each must beat EVERY candidate outside the current top by more than R_max (an outsider could take
    all the remaining votes). Ties at the cutoff and an unknown bound guarantee nobody."""
    if remaining_hard_upper_bound is None or places <= 0:
        return []
    if len(votes) <= places:                                              # fewer candidates than places: everyone is in
        return list(range(len(votes)))
    order = sorted(range(len(votes)), key=lambda i: votes[i], reverse=True)
    top, outside = order[:places], order[places:]
    best_outsider = max(votes[i] for i in outside)
    return [i for i in top if votes[i] > best_outsider + remaining_hard_upper_bound]


def largest_list_clinched(votes_by_list: dict[str, int], remaining_hard_upper_bound: int | None) -> str | None:
    """Israel: the list whose counted votes exceed the runner-up's by more than the largest possible remainder -- the largest list by counted FINAL votes. Not a seat count and not a
    statement about a government. None when there is no bound, a tie for first, or the margin is within the bound."""
    if remaining_hard_upper_bound is None or len(votes_by_list) < 2:
        return None
    ordered = sorted(votes_by_list.items(), key=lambda kv: kv[1], reverse=True)
    return ordered[0][0] if ordered[0][1] > ordered[1][1] + remaining_hard_upper_bound else None


# ---- vote batches ---------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Snapshot:
    """One validated cumulative count of one scope at one source generation."""
    scope: str
    generation_id: str
    content_hash: str
    published_at: str | None             # the authority's own time (ISO, aware) -- None when it did not publish one
    fetched_at: str
    votes: dict[str, int]                # candidate/list id -> cumulative counted votes
    valid_votes: int
    units_counted: int                   # e.g. sections totalised


@dataclass(frozen=True)
class Batch:
    scope: str
    from_generation: str
    to_generation: str
    published_at: str | None
    new_votes: dict[str, int]
    new_valid: int
    new_units: int


@dataclass
class BatchHistory:
    """Bounded, replayable cumulative snapshots of ONE scope and the batches derived from them. Identical payloads (same generation id or content hash) add nothing; a snapshot where
    any total went DOWN is a correction: it is recorded, the trend window is rebased (earlier batches are dropped from the trajectory), and no negative batch is invented."""
    scope: str
    max_snapshots: int = 200
    snapshots: list[Snapshot] = field(default_factory=list)
    batches: list[Batch] = field(default_factory=list)
    corrections: list[dict] = field(default_factory=list)

    def add(self, snap: Snapshot) -> str:
        """Returns "duplicate", "first", "batch", "unchanged" or "correction"."""
        if snap.scope != self.scope:
            raise ValueError(f"snapshot of {snap.scope!r} added to the history of {self.scope!r}")
        if any(s.content_hash == snap.content_hash or s.generation_id == snap.generation_id for s in self.snapshots):
            return "duplicate"
        outcome = "first"
        if self.snapshots:
            prev = self.snapshots[-1]
            keys = set(prev.votes) | set(snap.votes)
            deltas = {k: snap.votes.get(k, 0) - prev.votes.get(k, 0) for k in keys}
            if any(d < 0 for d in deltas.values()) or snap.valid_votes < prev.valid_votes:
                self.corrections.append({"at": snap.fetched_at, "from_generation": prev.generation_id, "to_generation": snap.generation_id, "deltas": deltas})
                self.batches.clear()                                       # rebase: the old trend is not comparable with the corrected totals
                outcome = "correction"
            elif snap.valid_votes == prev.valid_votes and not any(deltas.values()):
                outcome = "unchanged"                                      # a new file with the same counts is not a vote batch
            else:
                self.batches.append(Batch(snap.scope, prev.generation_id, snap.generation_id, snap.published_at, {k: v for k, v in deltas.items() if v},
                                          snap.valid_votes - prev.valid_votes, snap.units_counted - prev.units_counted))
                outcome = "batch"
        self.snapshots.append(snap)
        del self.snapshots[:-self.max_snapshots]
        return outcome

    def to_json(self) -> dict:
        return {"scope": self.scope, "snapshots": [asdict(s) for s in self.snapshots], "batches": [asdict(b) for b in self.batches], "corrections": self.corrections}

    @classmethod
    def from_json(cls, data: dict) -> "BatchHistory":
        history = cls(scope=data["scope"])
        history.snapshots = [Snapshot(**s) for s in data.get("snapshots", [])]
        history.batches = [Batch(**b) for b in data.get("batches", [])]
        history.corrections = list(data.get("corrections", []))
        return history


@dataclass(frozen=True)
class TrajectoryAssessment:
    status: str                          # insufficient | unstable | consistent
    reasons: tuple[str, ...]
    generations: int                     # genuinely changed generations observed since the last correction
    trailer_share_recent: float | None   # volume-weighted trailer share of the most recent batches
    trailer_share_overall: float | None
    worst_batch_share: float | None      # highest trailer share among batches with meaningful volume
    required_share: float | None
    unobserved: tuple[str, ...]
    mode: str = "shadow"


def assess_trajectory(history: BatchHistory, leader: str, trailer: str, lead: int, remaining: RemainingVotes, *, min_generations: int = 3, recent: int = 3,
                      min_batch_votes: int = 50_000, strata_observed: bool = False) -> TrajectoryAssessment:
    """Shadow assessment of a two-candidate count. Volume-weighted (a tiny batch does not weigh like a huge one); `required_share` is the trailer's needed share of the remaining votes
    at the ESTIMATED remainder. It never authorises a call: three matching batches alone prove nothing, and with only national totals the remaining geographic strata are unobserved
    (an adversarial unknown, never assumed to look like the average). Thresholds are configurable defaults to be calibrated on held-out replays."""
    batches = [b for b in history.batches if b.new_valid > 0]
    reasons: list[str] = []
    unobserved: list[str] = []
    if len(batches) < min_generations:
        reasons.append(f"only {len(batches)} genuinely changed generation(s); need {min_generations}")

    def share(sel: Iterable[Batch]) -> float | None:
        sel = list(sel)
        total = sum(b.new_valid for b in sel)
        return sum(b.new_votes.get(trailer, 0) for b in sel) / total if total else None

    recent_share, overall_share = share(batches[-recent:]), share(batches)
    meaningful = [b for b in batches if b.new_valid >= min_batch_votes]
    worst = max((b.new_votes.get(trailer, 0) / b.new_valid for b in meaningful), default=None)
    required = comeback_share(lead, remaining.estimate) if remaining.estimate else None
    if not strata_observed:
        unobserved.append("remaining geographic/ballot strata (national totals only)")
        reasons.append("national totals cannot show which strata are still outstanding")
    if remaining.estimate is None:
        reasons.append("no remaining-vote estimate")
    if required is None:
        reasons.append("no required comeback share (nothing remains or no lead)")
    status = "insufficient"
    if not reasons and recent_share is not None and worst is not None and required is not None:
        status = "consistent" if worst < required - 0.05 and recent_share < required - 0.05 else "unstable"
    elif len(batches) >= min_generations and recent_share is not None and required is not None and worst is not None and (worst >= required - 0.05):
        status = "unstable"
        reasons.append("a recent batch came close to the share the trailer needs")
    return TrajectoryAssessment(status, tuple(reasons), len(batches), recent_share, overall_share, worst, required, tuple(unobserved))


# ---- decision -------------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class CallRecord:
    call_id: str
    country: str
    contest: str
    target: str                          # e.g. "winner", "advance", "outright_majority", "largest_list"
    candidate: str | None
    state: str
    basis: str
    decided_at: str
    evidence_generations: tuple[str, ...]
    counted_lead: int | None
    remaining: dict | None               # RemainingVotes as a dict
    required_comeback_share: float | None
    trajectory: dict | None
    news: dict | None
    official_stage: str | None           # the authority's own counting stage, kept separate from the call state
    reasons: tuple[str, ...]
    model_version: str = MODEL_VERSION
    history: tuple[dict, ...] = ()       # earlier states of this call (retractions included), never erased
    projection: dict | None = None       # the statistical projection behind (or against) the call, kept for audit and for the next cycle's hysteresis

    def to_json(self) -> dict:
        data = asdict(self)
        data["evidence_generations"] = list(self.evidence_generations)
        data["reasons"] = list(self.reasons)
        data["history"] = list(self.history)
        return data


def decide(*, call_id: str, country: str, contest: str, target: str, now: str, generations: Sequence[str], official_stage: str | None, official_candidate: str | None,
           hard_candidate: str | None, lead: int | None, remaining: RemainingVotes | None, trajectory: TrajectoryAssessment | None = None, news: dict | None = None,
           previous: dict | None = None, reasons: Sequence[str] = (), projection: dict | None = None) -> CallRecord:
    """The one reducer. OFFICIAL_RESULT when the authority has published the outcome; PROJECTED (basis HARD_BOUND) when a complete upper bound is beaten by the counted lead; otherwise
    UNCALLED. A model trajectory is attached for audit but never changes the state. A previously PROJECTED call whose support is gone becomes RETRACTED (with the reason), never silently
    switched to another winner or kept forever; earlier states stay in `history`."""
    why = list(reasons)
    state, basis, candidate = UNCALLED, BASIS_NONE, None
    if official_candidate is not None:
        state, basis, candidate = OFFICIAL_RESULT, BASIS_OFFICIAL, official_candidate
        why.append(f"official: {official_stage}")
    elif hard_candidate is not None:
        state, basis, candidate = PROJECTED, BASIS_HARD_BOUND, hard_candidate
        why.append("counted lead exceeds the largest possible remaining vote")
    elif projection is not None and projection.get("state") == "PROJECTED":
        state, basis, candidate = PROJECTED, BASIS_PROJECTION, projection.get("candidateName") or projection.get("candidate")
        why.append(f"statistical projection: {projection.get('winProbability', 0) * 100:.2f}% probability, from the remaining vote in each unit and how it has been breaking")
    else:
        if remaining is not None and remaining.hard_upper_bound is None:
            why.append("no complete upper bound on the remaining vote: hard-bound path unavailable")
        if trajectory is not None and trajectory.status == "consistent":
            why.append("trajectory consistent but shadow-only: no modeled call")
    if state == PROJECTED and news and news.get("contradicting_desks"):
        state = REVIEW_PENDING                                           # a fresh explicit call for someone else: hold the projection for review, do not flip or ignore it
        why.append("a fresh external call contradicts this projection")
    history: list[dict] = list((previous or {}).get("history", []))
    if previous:
        prev_state, prev_candidate = previous.get("state"), previous.get("candidate")
        if prev_state in (PROJECTED,) and state == UNCALLED:
            state, basis, candidate = RETRACTED, BASIS_NONE, prev_candidate
            why.append(f"projection of {prev_candidate} withdrawn: its support is gone")
        if prev_state != state or prev_candidate != candidate:
            history.append({"state": prev_state, "candidate": prev_candidate, "basis": previous.get("basis"), "decided_at": previous.get("decided_at"), "reasons": previous.get("reasons", [])})
    return CallRecord(
        call_id=call_id, country=country, contest=contest, target=target, candidate=candidate, state=state, basis=basis, decided_at=now, evidence_generations=tuple(generations),
        counted_lead=lead, remaining=asdict(remaining) if remaining else None, required_comeback_share=(trajectory.required_share if trajectory else None),
        trajectory=asdict(trajectory) if trajectory else None, news=news, official_stage=official_stage, reasons=tuple(why), history=tuple(history), projection=projection,
    )


def call_digest(record: CallRecord) -> str:
    """A stable fingerprint of what a call SAYS (not when it was evaluated) -- used so an unchanged decision rewrites nothing."""
    core = {k: v for k, v in record.to_json().items() if k not in ("decided_at", "history")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode("utf-8")).hexdigest()


# ---- ledger ---------------------------------------------------------------------------------------------------------------------------------------------------------
def load_ledger(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_ledger(path: Path, ledger: dict) -> None:
    from ingestion.atomic_write import atomic_write_json

    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, ledger)
