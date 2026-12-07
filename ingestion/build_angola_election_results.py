"""Builds app/static/data/angola_election_results.json for Angola's 2027 general election: one ballot for the 235-seat National Assembly (130 seats from the whole country's vote, five in
each of the 21 provinces), whose winning list's head becomes President.

Until the election is decreed there is no date, no admitted ballot and no results site (ingestion/angola_schedule.json), so the file holds the parties the map may colour, the seat
numbers, and the official 24 August 2022 result for comparison. Once polls have closed and `resultsBase` is set, the CNE's figures are read (app/services/angola_results_client.py):
figures stamped before polls close are refused, and an empty or failed read never blanks a count already held. The count is FINAL when every polling station is in, or when the schedule's
`finalDeclared` is set from the CNE's declaration. Seats come from the CNE where it publishes a complete allocation and from the law's own rules otherwise; the projection, the call for the
largest party and "Too Early / Too Close to Call" are the shared ones (app/services/angola_projection.py).

The 2024 division redrew three of the 2022 provinces into six (Cuando Cubango, Moxico, Luanda): those six carry the former province's 2022 result, marked as such, and no comparison.

Usage:
  python -m ingestion.build_angola_election_results
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services import angola_projection, angola_results_client as client, call_characterization as characterization, seat_projection
from ingestion import angola_parties as roster
from ingestion import batch_log
from ingestion.atomic_write import atomic_write_json
from ingestion.build_angola_geography import ID_BY_NAME, PROVINCES, fold

logger = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
SCHEDULE_PATH = HERE / "angola_schedule.json"
BASELINE_PATH = HERE / "angola_data" / "cne_2022_results.json"
OUT_PATH = HERE.parent / "app" / "static" / "data" / "angola_election_results.json"

SOURCES = ["https://www.cne.ao/", "https://angolex.com/paginas/leis/republicacao-da-lei-organica-das-eleicoes-gerais-versao-2025a-36a-11a.html"]
# A 2022 province that the 2024 division split, and the provinces drawn from it.
SPLIT = {"cuandocubango": ["AO-CDO", "AO-CGO"], "moxico": ["AO-MOX", "AO-MLE"], "luanda": ["AO-LUA", "AO-ICB"]}


def load_schedule() -> dict:
    return json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))


def polls_close(schedule: dict) -> datetime | None:
    """The moment polls close, with its zone, or None while the election has no date."""
    if not schedule.get("electionDate"):
        return None
    local = datetime.fromisoformat(f"{schedule['electionDate']}T{schedule['pollsClose']}:00")
    return local.replace(tzinfo=ZoneInfo(schedule["timezone"]))


def share(votes: int, valid: int) -> float | None:
    return round(100 * votes / valid, 2) if valid else None


# ---------------------------------------------------------------- the 2022 result

def _previous_block(row: dict, *, final_seats: bool = True) -> dict:
    return {
        "parties": [{"id": p["id"], "votes": p["votes"], "votePct": share(p["votes"], row["valid"]), "seats": p["seats"],
                     "nationalSeats": p["nationalSeats"], "provincialSeats": p["provincialSeats"]} for p in row["parties"]],
        "votes": row["valid"], "blank": row["blank"], "null": row["null"], "cast": row["cast"], "registered": row["registered"],
        "turnoutPct": round(100 * row["cast"] / row["registered"], 2) if row["registered"] else None,
    }


def previous_election(baseline: dict) -> dict:
    """The 2022 result: the nation, the 15 provinces whose borders are unchanged, the three former provinces behind the six redrawn ones, and the consulates."""
    rows = [client.parse_scope(item["scope"]) for item in baseline["scopes"]]
    national = rows[0]
    client.check_sums(national, rows[1:])
    provinces, former, abroad = {}, {}, None
    for row in rows[1:]:
        name = fold(row["name"])
        if name in client.ABROAD_NAMES:
            abroad = _previous_block(row)
        elif name in SPLIT:
            for ident in SPLIT[name]:
                former[ident] = {"formerName": row["name"], "successors": SPLIT[name], **_previous_block(row)}
        else:
            provinces[ID_BY_NAME[name]] = _previous_block(row)
    if len(provinces) + len(former) != len(PROVINCES) or abroad is None:
        raise ValueError("the 2022 file does not cover every province and the consulates")
    return {"label": "24 August 2022", "date": "2022-08-24", "seats": 220, "source": baseline["source"], "sourceUrl": baseline["sourceUrl"],
            "national": _previous_block(national), "provinces": provinces, "formerProvinces": former, "abroad": abroad}


# ---------------------------------------------------------------- the 2027 file

def empty_block() -> dict:
    return {"parties": [], "votes": 0, "blank": None, "null": None, "cast": 0, "registered": None, "stations": None, "stationsCounted": 0, "pctCounted": None, "votesLeft": None}


def skeleton(schedule: dict, baseline: dict) -> dict:
    close = polls_close(schedule)
    return {
        "meta": {"status": "SCHEDULED", "sourceProvider": "Comissão Nacional Eleitoral", "sourceUrls": SOURCES, "lastRetrieved": None},
        "electionDate": schedule.get("electionDate"), "dateNote": schedule.get("dateNote"), "pollsClose": close.isoformat() if close else None,
        "pollHours": {"open": schedule["pollsOpen"], "close": schedule["pollsClose"], "timezone": schedule["timezone"]},
        "seats": {"total": angola_projection.TOTAL_SEATS, "majority": angola_projection.MAJORITY, "national": angola_projection.NATIONAL_SEATS,
                  "perProvince": angola_projection.PROVINCE_SEATS, "provinces": angola_projection.PROVINCE_COUNT},
        "parties": [dict(p) for p in roster.PARTIES],
        "previousParties": [dict(p) for p in roster.PREVIOUS_ONLY],
        "national": {**empty_block(), "seatProjection": None, "projection": None, "callCharacterization": None},
        "provinces": {ident: {"name": name, **empty_block()} for ident, name in PROVINCES.items()},
        "abroad": empty_block(),
        "previous": previous_election(baseline),
    }


def count_block(row: dict, *, final: bool, per_station: float | None) -> dict:
    """A published constituency as the map reads it. Votes still to come are an estimate: the stations left at the votes per station counted so far (the nation's where none is in)."""
    counted, stations = row["stationsCounted"], row["stations"]
    each = row["cast"] / counted if counted and row["cast"] else per_station
    return {
        "parties": [{"id": p["id"], "votes": p["votes"], "votePct": share(p["votes"], row["valid"]), "seats": p["seats"],
                     "nationalSeats": p["nationalSeats"], "provincialSeats": p["provincialSeats"]} for p in row["parties"]],
        "votes": row["valid"], "blank": row["blank"], "null": row["null"], "cast": row["cast"], "registered": row["registered"], "stations": stations, "stationsCounted": counted,
        "pctCounted": (100.0 if final else round(100 * counted / stations, 2)) if stations else None,
        "votesLeft": 0 if final else (round(each * (stations - counted)) if each else None),
    }


def province_seats(block: dict) -> None:
    """The source's own seats where it has handed out all five; otherwise the law's rule on the votes counted so far."""
    if block["votes"] and sum(p["seats"] for p in block["parties"]) != angola_projection.PROVINCE_SEATS:
        held = seat_projection.angola_province({p["id"]: p["votes"] for p in block["parties"]}, seats=angola_projection.PROVINCE_SEATS)
        for party in block["parties"]:
            party["seats"] = party["provincialSeats"] = held.get(party["id"], 0)


def national_seats(data: dict) -> None:
    """The national tier (the source's where all 130 are handed out, else the law's quota) plus every province's five."""
    block = data["national"]
    if not block["votes"]:
        return
    if sum(p["nationalSeats"] for p in block["parties"]) != angola_projection.NATIONAL_SEATS:
        held = seat_projection.angola_national({p["id"]: p["votes"] for p in block["parties"]}, seats=angola_projection.NATIONAL_SEATS)
        for party in block["parties"]:
            party["nationalSeats"] = held.get(party["id"], 0)
    provincial: dict[str, int] = {}
    for province in data["provinces"].values():
        for party in province["parties"]:
            provincial[party["id"]] = provincial.get(party["id"], 0) + party["seats"]
    for party in block["parties"]:
        party["provincialSeats"] = provincial.get(party["id"], 0)
        party["seats"] = party["nationalSeats"] + party["provincialSeats"]


def name_lists(data: dict, snapshot: dict) -> None:
    """A list the roster does not know is shown under the CNE's own name and colour."""
    known = {p["id"] for p in data["parties"]}
    earlier = {p["id"]: p for p in roster.PREVIOUS_ONLY}
    for row in snapshot["national"]["parties"]:
        if row["id"] not in known:
            data["parties"].append(dict(earlier.get(row["id"]) or {"id": row["id"], "abbr": row["id"], "name": row["sourceName"], "leader": None, "color": row["color"] or "#8a8a8a", "photo": None}))


def apply_count(data: dict, snapshot: dict, schedule: dict, now: datetime, *, state_dir: Path | None = None) -> bool:
    """Puts the CNE's figures into `data`. False (and nothing changed) before polls close, for figures stamped before then, or for a read with no votes."""
    close = polls_close(schedule)
    national = snapshot["national"]
    if close is None or now < close or not national["valid"]:
        return False
    if not national.get("date"):
        raise client.SourceError("the national figures carry no time stamp")
    stamped = datetime.fromisoformat(national["date"])
    if stamped.tzinfo is None:
        stamped = stamped.replace(tzinfo=ZoneInfo(schedule["timezone"]))
    if stamped < close:
        raise client.SourceError("the figures are stamped before polls closed (a test publication)")
    previous_projection = data["national"].get("projection")
    final = bool(schedule.get("finalDeclared")) or national["stationsCounted"] >= national["stations"]
    per_station = national["cast"] / national["stationsCounted"] if national["stationsCounted"] else None
    for ident, row in snapshot["provinces"].items():
        if row["valid"] or not data["provinces"][ident]["votes"]:      # an emptied province keeps the count already held
            data["provinces"][ident] = {"name": PROVINCES[ident], **count_block(row, final=final, per_station=per_station)}
            province_seats(data["provinces"][ident])
    if snapshot.get("abroad") and (snapshot["abroad"]["valid"] or not data["abroad"]["votes"]):
        data["abroad"] = count_block(snapshot["abroad"], final=final, per_station=per_station)
    data["national"] = {**data["national"], **count_block(national, final=final, per_station=per_station)}
    name_lists(data, snapshot)
    national_seats(data)
    call(data, final=final, previous=previous_projection, state_dir=state_dir)
    data["meta"].update(status="FINAL" if final else "COUNTING", lastRetrieved=now.isoformat())
    return True


def call(data: dict, *, final: bool, previous: dict | None, state_dir: Path | None = None) -> None:
    """The seat projection, the call for the party with the most seats and the "Too Early / Too Close to Call" label."""
    block = data["national"]
    batches = batch_log.record_batch("angola_assembly", f"{block['stationsCounted']}:{block['votes']}", state_dir=state_dir)
    projection = angola_projection.project_assembly(data["provinces"], data["abroad"], final=final)
    fraction = block["pctCounted"] / 100 if block["pctCounted"] is not None else None
    common = dict(live=True, is_final=final, counted_votes=block["votes"], fraction_counted=fraction, batches=batches, contenders=max(2, len(block["parties"])))
    early = characterization.characterize(called=False, **common)
    largest = angola_projection.largest_party_call(projection, too_early=bool(early and early.state == characterization.TOO_EARLY), previous=previous)
    block["seatProjection"] = projection
    block["projection"] = largest
    block["callCharacterization"] = characterization.as_json(characterization.characterize(called=bool(largest and largest["state"] == "PROJECTED"), **common))


def _carry_count(data: dict, held: dict, schedule: dict) -> None:
    """A rebuild keeps a count already published for this election date (never one from another date)."""
    if not held or not schedule.get("electionDate") or held.get("electionDate") != schedule["electionDate"] or held.get("meta", {}).get("status") == "SCHEDULED":
        return
    for key in ("national", "provinces", "abroad", "parties"):
        data[key] = held[key]
    data["meta"].update(status=held["meta"]["status"], lastRetrieved=held["meta"].get("lastRetrieved"))


def main(now: datetime | None = None, *, out_path: Path | None = None, fetch=client.fetch_scopes, state_dir: Path | None = None) -> bool:
    """Rebuilds the file. True while a count is in progress (the updater then looks again quickly)."""
    now = now or datetime.now(timezone.utc)
    out_path = out_path or OUT_PATH
    schedule = load_schedule()
    try:
        held = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        held = {}
    data = skeleton(schedule, json.loads(BASELINE_PATH.read_text(encoding="utf-8")))
    _carry_count(data, held, schedule)
    close = polls_close(schedule)
    if close and now >= close and schedule.get("resultsBase"):          # still read once final (hourly), so a correction arrives
        try:
            apply_count(data, client.arrange(fetch(schedule["resultsBase"])), schedule, now, state_dir=state_dir)
        except Exception:
            logger.exception("Angola results could not be read; the count already held is kept")
    # compared as it will be read back, so an unchanged file is not rewritten
    if json.loads(json.dumps(data)) != held:
        atomic_write_json(out_path, data)
    return data["meta"]["status"] == "COUNTING"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    counting = main()
    print(f"wrote {OUT_PATH} ({'counting' if counting else 'no count in progress'})")
