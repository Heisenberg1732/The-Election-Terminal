"""Builds app/static/data/brazil_election_results.json -- the real,
TSE-cited national first-round President results for Brazil's 2026
general election (confirmed real election day: 4 October 2026), same
"static/data/*.json, fetched directly by the frontend" convention
Sweden/Russia/Morocco already use (see ingestion/build_morocco_election_
results.py's own module docstring for the full convention this mirrors).

Real source: English Wikipedia's "2026 Brazilian general election"
article, which maintains a real, TSE-cited {{Election results}}
template under its own "=== President ===" heading -- see
app/services/brazil_client.py's own module docstring for why this is
used instead of TSE's own live results-JSON API (that API's own
election codes are confirmed real, but its results-FILE path 404s
site-wide as of this writing, not just for 2026).

Scope: national, real per-state, AND real overseas-vote results.
Confirmed live 2026-10-05: the same Wikipedia article grew a real
"===First round results by federative unit===" wikitable since this
module was first built (when only a non-machine-readable PNG map image
existed) -- see app/services/brazil_client.py's own parse_state_results
docstring for the real table's own structure. Joined here to
brazil_states.geojson's own real `sigla` codes via STATE_NAME_TO_SIGLA
(27 explicit real entries, never a fuzzy/guessed match) so map_app.js's
own renderBrazilStates can shade each state by its own real leading
candidate rather than staying flat/neutral. That same table's own real
"Abroad" row (Brazilians living overseas) is excluded from the per-state
join (it isn't a real state) but parsed separately -- see
build_overseas_results/parse_abroad_result -- into this file's own real
`overseas` block, backing the real overseas-vote map inset
(renderBrazilOverseasInset in map_app.js), same role Peru's own
PERU_OVERSEAS_PROPS/renderPeruOverseasInset already play.

Vote share per candidate (national AND per-state) is computed as votes
/ (sum of all real candidate votes) -- a real, complete sum (all 12
real candidates Wikipedia's own table/template lists, no hidden
"others" bucket), per this app's own Tier 2 "provably-complete-sum"
rule (see improvements.txt's Tree Map weight-tier policy for the same
rule applied elsewhere) -- never inferred from a percentage, never
substituting electorate/turnout for an actual vote count.

Since 2026-10-25 the production builder (build_and_write_all, bottom of this file) reads TSE's own unified result files for both rounds -- national, the 27 units and the overseas
vote -- see app/services/tse_results.py. The Wikipedia path above is kept only as build_and_write_all_wikipedia, a labelled fallback for the first round.

Usage:
  python -m ingestion.build_brazil_results
"""
from __future__ import annotations

import json
from pathlib import Path

import requests

from app.services import brazil_client as client
from app.services.race_calling_service import is_majority_clinched, top_n_clinched_indices
from ingestion.atomic_write import atomic_write_json
import hashlib
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from app.services import call_characterization as characterization
from app.services import country_calls as calls
from app.services import country_sources, news_evidence
from app.services import tse_results as tse
from app.services import vote_projection
from app.services.tse_fetch import TseFetcher

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
ELECTION_DATE = "2026-10-04"

# Real state-table display name -> real brazil_states.geojson `sigla`
# code -- all 27 real states/Federal District explicit, confirmed
# against that file's own real property list directly (never a fuzzy/
# accent-insensitive match, which risks silently mis-joining a real
# state to the wrong polygon). "Abroad" (overseas/diaspora votes) is
# deliberately NOT here -- it isn't a real state, see brazil_client.
# parse_state_results' own _NON_STATE_ROW_LABELS.
STATE_NAME_TO_SIGLA: dict[str, str] = {
    "Acre": "AC", "Alagoas": "AL", "Amapá": "AP", "Amazonas": "AM",
    "Bahia": "BA", "Ceará": "CE", "Espírito Santo": "ES",
    "Federal District": "DF", "Goiás": "GO", "Maranhão": "MA",
    "Mato Grosso": "MT", "Mato Grosso do Sul": "MS",
    "Minas Gerais": "MG", "Pará": "PA", "Paraíba": "PB",
    "Paraná": "PR", "Pernambuco": "PE", "Piauí": "PI",
    "Rio de Janeiro": "RJ", "Rio Grande do Norte": "RN",
    "Rio Grande do Sul": "RS", "Rondônia": "RO", "Roraima": "RR",
    "Santa Catarina": "SC", "São Paulo": "SP", "Sergipe": "SE",
    "Tocantins": "TO",
}


def build_results_json(result: client.BrazilWikipediaResult) -> dict:
    total_valid_votes = sum(c.votes for c in result.candidates)
    ranked = sorted(result.candidates, key=lambda c: c.votes, reverse=True)
    votes_by_candidate = [c.votes for c in ranked]
    # None (not a fabricated number) when the source itself no longer
    # publishes a real reporting percentage -- is_majority_clinched/
    # top_n_clinched_indices below already treat a None pct_reporting as
    # "not enough real signal to call anything" and correctly return
    # False/[] rather than needing a guessed fallback here.
    pct_reporting_fraction = result.reporting_pct / 100 if result.reporting_pct is not None else None

    # Same real-arithmetic, non-predictive "mathematically impossible to
    # miss" check race_calling_service.py already uses for US races --
    # a majority (>50% of valid votes) wins outright under Brazil's own
    # real electoral law, otherwise the top two (if BOTH individually
    # guaranteed a top-two finish, i.e. nobody currently in 3rd+ could
    # catch them even winning every realistically outstanding vote)
    # advance to the real October 25 runoff. Ported here rather than
    # computed in map_app.js because this app's own established
    # convention is that race-calling math happens once, at the data
    # layer, and ships as plain flags for the frontend to render (see
    # routes_map.py's call_state/candidateBadges split) -- never
    # recomputed client-side.
    majority_clinched = is_majority_clinched(votes_by_candidate, pct_reporting_fraction)
    runoff_clinched_indices = (
        set() if majority_clinched
        else set(top_n_clinched_indices(votes_by_candidate, pct_reporting_fraction, 2))
    )

    candidates = [
        {
            "party": c.party,
            "name": c.name,
            "runningMate": c.running_mate,
            "votes": c.votes,
            "votePct": round(c.votes / total_valid_votes * 100, 2) if total_valid_votes else None,
            "projectedWinner": majority_clinched and i == 0,
            "projectedRunoff": i in runoff_clinched_indices,
        }
        for i, c in enumerate(ranked)
    ]
    return {
        "round": 1,
        "electionDate": ELECTION_DATE,
        "reportingPct": result.reporting_pct,
        "sourceUrl": result.source_url,
        "totalValidVotes": total_valid_votes,
        "invalidVotes": result.invalid_votes,
        "blankVotes": result.blank_votes,
        "electorate": result.electorate,
        "candidates": candidates,
    }


def build_state_results(
    state_rows: dict[str, list[client.BrazilStateColumnResult]],
    national_full_names: list[str],
) -> dict:
    """Real per-state results, keyed by each real state's own `sigla`
    code (joining cleanly onto brazil_states.geojson's own real
    per-feature `sigla` property). Raises if a real state-table row
    can't be matched to a real sigla code or a real column label can't
    be resolved to one of the national template's own real candidate
    names -- never silently drops or guesses either."""
    states_out: dict[str, dict] = {}
    for state_name, columns in state_rows.items():
        sigla = STATE_NAME_TO_SIGLA.get(state_name)
        if sigla is None:
            raise RuntimeError(
                f"Real state-table row {state_name!r} has no entry in "
                f"STATE_NAME_TO_SIGLA -- add it explicitly, never guess a sigla code"
            )
        total_state_votes = sum(c.votes for c in columns)
        candidates = []
        for col in columns:
            full_name = client.match_candidate(col.column_label, national_full_names)
            if full_name is None:
                raise RuntimeError(
                    f"Could not match real state-table column {col.column_label!r} "
                    f"({state_name}) to a known national candidate -- never guess"
                )
            candidates.append({
                "name": full_name,
                "votes": col.votes,
                "votePct": round(col.votes / total_state_votes * 100, 2) if total_state_votes else None,
            })
        candidates.sort(key=lambda c: c["votes"], reverse=True)
        leader = candidates[0] if candidates else None
        runner_up = candidates[1] if len(candidates) > 1 else None
        # Real margin (leader's real vote-pct minus the real runner-up's),
        # not a modeled/estimated number -- same real "margin shading"
        # convention used elsewhere in this app (see MARGIN_TINT_RGB's own
        # comment in map_app.js). Computed only when BOTH real shares are
        # numeric -- a real zero-vote state (every candidate's votePct is
        # None, see the total_state_votes guard above) must never crash
        # this subtraction on two Nones (confirmed-live risk: that
        # exception would propagate up and, before this fix, wipe every
        # OTHER already-parsed state's data too via the all-or-nothing
        # except handler in build_and_write_all).
        margin = None
        if leader is not None and runner_up is not None and leader["votePct"] is not None and runner_up["votePct"] is not None:
            margin = round(leader["votePct"] - runner_up["votePct"], 2)
        states_out[sigla] = {
            "candidates": candidates,
            "leadingCandidate": leader["name"] if leader and leader["votePct"] is not None else None,
            "leadingVotePct": leader["votePct"] if leader else None,
            "margin": margin,
        }
    return states_out


def build_overseas_results(columns: list[client.BrazilStateColumnResult], national_full_names: list[str]) -> dict:
    """Real Brazilians-abroad result, same real per-candidate shape as one
    real state's own entry in build_state_results (leader/runner-up
    margin included) -- backs this app's own Brazil overseas-vote map
    inset (renderBrazilOverseasInset in map_app.js), same role
    PERU_OVERSEAS_PROPS/renderPeruOverseasInset already play for Peru.
    Raises if a real column label can't be matched to a known national
    candidate -- never silently drops or guesses one."""
    total_votes = sum(c.votes for c in columns)
    candidates = []
    for col in columns:
        full_name = client.match_candidate(col.column_label, national_full_names)
        if full_name is None:
            raise RuntimeError(
                f"Could not match real Abroad-row column {col.column_label!r} "
                f"to a known national candidate -- never guess"
            )
        candidates.append({
            "name": full_name,
            "votes": col.votes,
            "votePct": round(col.votes / total_votes * 100, 2) if total_votes else None,
        })
    candidates.sort(key=lambda c: c["votes"], reverse=True)
    leader = candidates[0] if candidates else None
    runner_up = candidates[1] if len(candidates) > 1 else None
    margin = None
    if leader is not None and runner_up is not None and leader["votePct"] is not None and runner_up["votePct"] is not None:
        margin = round(leader["votePct"] - runner_up["votePct"], 2)
    return {
        "candidates": candidates,
        "leadingCandidate": leader["name"] if leader and leader["votePct"] is not None else None,
        "leadingVotePct": leader["votePct"] if leader else None,
        "margin": margin,
    }


def _load_last_good_overseas(out_path: Path, expected_round: int, expected_election_date: str) -> tuple[dict | None, bool]:
    """Same real reuse-only-when-compatible rule as _load_last_good_states,
    applied to the real `overseas` block instead -- never silently carried
    over into a different real round/date, and distinguishes "no prior
    data at all" (reused=False, overseas=None) from a genuine prior
    result."""
    if not out_path.exists():
        return None, False
    try:
        with open(out_path, encoding="utf-8") as f:
            existing = json.load(f)
    except Exception:
        return None, False
    if existing.get("round") != expected_round or existing.get("electionDate") != expected_election_date:
        return None, False
    return existing.get("overseas"), "overseas" in existing


def _load_last_good_states(out_path: Path, expected_round: int, expected_election_date: str) -> tuple[dict, bool]:
    """Real previously-written per-state data, reused ONLY when it's
    genuinely for the same real round/election date as what's being
    written now -- a stale round-1 state snapshot must never get
    silently combined with a newer round-2 national result (part of the
    same real concern as brazil_client's own round-awareness gap; the
    full real round-2 source format isn't known yet, so this is the
    bounded, testable part of that fixable now). Returns (states,
    reused) -- reused=False (and states={}) when no compatible prior
    file exists, not when the current parse simply failed.
    """
    if not out_path.exists():
        return {}, False
    try:
        with open(out_path, encoding="utf-8") as f:
            existing = json.load(f)
    except Exception:
        return {}, False
    if existing.get("round") != expected_round or existing.get("electionDate") != expected_election_date:
        return {}, False
    return existing.get("states") or {}, True


def build_and_write_all_wikipedia() -> dict:
    """LEGACY first-round path (kept as a labelled fallback only; the production builder is build_and_write_all, which reads TSE's official files). Fetches English Wikipedia's current live "2026 Brazilian general
    election" page and (re)writes brazil_election_results.json. Raises
    rather than writing a guessed/empty file if the real template can't
    be found or parses with zero candidates."""
    with requests.Session() as http_client:
        wikitext = client.fetch_wikipedia_wikitext(http_client)
    result = client.parse_president_results(wikitext)
    if not result.candidates:
        raise RuntimeError(
            "Parsed zero real candidates from the President results template -- "
            "aborting rather than writing a real, empty-looking file silently"
        )

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    results_json = build_results_json(result)
    out_path = STATIC_DATA_DIR / "brazil_election_results.json"

    # Real per-state data lives in a SEPARATE real wikitable from the
    # national template above -- if it's temporarily missing/malformed
    # (an editor mid-edit, a real page restructure), that shouldn't
    # block the national refresh that just succeeded, AND it must not
    # blank out a real, already-published per-state snapshot just
    # because of a transient hiccup (confirmed-live risk: a single
    # unknown state/candidate label used to wipe every other already-
    # parsed state's data too, since the old code wrote states={}
    # unconditionally on any exception here). The prior real snapshot is
    # reused instead, explicitly marked stale, but ONLY when it's for
    # the same real round/date (see _load_last_good_states) -- never
    # silently carried over into a different real round. Falls back to
    # {} (map_app.js's own renderBrazilStates already treats that as
    # flat/neutral) only when no compatible prior data exists at all.
    national_full_names = [c.name for c in result.candidates]
    try:
        state_rows = client.parse_state_results(wikitext)
        results_json["states"] = build_state_results(state_rows, national_full_names)
        results_json["statesStale"] = False
    except Exception as exc:
        last_good_states, reused = _load_last_good_states(out_path, results_json["round"], results_json["electionDate"])
        if reused:
            print(f"WARNING: real per-state results parse failed ({exc!r}) -- retaining last-good per-state data, marked stale")
        else:
            print(f"WARNING: real per-state results parse failed ({exc!r}) -- no compatible prior snapshot, writing national results only")
        results_json["states"] = last_good_states
        results_json["statesStale"] = reused

    # Same real "a transient parse hiccup here must never block the
    # national refresh that just succeeded, nor silently blank out a
    # real, already-published snapshot" rule as the per-state block just
    # above, applied to the real Abroad/overseas row instead.
    try:
        overseas_columns = client.parse_abroad_result(wikitext)
        results_json["overseas"] = build_overseas_results(overseas_columns, national_full_names)
        results_json["overseasStale"] = False
    except Exception as exc:
        last_good_overseas, reused = _load_last_good_overseas(out_path, results_json["round"], results_json["electionDate"])
        if reused:
            print(f"WARNING: real overseas-vote parse failed ({exc!r}) -- retaining last-good overseas data, marked stale")
        else:
            print(f"WARNING: real overseas-vote parse failed ({exc!r}) -- no compatible prior snapshot, no overseas data written")
        results_json["overseas"] = last_good_overseas
        results_json["overseasStale"] = reused

    atomic_write_json(out_path, results_json)
    reporting_label = f"{result.reporting_pct}% reporting" if result.reporting_pct is not None else "reporting % no longer published"
    print(
        f"Wrote brazil_election_results.json "
        f"({len(result.candidates)} candidates, {reporting_label}, "
        f"{len(results_json['states'])} states, "
        f"overseas={'yes' if results_json.get('overseas') else 'no'})"
    )
    return results_json


# =====================================================================================================================================================================
# Official TSE builder (2026-10-25): both rounds from TSE's own unified files; Wikipedia is no longer a vote source.
# =====================================================================================================================================================================


ROOT = Path(__file__).resolve().parent.parent
ROSTER_PATH = ROOT / "ingestion" / "brazil_roster.json"
RESULTS_PATH = STATIC_DATA_DIR / "brazil_election_results.json"
STATE_DIR = ROOT / "data" / "country_calls"            # call ledger and vote-batch history: replay/rollback state, NOT served to browsers
FINAL_ROUND_RECHECK = timedelta(hours=6)               # a round already final from TSE is only re-verified (conditional requests) this often, for late corrections
VOLATILE_KEYS = {"fetchedAt", "checkedAt", "decidedAt", "decided_at"}
SOURCE = country_sources.BRAZIL
_LOCK = threading.Lock()                               # one producer at a time in this process
_FETCHER: TseFetcher | None = None
_PARSED: dict[tuple[int, str], tse.TseResult] = {}     # last validated result per (round, scope): reused when TSE answers 304


def _fetcher() -> TseFetcher:
    global _FETCHER
    if _FETCHER is None:
        _FETCHER = TseFetcher(max_requests_per_second=SOURCE.max_requests_per_second)
    return _FETCHER


def load_roster(path: Path = ROSTER_PATH) -> dict[str, dict]:
    """sqcand -> display name / English party / running mate. Identity is TSE's stable candidate id, never the name."""
    return json.loads(path.read_text(encoding="utf-8")).get("candidates", {})


def _utc(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _pct(votes: int, valid: int) -> float | None:
    return round(votes / valid * 100, 2) if valid else None


def candidate_label(c: tse.TseCandidate, roster: dict[str, dict]) -> tuple[str, str, str, bool]:
    """(display name, English party, running mate, in_roster). A candidate TSE lists that the roster does not know keeps TSE's own ballot name (title case), never a guessed match."""
    known = roster.get(c.source_id)
    if known:
        return known["name"], known["party"], known["runningMate"], True
    return c.ballot_name.title(), c.party, c.running_mate.title(), False


def unit_block(result: tse.TseResult, roster: dict[str, dict]) -> dict:
    """One state's (or the overseas) result in the shape the map already reads: candidates ranked by votes, leader, margin. A unit with no votes has no leader (never an arbitrary one)."""
    valid = result.votes.valid
    ranked = sorted(result.candidates, key=lambda c: c.votes, reverse=True)
    rows = [{"name": candidate_label(c, roster)[0], "votes": c.votes, "votePct": _pct(c.votes, valid)} for c in ranked]
    leader = rows[0] if rows and valid else None
    runner = rows[1] if len(rows) > 1 and valid else None
    margin = round(leader["votePct"] - runner["votePct"], 2) if leader and runner and leader["votePct"] is not None and runner["votePct"] is not None else None
    return {
        "candidates": rows, "leadingCandidate": leader["name"] if leader else None, "leadingVotePct": leader["votePct"] if leader else None, "margin": margin,
        "reportingPct": float(result.sections.pct_totalized), "stage": result.stage, "totalValidVotes": valid, "votesLeft": votes_left_estimate(result),
    }


def votes_left_estimate(result: tse.TseResult) -> int | None:
    """The map's "Votes Left" figure for one unit: the registered voters in sections TSE has not yet totalised, times the turnout seen in the sections it has (the same estimate the
    national remaining-vote range is built on, country_calls.remaining_from_brazil_inventory). An estimate, not a bound; 0 once TSE's own stage is final, and None when no section is
    totalised yet (no turnout to apply)."""
    if result.stage == "final":
        return 0
    return calls.remaining_from_brazil_inventory(result.electorate.registered_not_totalized, result.electorate.registered_totalized, result.electorate.turnout).estimate


# Brazil's five macro-regions (IBGE), the strata the projection pools each state's uncounted vote with.
BRAZIL_MACRO_REGION = {
    **dict.fromkeys(("AC", "AM", "AP", "PA", "RO", "RR", "TO"), "north"),
    **dict.fromkeys(("AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"), "northeast"),
    **dict.fromkeys(("DF", "GO", "MT", "MS"), "centre-west"),
    **dict.fromkeys(("ES", "MG", "RJ", "SP"), "southeast"),
    **dict.fromkeys(("PR", "RS", "SC"), "south"),
}


# ---- collection ---------------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass
class RoundCollection:
    round: int
    national: tse.TseResult | None = None
    units: dict[str, tse.TseResult] = field(default_factory=dict)     # UPPERCASE UF sigla -> result
    overseas: tse.TseResult | None = None
    errors: dict[str, str] = field(default_factory=dict)              # scope -> reason (a failed unit keeps its last good data, flagged stale)
    blocked: bool = False
    requests: int = 0


def collect_round(fetcher: TseFetcher, rs: country_sources.RoundSource) -> RoundCollection:
    """National first. If it is unpublished (404) or fails, nothing else is requested -- 28 more 404s is how a block starts. If it answered 304 (unchanged) every other scope is reused from the
    last validated result and no further request is made. Otherwise the 27 units and the overseas file are fetched, each validated on its own, a failure in one never touching the others."""
    out = RoundCollection(rs.round)
    year = rs.election_date.year
    before = fetcher.requests_made

    def get(scope: str) -> tse.TseResult | None:
        outcome = fetcher.fetch(tse.result_url(year, rs.election_code, scope, rs.office))
        if outcome.status == "blocked":
            out.blocked = True
        if outcome.status not in ("ok", "not_modified") or outcome.body is None:
            out.errors[scope] = f"{outcome.status}{(' ' + outcome.detail) if outcome.detail else ''}"
            return None
        try:
            parsed = tse.parse_unified(outcome.body, tse.TseExpectation(rs.election_code, rs.round, scope, rs.office))
        except tse.TseError as exc:
            out.errors[scope] = f"rejected: {exc}"
            return None
        _PARSED[(rs.round, scope)] = parsed
        return parsed

    not_modified_before = fetcher.not_modified
    out.national = get("br")
    unchanged = out.national is not None and fetcher.not_modified > not_modified_before
    if out.national is None:
        out.requests = fetcher.requests_made - before
        return out
    if out.national.stage == "not_started":                            # no votes anywhere yet: the 28 unit files would all be empty, so they are not requested
        out.requests = fetcher.requests_made - before
        return out
    scopes = (*tse.UF_CODES, tse.OVERSEAS_CODE)
    cached_all = unchanged and all((rs.round, s) in _PARSED for s in scopes)
    for scope in scopes:
        parsed = _PARSED[(rs.round, scope)] if cached_all else get(scope)
        if parsed is not None:
            if scope == tse.OVERSEAS_CODE:
                out.overseas = parsed
            else:
                out.units[scope.upper()] = parsed
        if out.blocked:
            break
    out.requests = fetcher.requests_made - before
    return out


# ---- calls ---------------------------------------------------------------------------------------------------------------------------------------------------------------
def _history(path: Path, scope: str) -> calls.BatchHistory:
    try:
        return calls.BatchHistory.from_json(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError):
        return calls.BatchHistory(scope=scope)


def _ledger_changed(path: Path, new: dict) -> bool:
    strip = lambda d: {k: {kk: vv for kk, vv in v.items() if kk != "decided_at"} for k, v in d.items()}  # noqa: E731
    return json.dumps(strip(calls.load_ledger(path)), sort_keys=True, default=str) != json.dumps(strip(new), sort_keys=True, default=str)


def evaluate_round_calls(national: tse.TseResult, rs: country_sources.RoundSource, roster: dict[str, dict], now: datetime, state_dir: Path, fetched_at: str,
                         units: dict[str, tse.TseResult] | None = None, overseas: tse.TseResult | None = None) -> tuple[list[dict], dict | None, dict | None]:
    """The round's calls from TSE's own counts: official stage first, then a hard bound from TSE's inventory of registered voters in sections not yet totalised. The vote-batch
    trajectory is recorded and assessed in SHADOW mode only. Returns (call records as dicts, remaining-votes dict, Too Early / Too Close label or None). Nothing is called before votes exist."""
    if national.stage == "not_started":
        return [], None, None
    state_dir.mkdir(parents=True, exist_ok=True)
    history_path = state_dir / f"brazil_r{rs.round}_history.json"
    history = _history(history_path, "br")
    snap = calls.Snapshot(scope="br", generation_id=national.generation_id, content_hash=national.content_hash, published_at=_utc(national.generated_at), fetched_at=fetched_at,
                          votes={c.source_id: c.votes for c in national.candidates}, valid_votes=national.votes.valid, units_counted=national.sections.totalized)
    if history.add(snap) != "duplicate":
        atomic_write_json(history_path, history.to_json())
    remaining = calls.remaining_from_brazil_inventory(national.electorate.registered_not_totalized, national.electorate.registered_totalized, national.electorate.turnout)
    ranked = sorted(national.candidates, key=lambda c: c.votes, reverse=True)
    votes = [c.votes for c in ranked]
    ledger_path = state_dir / "brazil_calls.json"
    ledger = calls.load_ledger(ledger_path)
    official = national.stage in ("totalized", "final")
    news = news_evidence.summarize_calls([], None, now=now)
    news["coverage_gaps"] = news_evidence.coverage_gaps("BRA")
    now_iso = now.astimezone(timezone.utc).isoformat()
    records: list[calls.CallRecord] = []

    def name(c: tse.TseCandidate | None) -> str | None:
        return candidate_label(c, roster)[0] if c else None

    batches_seen = len(history.batches) + 1

    def projection_for(call_id: str, target: str) -> dict | None:
        """The decision-desk projection (app/services/vote_projection.py) from the states' own progress; None before there are states to project from."""
        if not units:
            return None
        early = characterization.characterize(
            live=national.stage in ("counting", "totalized"), called=False, is_final=national.stage == "final", counted_votes=national.votes.valid,
            fraction_counted=float(national.sections.pct_totalized) / 100.0, batches=batches_seen, contenders=len(national.candidates),
        )
        grid = [
            vote_projection.ProjectionUnit(uf, BRAZIL_MACRO_REGION.get(uf, "?"), {c.source_id: c.votes for c in r.candidates}, r.sections.totalized, r.sections.total)
            for uf, r in units.items()
        ]
        unmodelled = 0
        if overseas is not None:
            if overseas.sections.totalized > 0:
                grid.append(vote_projection.ProjectionUnit("EXTERIOR", "overseas", {c.source_id: c.votes for c in overseas.candidates}, overseas.sections.totalized, overseas.sections.total))
            else:
                unmodelled = overseas.electorate.registered_not_totalized      # nothing counted abroad yet: its largest possible vote is not guessed, it all goes against the leader
        projected = vote_projection.project(grid, {c.source_id: c.votes for c in national.candidates}, target=target, unmodelled_max=unmodelled)
        return vote_projection.decide(projected, previous=(ledger.get(call_id) or {}).get("projection"), too_early=bool(early and early.state == characterization.TOO_EARLY))

    def add(call_id: str, target: str, hard: tse.TseCandidate | None, official_pick: tse.TseCandidate | None, lead: int | None, trajectory=None, projection: dict | None = None) -> None:
        records.append(calls.decide(
            call_id=call_id, country="BRA", contest=f"bra:2026:r{rs.round}:president", target=target, now=now_iso, generations=(national.generation_id,),
            official_stage=national.stage if official else None, official_candidate=name(official_pick), hard_candidate=name(hard), lead=lead, remaining=remaining,
            trajectory=trajectory, news=news, previous=ledger.get(call_id), projection=projection,
        ))

    if rs.round == 2 and len(ranked) >= 2:
        leader, trailer = ranked[0], ranked[1]
        lead = leader.votes - trailer.votes
        trajectory = calls.assess_trajectory(history, leader.source_id, trailer.source_id, lead, remaining)
        hard = leader if national.votes.valid > 0 and calls.hard_bound_clinched(lead, remaining.hard_upper_bound) else None
        elected = next((c for c in ranked if c.elected), None) if official else None
        call_id = "bra:2026:r2:president:national:winner"
        projection = projection_for(call_id, "plurality")
        if projection and projection.get("candidate") is not None:
            projection["candidateName"] = name(next(c for c in ranked if c.source_id == projection["candidate"]))      # the call speaks in the app's own candidate labels
        add(call_id, "winner", hard, elected, lead, trajectory, projection)
    elif rs.round == 1 and len(ranked) >= 2:
        valid = sum(votes)
        leader = ranked[0]
        outright = leader if valid > 0 and calls.majority_guaranteed(leader.votes, valid, remaining.hard_upper_bound) else None
        elected = next((c for c in ranked if c.elected and c.status.lower().startswith("eleit")), None) if official else None
        call_id = "bra:2026:r1:president:national:outright_majority"
        projection = projection_for(call_id, "majority")
        if projection and projection.get("candidate") is not None:
            projection["candidateName"] = name(next(c for c in ranked if c.source_id == projection["candidate"]))
        add(call_id, "outright_majority", outright, elected, leader.votes - ranked[1].votes, projection=projection)
        if outright is None and elected is None:
            guaranteed = set(calls.advancement_guaranteed(votes, 2, remaining.hard_upper_bound)) if valid > 0 else set()
            for i, c in enumerate(ranked[:2]):
                advancing = official and c.elected and "turno" in c.status.lower()
                add(f"bra:2026:r1:president:national:advance:{c.source_id}", "advance", c if i in guaranteed else None, c if advancing else None, None)
    # A call recorded earlier whose support is gone is retracted (with its history kept), not left standing.
    current_ids = {r.call_id for r in records}
    prefix = f"bra:2026:r{rs.round}:"
    for call_id, previous in list(ledger.items()):
        if call_id.startswith(prefix) and call_id not in current_ids and previous.get("state") == calls.PROJECTED:
            records.append(calls.decide(call_id=call_id, country="BRA", contest=previous.get("contest", ""), target=previous.get("target", ""), now=now_iso,
                                        generations=(national.generation_id,), official_stage=national.stage if official else None, official_candidate=None, hard_candidate=None,
                                        lead=None, remaining=remaining, news=news, previous=previous))
    out = [r.to_json() for r in records]
    new_ledger = dict(ledger)
    for r in out:
        new_ledger[r["call_id"]] = r
    if _ledger_changed(ledger_path, new_ledger):
        calls.save_ledger(ledger_path, new_ledger)
    return out, asdict(remaining), characterize_round(national, rs.round, out, len(history.batches) + 1)


CALLED_STATES = (calls.PROJECTED, calls.OFFICIAL_RESULT)


def characterize_round(national: tse.TseResult, round_number: int, call_records: list[dict], batches: int) -> dict | None:
    """The Too Early / Too Close to Call label of a round whose count is in progress (app/services/call_characterization.py), as the dict the map reads, or None when nothing is labelled
    (no votes yet, final, or the round is already called). `batches` is the number of distinct TSE vote batches seen (the first count plus each later change)."""
    states = {r["target"]: r["state"] for r in call_records if r["target"] != "advance"}
    advances = [r["state"] for r in call_records if r["target"] == "advance"]
    if round_number == 2:
        called = any(r["state"] in CALLED_STATES for r in call_records if r["target"] == "winner")
    else:
        called = states.get("outright_majority") in CALLED_STATES or (len(advances) >= 2 and all(s in CALLED_STATES for s in advances))
    result = characterization.characterize(
        live=national.stage in ("counting", "totalized"), called=called, is_final=national.stage == "final",
        counted_votes=national.votes.valid, fraction_counted=float(national.sections.pct_totalized) / 100.0, batches=batches, contenders=len(national.candidates),
    )
    return {"state": result.state, "label": result.label, "reasons": list(result.reasons)} if result else None


# ---- round block ---------------------------------------------------------------------------------------------------------------------------------------------------------
STAGE_LABELS = {"not_started": "No votes counted yet", "counting": "Count in progress", "totalized": "Totalised by TSE", "final": "Final (TSE totalisation complete)"}


def build_round_block(rs: country_sources.RoundSource, col: RoundCollection, roster: dict[str, dict], call_records: list[dict], remaining: dict | None, previous: dict | None, fetched_at: str, call_characterization: dict | None = None) -> dict:
    nat = col.national
    assert nat is not None
    valid = nat.votes.valid
    by_candidate: dict[str, list[dict]] = {}
    for rec in call_records:
        if rec.get("candidate"):
            by_candidate.setdefault(rec["candidate"], []).append(rec)
    ranked = sorted(nat.candidates, key=lambda c: c.votes, reverse=True)
    cand_rows = []
    for c in ranked:
        name, party, mate, _in_roster = candidate_label(c, roster)
        recs = by_candidate.get(name, [])

        def any_call(state: str, targets: tuple[str, ...]) -> bool:
            return any(r["state"] == state and r["target"] in targets for r in recs)

        cand_rows.append({
            "party": party, "name": name, "runningMate": mate, "votes": c.votes, "votePct": _pct(c.votes, valid),
            "projectedWinner": any_call(calls.PROJECTED, ("winner", "outright_majority")), "projectedRunoff": any_call(calls.PROJECTED, ("advance",)),
            "officialWinner": any_call(calls.OFFICIAL_RESULT, ("winner", "outright_majority")), "officialAdvance": any_call(calls.OFFICIAL_RESULT, ("advance",)),
            "ballotNumber": c.ballot_number, "sourceId": c.source_id, "elected": c.elected and nat.stage in ("totalized", "final"), "status": c.status,
        })
    prev_states = (previous or {}).get("states") or {}
    states: dict[str, dict] = {}
    stale_units: list[str] = []
    for sigla in (s.upper() for s in tse.UF_CODES):
        if sigla in col.units:
            states[sigla] = unit_block(col.units[sigla], roster)
        elif sigla in prev_states:
            states[sigla] = prev_states[sigla]
            stale_units.append(sigla)
    overseas = unit_block(col.overseas, roster) if col.overseas else (previous or {}).get("overseas")
    return {
        "round": rs.round, "electionDate": rs.election_date.isoformat(), "source": "tse", "electionCode": rs.election_code,
        "sourceUrl": tse.result_url(rs.election_date.year, rs.election_code, "br", rs.office), "stage": nat.stage, "stageLabel": STAGE_LABELS[nat.stage],
        "generation": nat.generation_id, "sourcePublishedAt": _utc(nat.generated_at), "totalizedAt": _utc(nat.totalized_at), "fetchedAt": fetched_at, "checkedAt": fetched_at,
        "reportingPct": float(nat.sections.pct_totalized), "sections": {"total": nat.sections.total, "totalized": nat.sections.totalized},
        "turnout": {"voted": nat.electorate.turnout, "abstentions": nat.electorate.abstentions},
        "totalValidVotes": valid, "invalidVotes": nat.votes.null, "blankVotes": nat.votes.blank, "electorate": nat.electorate.registered,
        "candidates": cand_rows, "states": states, "statesStale": bool(stale_units), "staleUnits": stale_units,
        "overseas": overseas, "overseasStale": col.overseas is None and overseas is not None,
        "unitsCoverage": {"expected": len(tse.UF_CODES) + 1, "received": len(col.units) + (1 if col.overseas else 0)},
        "sourceErrors": dict(col.errors), "remaining": remaining, "calls": call_records,
        "callCharacterization": call_characterization,
    }


def _digest(obj) -> str:
    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k not in VOLATILE_KEYS}
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x
    return hashlib.sha256(json.dumps(strip(obj), sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _load_existing(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def round1_needs_check(existing: dict, now: datetime) -> bool:
    """A first round that came from TSE and is final is only re-verified every FINAL_ROUND_RECHECK (conditional requests, for late corrections); anything else is fetched."""
    if existing.get("source") != "tse" or existing.get("stage") != "final":
        return True
    try:
        last = datetime.fromisoformat(existing["checkedAt"])
    except (KeyError, ValueError):
        return True
    return now - last >= FINAL_ROUND_RECHECK


def build_and_write_all(now: datetime | None = None, fetcher: TseFetcher | None = None, results_path: Path = RESULTS_PATH, state_dir: Path = STATE_DIR, roster: dict | None = None) -> dict:
    """One producer cycle. Collects round 1 (only when due) and round 2 from TSE, validates, evaluates calls, and publishes brazil_election_results.json atomically -- but only when
    something other than a timestamp changed. A failure of one round or unit keeps the last good data (flagged stale); nothing here ever turns an outage into zero votes or an
    "upcoming" election. Returns a status dict for the scheduler."""
    now = now or datetime.now(timezone.utc)
    fetcher = fetcher or _fetcher()
    roster = roster if roster is not None else load_roster()
    fetched_at = now.astimezone(timezone.utc).isoformat()
    with _LOCK:
        existing = _load_existing(results_path)
        status: dict = {"stages": {}, "errors": {}, "wrote": False, "blocked": False, "requests": 0}
        top = dict(existing)
        rs1, rs2 = SOURCE.round(1), SOURCE.round(2)
        if round1_needs_check(existing, now):
            col1 = collect_round(fetcher, rs1)
            status["requests"] += col1.requests
            status["blocked"] |= col1.blocked
            if col1.national is not None:
                recs, rem, label = evaluate_round_calls(col1.national, rs1, roster, now, state_dir, fetched_at, col1.units, col1.overseas)
                block1 = build_round_block(rs1, col1, roster, recs, rem, existing if existing.get("source") == "tse" else None, fetched_at, label)
                top.update(block1)
                status["stages"][1] = block1["stage"]
            else:
                status["errors"][1] = col1.errors.get("br", "unavailable")
                status["stages"][1] = existing.get("stage", "unknown")      # the previous (legacy Wikipedia-sourced) first round stays until TSE answers
        else:
            status["stages"][1] = existing.get("stage")
        col2 = collect_round(fetcher, rs2)
        status["requests"] += col2.requests
        status["blocked"] |= col2.blocked
        if col2.national is not None:
            recs2, rem2, label2 = evaluate_round_calls(col2.national, rs2, roster, now, state_dir, fetched_at, col2.units, col2.overseas)
            top["round2"] = build_round_block(rs2, col2, roster, recs2, rem2, existing.get("round2"), fetched_at, label2)
            status["stages"][2] = top["round2"]["stage"]
        else:
            status["errors"][2] = col2.errors.get("br", "unavailable")
            if "round2" in existing:
                status["stages"][2] = existing["round2"].get("stage")       # last good generation retained; an outage is not "upcoming"
                top["round2"] = dict(existing["round2"], stale=True, staleReason=status["errors"][2])
        top["generatedBy"] = "tse-official-v1"
        if _digest(top) != _digest(existing):
            atomic_write_json(results_path, top)
            status["wrote"] = True
        status["fetchedAt"] = fetched_at
        return status


def main() -> None:
    result = build_and_write_all()
    print(f"Brazil results: stages={result['stages']} wrote={result['wrote']} requests={result['requests']} blocked={result['blocked']} errors={result['errors']}")


if __name__ == "__main__":
    main()
