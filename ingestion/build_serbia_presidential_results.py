"""Builds app/static/data/serbia_presidential_results.json for Serbia's early
presidential election of Sunday 27 December 2026 (called by the Speaker of the
National Assembly after President Aleksandar Vučić resigned on 27 September;
a runoff follows if nobody gets more than half of the votes cast).

Before polling day the file holds the candidates (ingestion/
serbia_presidential_candidates.py says who they are). Which of them are ON THE
BALLOT comes only from the Republic Electoral Commission's own published
decisions: each proclamation ("Решење о проглашењу ... за кандидата") found in
its documents feed marks that candidate approved, with the decision's date and
link. Everyone else is shown as announced, and is dropped once the commission's
final list is due. A proclamation naming somebody the candidate table does not
know is never guessed at: it is counted and reported, so the table can be added to.

From polling day the count is read from RIK's results service the same way the
parliamentary one is: national totals plus every municipality. (Before then
that service answers this election with an error, so it is not asked.)

Usage:
  python -m ingestion.build_serbia_presidential_results
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from app.services import serbia_rik_client as rik
from app.services import vote_shares
from ingestion import portrait_manifest
from ingestion import serbia_presidential_candidates as roster
from ingestion.atomic_write import atomic_write_json
from ingestion.build_serbia_election_results import Agg, national_json, rik_shape_key, with_call_characterization
from ingestion.serbia_names import to_latin

logger = logging.getLogger(__name__)

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC / "serbia_presidential_results.json"
ASSEMBLY_PATH = STATIC / "serbia_election_results.json"
# What a request to RIK can fail with: the network, an unreadable reply, a reply missing a field.
UNREADABLE = (requests.RequestException, RuntimeError, ValueError, KeyError, TypeError)

BELGRADE = ZoneInfo("Europe/Belgrade")
ELECTION_DATE = "2026-12-27"
SOURCES = [
    "https://www.rik.parlament.gov.rs/tekst/340669/predaja-kandidatura-za-predsednika-republike.php",
    "https://en.wikipedia.org/wiki/2026_Serbian_presidential_election",
    "https://electionindex.org/election/serbia-presidential-2026",
]
UNKNOWN_NUMBER_BASE = 900  # ballot numbers for a proclaimed candidate the table has no entry for (RIK numbers the real ballot itself)
PROCLAMATION = re.compile(r"О ПРОГЛАШЕЊУ (.+?) ЗА КАНДИДАТА ЗА ПРЕДСЕДНИКА РЕПУБЛИКЕ")
# "Решење којим се констатује да је проф. др Зорана Михајловић одустала од кандидатуре ..." (a withdrawal)
WITHDRAWAL = re.compile(r"КОНСТАТУЈЕ ДА ЈЕ (.+?) ОДУСТА[ОЛ]")
# "Одлука о утврђивању листе кандидата за избор председника Републике" (the commission's final list)
LIST_FIXED = "УТВРЂИВАЊУ ЛИСТЕ КАНДИДАТА ЗА ИЗБОР ПРЕДСЕДНИКА РЕПУБЛИКЕ"

PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf", "#bcbd22", "#7f7f7f"]


def election_day_start() -> datetime:
    return datetime.combine(datetime.fromisoformat(ELECTION_DATE).date(), time(0), tzinfo=BELGRADE)


def candidate_name(raw: str) -> str:
    """RIK's row text for a candidate the table does not know -> a readable Latin name."""
    text = re.sub(r"^\s*\d+\.\s*", "", raw or "")
    text = re.sub(r"^(ПРЕДСЕДНИЧКИ\s+)?(КАНДИДАТ|ИЗБОРНА ЛИСТА)\s*", "", text, flags=re.I).strip()
    return to_latin(text).title()


def candidate_row(candidate: dict | None, number: int, raw_name: str = "", approval: dict | None = None) -> dict:
    """One candidate in the shape the map draws Serbia's lists in."""
    if candidate is None:
        name = candidate_name(raw_name)
        return {"number": number, "short": name, "name": name, "partyShort": None, "party": None, "leader": None, "photo": None,
                "color": PALETTE[(number - 1) % len(PALETTE)], "minority": False, "ballot": "APPROVED", "approvedOn": None, "approvalUrl": None}
    return {
        "number": number, "short": candidate["name"], "name": candidate["name"], "partyShort": candidate["partyShort"], "party": candidate["party"],
        "leader": None, "photo": portrait_manifest.canonical_for(candidate["name"]) or candidate["photo"], "color": candidate["color"], "minority": False,
        "ballot": "APPROVED" if approval else "ANNOUNCED", "approvedOn": (approval or {}).get("date"), "approvalUrl": (approval or {}).get("url"),
        "ballotNumber": roster.BALLOT_ORDER.get(candidate["id"]),
    }


def read_ballot(client: rik.RikClient, round_id: int, election_type: int, previous: dict, now: datetime) -> dict:
    """What RIK has decided so far: who it proclaimed, who then withdrew, and whether it has fixed the final list. Only
    decisions newer than the last read are fetched; what was already read is carried over, and a failed read changes
    nothing. A file written before withdrawals were read has no "withdrawn" entry: it is read again from the start once,
    since its last scan is long past the withdrawal."""
    ballot = {"approvals": dict(previous.get("approvals") or {}), "unknown": list(previous.get("unknown") or []),
              "scannedTo": previous.get("scannedTo") or 0, "checkedAt": previous.get("checkedAt")}
    if "withdrawn" in previous:
        ballot.update(withdrawn=dict(previous["withdrawn"]), listFixed=previous.get("listFixed"))
    since = max(0, ballot["scannedTo"] - 86400) if "withdrawn" in previous else 0
    try:
        decisions = client.decisions(round_id, election_type, since=since)
    except (requests.RequestException, RuntimeError, ValueError):
        logger.warning("RIK's decisions feed could not be read; keeping the ballot as last read", exc_info=True)
        return ballot
    withdrawn = dict(ballot.get("withdrawn") or {})
    list_fixed = ballot.get("listFixed")
    for decision in sorted(decisions, key=lambda d: d.published):
        if not decision.by_republic_commission:
            continue
        title = roster.cyrillic_key(decision.title)
        entry = {"date": datetime.fromtimestamp(decision.published, BELGRADE).date().isoformat(), "url": decision.url}
        if LIST_FIXED in title:
            list_fixed = list_fixed or entry
            continue
        gone = WITHDRAWAL.search(title)
        if gone:
            candidate = roster.find(gone[1])
            if candidate:
                withdrawn.setdefault(str(candidate["id"]), entry)
            else:
                logger.warning("RIK recorded a withdrawal the table cannot place: %s", decision.title)
            continue
        found = PROCLAMATION.search(title)
        if not found:
            continue
        candidate = roster.find(found[1])
        if candidate:
            ballot["approvals"].setdefault(str(candidate["id"]), entry)
        elif all(u["title"] != decision.title for u in ballot["unknown"]):
            logger.warning("RIK proclaimed a candidate the table does not know: %s", decision.title)
            ballot["unknown"].append({"title": decision.title, **entry})
    ballot.update(withdrawn=withdrawn, listFixed=list_fixed)
    ballot["scannedTo"] = max([ballot["scannedTo"], *(d.published for d in decisions)])
    ballot["checkedAt"] = now.astimezone(BELGRADE).isoformat(timespec="minutes")
    return ballot


def candidates_from(ballot: dict) -> tuple[list[dict], bool]:
    """(the candidates to show, whether this is the commission's final list). Only candidates the commission has
    proclaimed and who have not withdrawn are listed (owner, 2026-12-06): in the drawn ballot order once there is one, else
    the order they were approved, then any proclaimed person the table does not know yet, named as RIK's decision writes it. Someone who has only announced a run is not on the list;
    they appear the day RIK proclaims them. The list is final once RIK has been read after the day its final list
    was due."""
    withdrawn = ballot.get("withdrawn") or {}
    approvals = {k: v for k, v in (ballot.get("approvals") or {}).items() if k not in withdrawn}
    checked = (ballot.get("checkedAt") or "")[:10]
    final = bool(approvals) and (bool(ballot.get("listFixed")) or checked > roster.FINAL_LIST_DATE)
    rows = [candidate_row(c, c["id"], approval=approvals[str(c["id"])]) for c in roster.CANDIDATES if str(c["id"]) in approvals]
    for index, unknown in enumerate(ballot.get("unknown") or []):
        match = PROCLAMATION.search(roster.cyrillic_key(unknown.get("title", "")))
        row = candidate_row(None, UNKNOWN_NUMBER_BASE + index, match[1] if match else unknown.get("title", ""))
        row.update(approvedOn=unknown.get("date"), approvalUrl=unknown.get("url"))
        rows.append(row)
    return sorted(rows, key=lambda r: (r.get("ballotNumber") or 99, r["approvedOn"] or "", r["number"])), final


def result_lists(results: rik.Results, ballot: dict) -> list[dict]:
    """The candidates as RIK's results table numbers them (ballot numbers)."""
    approvals = ballot.get("approvals") or {}
    out = []
    for row in results.lists:
        candidate = roster.find(row.name)
        approval = approvals.get(str(candidate["id"]), {"date": None, "url": None}) if candidate else None
        out.append(candidate_row(candidate, row.number, row.name, approval=approval))
    return out


def read_units(client: rik.RikClient, round_id: int, election_type: int, previous: dict) -> tuple[dict, dict, bool, bool]:
    """Every local unit's count: (municipalities, other voting places, every unit was read, every map shape has a figure).

    One refresh is some 190 requests, so one that fails must not lose the rest: a unit is tried twice, and a map shape with any unread unit keeps what it held before (never a
    part-sum -- Belgrade's one shape is 17 units). After ten failures in a row RIK is taken to be down and the rest are not asked."""
    by_shape: dict[str, Agg] = {}
    other: dict[str, Agg] = {}
    failed: set[tuple[bool, str]] = set()
    in_a_row = 0
    try:
        units = client.units(round_id, election_type)
    except UNREADABLE:
        logger.warning("Serbia: RIK's list of municipalities could not be read; keeping the last figures", exc_info=True)
        return previous.get("municipalities") or {}, previous.get("other") or {}, False, bool(previous.get("municipalities"))
    for unit in units:
        key = rik_shape_key(unit)
        label = key or {rik.REGION_PENAL: "penal", rik.REGION_ABROAD: "abroad"}.get(unit.region, f"region{unit.region}")
        result = None
        for _attempt in range(2 if in_a_row < 10 else 0):
            try:
                reply = client.results(round_id, unit.region, unit.id, election_type)
            except UNREADABLE:
                continue
            if reply.stations_total:  # every unit has polling stations: a reply without them is the empty placeholder alone
                result = reply
                break
        if result is None:
            failed.add((bool(key), label))
            in_a_row += 1
            continue
        in_a_row = 0
        (by_shape if key else other).setdefault(label, Agg()).add(result)
    municipalities = {k: a.to_json() for k, a in by_shape.items()}
    others = {k: a.to_json() for k, a in other.items()}
    whole = True
    for is_shape, label in failed:
        target, held = (municipalities, previous.get("municipalities")) if is_shape else (others, previous.get("other"))
        if label in (held or {}):
            target[label] = held[label]
        else:
            target.pop(label, None)
            whole = whole and not is_shape
    if failed:
        logger.warning("Serbia: %d unit(s) could not be read from RIK: %s", len(failed), ", ".join(sorted(label for _, label in failed)[:12]))
    return dict(sorted(municipalities.items())), others, not failed, whole


def assembly_electors_elsewhere() -> dict[str, int]:
    """Registered voters abroad and in institutions at October's election. RIK shows 0 for them until their stations report, and the call model must not take that to mean nobody is left to count."""
    try:
        data = json.loads(ASSEMBLY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v.get("electors") or 0 for k, v in (data.get("other") or {}).items()}


def same_count(previous: dict, national: dict) -> bool:
    """Nothing has been counted since the last refresh, and the last one read every unit: the units need not be asked again."""
    held = previous.get("national") or {}
    votes = lambda block: {n: e["votes"] for n, e in (block.get("lists") or {}).items()}  # noqa: E731
    return bool(previous.get("unitsComplete") and previous.get("municipalities")) and held.get("stationsProcessed") == national["stationsProcessed"] and votes(held) == votes(national)


def build_round(client: rik.RikClient, round_id: int, election_type: int, name: str, ballot: dict, previous: dict, now: datetime) -> dict:
    out = {"roundId": round_id, "type": election_type, "name": name, "lists": [], "national": None, "municipalities": {}, "other": {}}
    if now < election_day_start():
        return out
    try:
        nat = client.results(round_id, election_type=election_type)
    except UNREADABLE:
        logger.warning("Serbia: RIK's national presidential figures could not be read", exc_info=True)
        return out
    if not nat.stations_processed:
        return out
    national = national_json(nat)
    if same_count(previous, national):
        municipalities, other, complete, whole = previous["municipalities"], previous.get("other") or {}, True, True
    else:
        municipalities, other, complete, whole = read_units(client, round_id, election_type, previous)
    electors = assembly_electors_elsewhere()
    other = {k: (v if v.get("electors") else {**v, "electors": electors.get(k, 0)}) for k, v in other.items()}
    out.update(lists=result_lists(nat, ballot), municipalities=municipalities, other=other, unitsComplete=complete)
    out["national"] = with_call_characterization(
        national, f"serbia_presidential_{round_id}", municipalities=municipalities if whole else None, other=other, previous=previous.get("national"), target="majority",
    )
    return out


def load_previous() -> dict:
    try:
        return json.loads(OUT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def build(client: rik.RikClient, previous: dict | None = None, now: datetime | None = None) -> dict:
    previous = load_previous() if previous is None else previous
    now = now or datetime.now(BELGRADE)
    prior = previous.get("round") or {}
    try:
        found = {k: v for k, v in client.presidential_rounds().items() if ELECTION_DATE[:4] in v[1]}
    except UNREADABLE:
        logger.warning("Serbia: RIK's list of elections could not be read", exc_info=True)
        found = {}
    if not found and prior.get("roundId"):
        found = {prior["roundId"]: (prior["type"], prior["name"])}  # a blank reply must not drop the round already known, nor its count
    ballot = previous.get("ballot") or {}
    round_data = None
    if found:
        round_id, (election_type, name) = sorted(found.items())[0]
        ballot = read_ballot(client, round_id, election_type, ballot, now)
        round_data = build_round(client, round_id, election_type, name, ballot, prior, now)
        if not round_data["national"] and prior.get("national"):
            round_data = prior  # a blank reply must never wipe a count already published
    candidates, final = candidates_from(ballot)
    counting = bool(round_data and round_data["national"])
    return vote_shares.restate({          # municipalities carried over from an earlier run are stated on the same base
        "status": "COUNTING" if counting else "SCHEDULED",
        "electionDate": ELECTION_DATE,
        "nominationDeadline": roster.NOMINATION_DEADLINE,
        "finalListDate": roster.FINAL_LIST_DATE,
        "ballotFinal": final,
        "candidates": candidates,
        "ballot": ballot,
        "sources": SOURCES,
        "round": round_data,
    })


def counting_window(now: datetime) -> bool:
    """From the close of polls (20:00) for two days: when the count moves quickly."""
    closes = election_day_start() + timedelta(hours=20)
    return closes <= now < closes + timedelta(days=2)


def main() -> bool:
    """Write the file. Returns True while a presidential count is in progress
    (the updater then polls quickly)."""
    data = build(rik.RikClient())
    atomic_write_json(OUT_PATH, data)
    approved = sum(1 for c in data["candidates"] if c["ballot"] == "APPROVED")
    print(f"Wrote serbia_presidential_results.json (status {data['status']}, {approved} approved of {len(data['candidates'])} candidates)")
    nat = (data["round"] or {}).get("national")
    if counting_window(datetime.now(BELGRADE)):
        return not nat or nat["stationsProcessed"] < nat["stationsTotal"]
    return bool(nat and nat["stationsProcessed"] < nat["stationsTotal"])


if __name__ == "__main__":
    main()
