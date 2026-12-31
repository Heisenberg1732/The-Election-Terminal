"""Builds app/static/data/nigeria_election_results.json: Nigeria's presidential, Senate and House of Representatives elections of 16 January 2027.

There is no feed to read. INEC's results portal (IReV) carries photographs of each polling unit's result sheet and INEC publishes no ward, local government, state or
national figures there; civicAPI has no Nigerian race. So the figures here are the official declarations only, entered by hand in ingestion/nigeria_declarations.json,
each with the page it was read from:

  "president": {"states": {"NG-LA": {"votes": {"APC": 1, "ADC": 2}, "source": "https://..."}},        state results as announced at the national collation centre
                "winner": {"candidate": "APC", "source": "https://..."}}                            only INEC's declaration makes a winner
  "senate":    {"LA-lagos-west": {"winner": "APC", "votes": {"APC": 1, "NDC": 2}, "source": "..."}}   "votes" may be left out: a returning officer's winner is enough
  "house":     {"LA-lagos-island-i": {...}}

Ids are those of nigeria_candidates.json; candidates are named by their party (one a party in every contest). The winner is never worked out here: Nigeria's President
needs the most votes AND at least a quarter of them in two-thirds of the states and the Federal Capital Territory, and INEC does not declare where cancelled polling units
could change the outcome. An entry that does not hold (unknown id or party, no source, negative or fractional votes, dated before polls close) is left out and reported.

Usage:  python -m ingestion.build_nigeria_results
"""
from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path

from app.services.call_characterization import as_json, characterize
from ingestion import nigeria_common as ng
from ingestion.atomic_write import atomic_write_json
from ingestion.batch_log import record_batch

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
CANDIDATES_PATH = DATA / "nigeria_candidates.json"
OUT_PATH = DATA / "nigeria_election_results.json"
DECLARATIONS_PATH = ROOT / "ingestion" / "nigeria_declarations.json"
REGISTRATION_PATH = ROOT / "ingestion" / "nigeria_registration.json"
CHAMBERS = {"senate": "Senate", "house": "House of Representatives"}


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _source(entry: object) -> str | None:
    source = entry.get("source") if isinstance(entry, dict) else None
    return source if isinstance(source, str) and source.startswith(("https://", "http://")) else None


def _votes(raw: object, parties: set[str]) -> dict[str, int] | None:
    """{party: votes}, most first; None when anything about it is off."""
    if not isinstance(raw, dict) or not raw:
        return None
    if any(p not in parties or type(v) is not int or v < 0 for p, v in raw.items()):
        return None
    return dict(sorted(raw.items(), key=lambda kv: (-kv[1], kv[0]))) if sum(raw.values()) > 0 else None


def build(candidates: dict, declarations: dict, registration: dict, *, now: datetime, batches=None) -> tuple[dict, list[str]]:
    """(the results file, what was left out and why). `batches(count)` records a new state of the presidential count and returns how many there have been."""
    problems: list[str] = []
    closed = now >= datetime.fromisoformat(candidates["pollsClose"])
    president_claims = declarations.get("president") or {}
    entered = president_claims.get("states") or president_claims.get("winner") or declarations.get("senate") or declarations.get("house")
    if not closed and entered:
        problems.append("declarations entered before polls close are not shown")
        declarations = {}

    president_parties = {c["party"] for c in candidates["president"]}
    states: dict[str, dict] = {}
    for ident, entry in ((declarations.get("president") or {}).get("states") or {}).items():
        votes = _votes(entry.get("votes") if isinstance(entry, dict) else None, president_parties)
        if ident not in registration["states"] or votes is None or not _source(entry):
            problems.append(f"president, {ident}: needs a known state, votes for parties on the ballot and a source")
            continue
        states[ident] = {"votes": votes, "total": sum(votes.values()), "source": _source(entry)}

    totals: dict[str, int] = {}
    for state in states.values():
        for party, votes in state["votes"].items():
            totals[party] = totals.get(party, 0) + votes
    total = sum(totals.values())
    registered = registration["states"]
    fraction = sum(registered[s] for s in states) / registration["total"]
    quarter = {p: sum(1 for s in states.values() if 4 * s["votes"].get(p, 0) >= s["total"]) for p in president_parties}
    winner = None
    claim = (declarations.get("president") or {}).get("winner")
    if claim:
        if claim.get("candidate") in president_parties and _source(claim):
            winner = {"candidate": claim["candidate"], "source": _source(claim)}
        else:
            problems.append("president, winner: needs a party on the ballot and a source")
    counted = None
    if states and not winner:
        seen = batches(f"{len(states)}:{total}") if batches else None
        counted = characterize(live=True, called=False, counted_votes=total, fraction_counted=fraction, batches=seen)
    president = {
        "states": states,
        "national": {
            "votes": dict(sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))), "total": total, "statesIn": len(states), "expectedFraction": round(fraction, 6),
            "winner": winner, "statesWithQuarter": {p: n for p, n in sorted(quarter.items()) if n},
            "callCharacterization": as_json(counted),
        },
    }

    out = {
        "electionDate": candidates["electionDate"], "pollsOpen": candidates["pollsOpen"], "pollsClose": candidates["pollsClose"],
        "source": "Official declarations of the Independent National Electoral Commission",
        "registeredVoters": {"total": registration["total"], "states": registered},
        "president": president,
    }
    complete = bool(winner)
    anything = bool(states) or bool(winner)
    for key in CHAMBERS:
        seats: dict[str, dict] = {}
        for ident, entry in (declarations.get(key) or {}).items():
            seat = candidates[key].get(ident)
            parties = {c["party"] for c in seat["candidates"]} if seat else set()
            if not seat or not isinstance(entry, dict) or entry.get("winner") not in parties or not _source(entry):
                problems.append(f"{key}, {ident}: needs a known seat, a winner on its ballot and a source")
                continue
            votes = None
            if entry.get("votes") is not None:
                votes = _votes(entry["votes"], parties)
                if votes is None or votes.get(entry["winner"]) != max(votes.values()):
                    problems.append(f"{key}, {ident}: the votes do not fit the winner")
                    continue
            seats[ident] = {"winner": entry["winner"], "votes": votes, "total": sum(votes.values()) if votes else None, "source": _source(entry)}
        won: dict[str, int] = {}
        cast: dict[str, int] = {}
        for seat in seats.values():
            won[seat["winner"]] = won.get(seat["winner"], 0) + 1
            for party, votes in (seat["votes"] or {}).items():
                cast[party] = cast.get(party, 0) + votes
        size = len(candidates[key])
        out[key] = {
            "seats": seats,
            "national": {"totalSeats": size, "majority": math.floor(size / 2) + 1, "declared": len(seats), "seats": won, "votes": cast,
                         "votesComplete": bool(seats) and all(s["votes"] for s in seats.values())},
        }
        complete = complete and len(seats) == size
        anything = anything or bool(seats)
    out["meta"] = {"status": "FINAL" if complete else "COUNTING" if anything else "SCHEDULED"}
    return out, problems


def main() -> bool:
    """Rewrites the file when what it says has changed. True while a count is coming in."""
    name = "nigeria_president"
    data, problems = build(_read(CANDIDATES_PATH), _read(DECLARATIONS_PATH), _read(REGISTRATION_PATH), now=datetime.now(timezone.utc),
                           batches=lambda fingerprint: record_batch(name, fingerprint))
    for problem in problems:
        logger.warning("Nigeria declarations: %s", problem)
    try:
        held = _read(OUT_PATH)
    except (OSError, ValueError):
        held = None
    if held != json.loads(json.dumps(data)):
        atomic_write_json(OUT_PATH, data)
    return data["meta"]["status"] == "COUNTING"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
    print(_read(OUT_PATH)["meta"])
