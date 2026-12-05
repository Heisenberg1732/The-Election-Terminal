"""Builds app/static/data/gambia_presidential_results.json for The Gambia's presidential election of Saturday 5 December 2026: one round, most votes wins.

Before polls close (17:00 GMT) the file holds the candidates, every constituency's registered voters and the 4 December 2021 result for comparison. After
that the count is read from The Standard's results file (app/services/gambia_standard_client.py) and summed to constituencies, the seven administrative areas
and the country. A count stamped before polls close is ignored, and a failed or emptied fetch never blanks results already held.

How the winner is decided (any one is enough):
  * every constituency has been declared;
  * the lead is larger than every voter registered in the constituencies still to report;
  * the app's arithmetic rule, or its vote projection (app/services/vote_projection.py) at its 99.5% threshold -- and the projection calls nothing until every
    area holding a tenth or more of the electorate has reported at least one constituency. The model's error widths are conservative defaults, not fitted to
    past Gambian elections.

"Expected vote in" is the share of registered voters living in the constituencies that have reported; the votes still to come are those voters at the turnout
seen so far.

Usage:
  python -m ingestion.build_gambia_presidential_results
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.services import call_characterization as characterization
from app.services import gambia_standard_client as standard
from app.services import vote_projection
from ingestion import batch_log, portrait_manifest
from ingestion import gambia_candidates as roster
from ingestion.atomic_write import atomic_write_json
from ingestion.build_gambia_baseline_2021 import AREA_OF, OUT_PATH as BASELINE_PATH, SOURCE_URL as BASELINE_SOURCE

logger = logging.getLogger(__name__)

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC / "gambia_presidential_results.json"
SHAPES_PATH = STATIC / "gambia_constituencies.geojson"

POLLS_CLOSE = datetime.fromisoformat(roster.POLLS_CLOSE)
COUNT_WINDOW = timedelta(days=3)
BLOCK = 500                      # registered voters per "station" the projection treats as one unit of vote still to come
EXTRA_UNIT_SD = 0.15             # Gambian constituencies differ sharply from their neighbours: wider than the default for a vote not yet reported
MAJOR_AREA_SHARE = 0.10
CONTEST = "gambia_presidential"
SOURCES = [
    "https://iec.gm/",
    standard.PAGE_URL,
    BASELINE_SOURCE,
]


def candidate_rows() -> list[dict]:
    return [{**c, "incumbent": bool(c.get("incumbent")), "photo": portrait_manifest.canonical_for(c["name"])} for c in roster.CANDIDATES]


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def constituency_names() -> dict[str, str]:
    return {f["properties"]["id"]: f["properties"]["name"] for f in load_json(SHAPES_PATH).get("features", [])}


def previous_election(baseline: dict) -> dict:
    """The 2021 result at the three levels the map draws."""
    rows = baseline["constituencies"]

    def summed(keys) -> dict:
        votes: dict[str, int] = {}
        for key in keys:
            for candidate, n in rows[key]["votes"].items():
                votes[candidate] = votes.get(candidate, 0) + n
        return {"votes": votes, "total": sum(votes.values()), "registered": sum(rows[k]["electorate"] for k in keys)}

    return {
        "label": "4 December 2021",
        "date": baseline["electionDate"],
        "source": baseline["source"],
        "candidates": roster.PREVIOUS_CANDIDATES,
        "national": summed(rows),
        "areas": {area: summed([k for k in rows if AREA_OF[k] == area]) for area in roster.AREAS},
        "constituencies": {k: summed([k]) for k in sorted(rows)},
    }


def aggregate(units: list[dict]) -> dict:
    """The summed count of some constituencies, with how much of their electorate it covers."""
    ids = [c["id"] for c in roster.CANDIDATES]
    reporting = [u for u in units if u["votes"]]
    votes = {c: sum(u["votes"].get(c, 0) for u in reporting) for c in ids}
    total = sum(votes.values())
    registered = sum(u["registered"] for u in units)
    covered = sum(u["registered"] for u in reporting)
    if not reporting:
        left = None
    else:
        left = round((registered - covered) * total / covered) if covered else None
    return {
        "votes": votes, "total": total, "constituencies": len(units), "reporting": len(reporting),
        "provisional": sum(1 for u in reporting if u["status"] == "provisional"), "declared": sum(1 for u in reporting if u["status"] == "declared"),
        "registered": registered, "registeredReporting": covered,
        "expectedFraction": round(covered / registered, 4) if registered else None, "votesLeft": left,
    }


def leader_of(votes: dict[str, int]) -> str | None:
    return max(votes, key=votes.get) if votes and sum(votes.values()) > 0 else None


def call(national: dict, constituencies: dict, previous_projection: dict | None, state_dir: Path | None = None) -> dict:
    """Adds winner / projection / callCharacterization to the national block."""
    national.update(winner=None, projection=None, callCharacterization=None)
    if not national["reporting"]:
        return national
    ranked = sorted(national["votes"].values(), reverse=True)
    lead = ranked[0] - ranked[1]
    outstanding = national["registered"] - national["registeredReporting"]
    all_declared = national["declared"] == national["constituencies"]
    batches = batch_log.record_batch(CONTEST, f"{national['reporting']}:{national['total']}", state_dir=state_dir)
    fraction = national["expectedFraction"]
    common = dict(live=True, is_final=all_declared, counted_votes=national["total"], fraction_counted=fraction, batches=batches, contenders=len(national["votes"]))

    units = [
        vote_projection.ProjectionUnit(key, c["area"], c["votes"] or {}, max(1, round(c["registered"] / BLOCK)) if c["votes"] else 0, max(1, round(c["registered"] / BLOCK)))
        for key, c in constituencies.items()
    ]
    weight: dict[str, int] = {}
    heard: set[str] = set()
    for c in constituencies.values():
        weight[c["area"]] = weight.get(c["area"], 0) + c["registered"]
        if c["votes"]:
            heard.add(c["area"])
    unheard = [a for a, n in weight.items() if n >= MAJOR_AREA_SHARE * national["registered"] and a not in heard]
    early = characterization.characterize(called=False, **common)
    projection = vote_projection.decide(
        vote_projection.project(units, national["votes"], extra_unit_sd=EXTRA_UNIT_SD),
        previous=previous_projection,
        too_early=bool(unheard) or bool(early and early.state == characterization.TOO_EARLY),
    )
    national["projection"] = projection

    basis = None
    if all_declared and lead > 0:
        basis = "declared"
    elif lead > outstanding:
        basis = "unreachable"
    elif projection and projection["state"] == "PROJECTED":
        basis = "model"
    elif not unheard and characterization.leader_decided(list(national["votes"].values()), fraction):
        basis = "arithmetic"
    if basis:
        candidate = projection["candidate"] if basis == "model" else leader_of(national["votes"])
        national["winner"] = {"candidate": candidate, "basis": basis}
    national["callCharacterization"] = characterization.as_json(characterization.characterize(called=bool(basis), **common))
    return national


def build(feed: standard.Feed | None, previous: dict, baseline: dict, registered: dict[str, dict], now: datetime, *, names: dict[str, str] | None = None,
          state_dir: Path | None = None) -> dict:
    """`registered` is each constituency's {registered, pollingCentres} as last read, used when there is no feed to say."""
    names = constituency_names() if names is None else names
    closed = now >= POLLS_CLOSE
    held = previous.get("constituencies") or {}
    held_reporting = (previous.get("national") or {}).get("reporting", 0)
    usable = feed if feed and closed else None
    if usable and held_reporting and not any(c.votes for c in usable.constituencies.values()):
        logger.warning("The results file came back empty after %s constituencies had reported; keeping the last count", held_reporting)
        usable = None
    before = previous_election(baseline)
    constituencies = {}
    for key in sorted(AREA_OF):
        live = feed.constituencies[key] if feed else None
        kept = held.get(key) or registered.get(key) or {}
        row = {
            "name": names.get(key, key.replace("-", " ").title()), "area": AREA_OF[key],
            "registered": live.registered if live else kept.get("registered", 0),
            "pollingCentres": live.polling_centres if live else kept.get("pollingCentres"),
            "status": "awaiting", "updatedAt": None, "votes": None, "total": 0,
        }
        if usable:
            count = usable.constituencies[key]
            if count.votes:
                row.update(status=count.status, updatedAt=count.updated_at, votes=count.votes, total=sum(count.votes.values()))
        elif closed and kept.get("votes"):
            row.update(status=kept["status"], updatedAt=kept.get("updatedAt"), votes=kept["votes"], total=kept["total"])
        row["id"] = key
        constituencies[key] = row

    national = aggregate(list(constituencies.values()))
    areas = {}
    for area, label in roster.AREAS.items():
        areas[area] = {"name": label, **aggregate([c for c in constituencies.values() if c["area"] == area])}
        areas[area]["leader"] = leader_of(areas[area]["votes"])
    call(national, constituencies, (previous.get("national") or {}).get("projection"), state_dir)
    for row in constituencies.values():
        del row["id"]
    status = "SCHEDULED" if not national["reporting"] else "FINAL" if national["declared"] == national["constituencies"] else "COUNTING"
    return {
        "status": status,
        "electionDate": roster.ELECTION_DATE,
        "pollsClose": roster.POLLS_CLOSE,
        "source": "Constituency results as declared to the Independent Electoral Commission, read from The Standard (standard.gm)",
        "sourceUrl": standard.PAGE_URL,
        "sources": SOURCES,
        "updatedAt": (usable.last_result_at if usable else previous.get("updatedAt")) if national["reporting"] else None,
        "withheld": usable.withheld if usable else [],
        "candidates": candidate_rows(),
        "national": national,
        "areas": areas,
        "constituencies": constituencies,
        "previous": before,
    }


def read_feed() -> standard.Feed | None:
    try:
        return standard.parse(standard.fetch(), candidate_ids={c["id"] for c in roster.CANDIDATES}, constituency_ids=set(AREA_OF))
    except Exception:
        logger.warning("The Standard's results file could not be read; keeping what is held", exc_info=True)
        return None


def counting_window(now: datetime) -> bool:
    return POLLS_CLOSE <= now < POLLS_CLOSE + COUNT_WINDOW


def main() -> bool:
    """Write the file. Returns True while the count is in progress (the updater then reads every minute)."""
    now = datetime.now(timezone.utc)
    previous = load_json(OUT_PATH)
    feed = read_feed()
    if feed is None and not previous:
        raise RuntimeError("no results file could be read and none is held yet")
    data = build(feed, previous, load_json(BASELINE_PATH), {}, now)
    if data != previous:
        atomic_write_json(OUT_PATH, data)
    nat = data["national"]
    print(f"gambia_presidential_results.json: {data['status']}, {nat['reporting']} of {nat['constituencies']} constituencies, {nat['total']:,} votes")
    return data["status"] != "FINAL" and counting_window(now)


if __name__ == "__main__":
    main()
