"""Builds app/static/data/germany_saarland_results.json -- the count of the 18 April 2027 Saarland Landtag election, from the returning officer's own file
(app/services/saarland_client.py). The map lays it over germany_saarland_constituencies.geojson.

Rules: nothing before polls close; nothing from a file that is not headed "Landtagswahl 2027" (until then the address carries 2022's result); a failed or empty read
keeps the count already held; FINAL only when the file itself says "Endergebnis". Until then the share counted is an estimate against each municipality's 2022 vote,
seats carry a range, and the largest party is called only by the shared vote projection. Municipality figures are kept in the file as well.

Usage: python -m ingestion.build_saarland_results
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services import call_characterization as characterization, saarland_client as client, seat_projection, vote_projection
from ingestion import batch_log
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "app" / "static" / "data" / "germany_saarland_results.json"
PARTIES_PATH = ROOT / "app" / "static" / "data" / "leg_germany_saarland_parties.json"
ELECTION_NAME = "Landtagswahl 2027"
ELECTION_DATE = "2027-04-18"
POLLS_CLOSE = datetime(2027, 4, 18, 18, 0, tzinfo=ZoneInfo("Europe/Berlin"))
BLOCKS = 100                      # a municipality's progress, in hundredths of its 2022 vote
EXTRA_UNIT_SD = 0.03              # progress is estimated, so each municipality carries extra uncertainty


def empty_results() -> dict:
    return {"electionDate": ELECTION_DATE, "pollsClose": POLLS_CLOSE.isoformat(), "status": "SCHEDULED", "source": client.PAGE,
            "sourceName": "Landeswahlleiterin Saarland", "statewide": None, "districts": {}, "municipalities": {}}


def _known_parties() -> dict:
    document = json.loads(PARTIES_PATH.read_text(encoding="utf-8"))
    return {p["abbr"]: p for p in document["parties"]}


def _progress(row: dict, final: bool) -> tuple[float | None, int | None]:
    """(share of the expected vote in, votes still expected), estimated against the 2022 vote until the count is final."""
    if final:
        return 1.0, 0
    expected = row["previousValid"]
    if not expected:
        return None, None
    return min(row["valid"] / expected, 0.99), max(expected - row["valid"], 0)


def _party_rows(row: dict, known: dict) -> list[dict]:
    out = []
    for abbr, votes in sorted(row["votes"].items(), key=lambda kv: -kv[1]):
        party = known.get(abbr)
        out.append({"party": party["name"] if party else abbr, "party_abbrev": abbr, "color": party["color"] if party else "#8a8a8a",
                    "votes": votes, "pct": round(votes / row["valid"], 6) if row["valid"] else None})
    return out


def _area(row: dict, known: dict, final: bool) -> dict:
    fraction, left = _progress(row, final)
    return {"name": row["name"], "valid": row["valid"], "voters": row["voters"], "eligible": row["eligible"], "pctCounted": fraction, "votesLeft": left,
            "party_list": _party_rows(row, known)}


def apply_count(data: dict, snapshot: dict, now: datetime, *, known: dict, state_dir: Path | None = None) -> bool:
    """Puts the file's figures into `data`. False, and nothing changed, before polls close, for another election's file or for a file with no votes."""
    rows = snapshot["rows"]
    state = rows[client.STATE_ROW]
    if now < POLLS_CLOSE or snapshot["election"] != ELECTION_NAME or not state["valid"]:
        return False
    label = snapshot["status"].casefold()
    final = "endergebnis" in label and "vorläufig" not in label
    fraction, left = _progress(state, final)
    votes = dict(state["votes"])
    previous_projection = (data.get("statewide") or {}).get("projection")

    units = []
    for number, row in client.municipalities(rows).items():
        total = BLOCKS
        done = BLOCKS if final else (min(BLOCKS - 1, round(BLOCKS * row["valid"] / row["previousValid"])) if row["previousValid"] else 0)
        units.append(vote_projection.ProjectionUnit(number, row["parent"], row["votes"], max(done, 1 if row["valid"] else 0), total))

    batches = batch_log.record_batch("germany_saarland", f"{state['valid']}:{snapshot['status']}", state_dir=state_dir)
    common = dict(live=True, is_final=final, counted_votes=state["valid"], fraction_counted=fraction, batches=batches, contenders=max(2, len(votes)))
    early = characterization.characterize(called=False, **common)
    projection = None if final else vote_projection.decide(
        vote_projection.project(units, votes, extra_unit_sd=EXTRA_UNIT_SD), previous=previous_projection,
        too_early=bool(early and early.state == characterization.TOO_EARLY))
    called = bool(projection and projection["state"] == "PROJECTED")

    if final:
        held = client.seats(votes)
        seat_rows = {k: {"seats": held.get(k, 0), "low": held.get(k, 0), "high": held.get(k, 0)} for k in votes}
    else:
        draws = vote_projection.sample_final_votes(units, votes, samples=400, extra_unit_sd=EXTRA_UNIT_SD)
        invalid_ratio = state["invalid"] / state["valid"]
        seat_rows = seat_projection.project_seats(draws, invalid_ratio, seats=client.SEATS, allocator=client.seats)

    parties = []
    for party in _party_rows(state, known):
        info = known.get(party["party_abbrev"], {})
        seat = seat_rows.get(party["party_abbrev"]) or {"seats": 0, "low": 0, "high": 0}
        parties.append({**party, "leader": info.get("leader"), "photo": info.get("photo"), **({"coLeaders": info["coLeaders"]} if "coLeaders" in info else {}),
                        "seats": seat["seats"], "seatsLow": seat["low"], "seatsHigh": seat["high"], "seat_change": None})
    parties.sort(key=lambda p: (-p["seats"], -p["votes"]))

    data["statewide"] = {
        "total_seats": client.SEATS, "majority_seats": client.SEATS // 2 + 1, "parties": parties, "votes": state["valid"], "pctCounted": fraction, "votesLeft": left,
        "progressEstimated": not final, "projection": projection,
        "largestParty": parties[0]["party_abbrev"] if final else (projection["candidate"] if called else None),
        "callCharacterization": characterization.as_json(characterization.characterize(called=called, **common)),
    }
    data["districts"] = {n: _area(rows[n], known, final) for n in client.DISTRICTS}
    data["municipalities"] = {n: {**_area(r, known, final), "district": r["parent"]} for n, r in client.municipalities(rows).items()}
    data.update(status="FINAL" if final else "COUNTING", sourceStatus=snapshot["status"], lastRetrieved=now.isoformat())
    return True


def main(now: datetime | None = None, *, out_path: Path | None = None, fetch=client.fetch, state_dir: Path | None = None) -> bool:
    """Rebuilds the file. True while a count is in progress (the updater then looks again quickly). The source is not asked before election day."""
    now = now or datetime.now(timezone.utc)
    out_path = out_path or OUT_PATH
    try:
        data = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not data or data.get("electionDate") != ELECTION_DATE:
        data = empty_results()
        atomic_write_json(out_path, data)
    if now < POLLS_CLOSE or data["status"] == "FINAL" and (now - POLLS_CLOSE).days > 60:
        return False
    if apply_count(data, fetch(), now, known=_known_parties(), state_dir=state_dir):
        atomic_write_json(out_path, data)
    return data["status"] == "COUNTING"


if __name__ == "__main__":
    print("counting" if main() else "not counting", "->", OUT_PATH)
