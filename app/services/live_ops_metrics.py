"""In-process election-night operations metrics for the live results
pipeline -- the data behind the internal /api/ops/live-status page (see
improvements.txt's "2026 MIDTERMS (NOV 3) - 50-STATE LIVE RESULTS PLAN",
section 9). Plain per-state counters/timestamps updated by live_updater as
it polls, never persisted: this is a dashboard for whoever is watching the
server on election night, not election data, so a restart simply starts
the counters over.

Everything here is keyed by the race's own real state (Office.state_fips)
so one state's source going dark, or one source quietly rewinding a vote
count, shows up as THAT state's problem rather than a global counter.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class StateOpsMetrics:
    last_fetch_at: datetime | None = None  # last time any provider was asked about a race in this state
    last_data_at: datetime | None = None  # last time a provider returned real records for this state
    last_change_at: datetime | None = None  # last time those records actually changed something stored
    fetch_errors: int = 0  # provider exceptions (see live_updater._fetch_one) since process start
    last_error: str | None = None
    unmatched_candidates: dict[str, int] = field(default_factory=dict)  # provider name -> times seen
    vote_regressions: list[dict] = field(default_factory=list)  # see record_vote_regression (bounded)
    races_polled: int = 0


_VOTE_REGRESSION_LOG_LIMIT = 50

_lock = threading.Lock()
_by_state: dict[str, StateOpsMetrics] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _state(state_fips: str) -> StateOpsMetrics:
    metrics = _by_state.get(state_fips)
    if metrics is None:
        metrics = StateOpsMetrics()
        _by_state[state_fips] = metrics
    return metrics


def record_fetch(state_fips: str, got_data: bool) -> None:
    with _lock:
        m = _state(state_fips)
        m.last_fetch_at = _now()
        m.races_polled += 1
        if got_data:
            m.last_data_at = m.last_fetch_at


def record_fetch_error(state_fips: str, error: str) -> None:
    with _lock:
        m = _state(state_fips)
        m.last_fetch_at = _now()
        m.fetch_errors += 1
        m.last_error = error[:300]


def record_change(state_fips: str) -> None:
    with _lock:
        _state(state_fips).last_change_at = _now()


def record_unmatched_candidate(state_fips: str, provider_candidate_name: str) -> None:
    with _lock:
        m = _state(state_fips)
        m.unmatched_candidates[provider_candidate_name] = m.unmatched_candidates.get(provider_candidate_name, 0) + 1


def record_vote_regression(
    state_fips: str, race_id: int, candidate_name: str, county_fips: str | None, prior_votes: int, new_votes: int
) -> None:
    """A real vote count that went DOWN between two consecutive provider
    reads (see improvements.txt plan section 5e). Real corrections do
    happen (a county re-tabulates, a batch is pulled back), so this is
    recorded and surfaced, never silently accepted or silently dropped."""
    with _lock:
        m = _state(state_fips)
        m.vote_regressions.append({
            "at": _now().isoformat(),
            "race_id": race_id,
            "candidate": candidate_name,
            "county_fips": county_fips,
            "prior_votes": prior_votes,
            "new_votes": new_votes,
        })
        if len(m.vote_regressions) > _VOTE_REGRESSION_LOG_LIMIT:
            del m.vote_regressions[: len(m.vote_regressions) - _VOTE_REGRESSION_LOG_LIMIT]


def snapshot() -> dict[str, dict]:
    """JSON-ready copy of every state's metrics (keyed by state fips)."""
    with _lock:
        out = {}
        for fips, m in _by_state.items():
            out[fips] = {
                "last_fetch_at": m.last_fetch_at.isoformat() if m.last_fetch_at else None,
                "last_data_at": m.last_data_at.isoformat() if m.last_data_at else None,
                "last_change_at": m.last_change_at.isoformat() if m.last_change_at else None,
                "fetch_errors": m.fetch_errors,
                "last_error": m.last_error,
                "races_polled": m.races_polled,
                "unmatched_candidates": dict(m.unmatched_candidates),
                "vote_regressions": list(m.vote_regressions),
            }
        return out


def reset() -> None:
    """Tests only."""
    with _lock:
        _by_state.clear()
