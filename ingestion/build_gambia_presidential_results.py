"""Builds app/static/data/gambia_presidential_results.json for The Gambia's presidential election of Saturday 5 December 2026: one round, most votes wins.

Before polls close (17:00 GMT) the file holds the candidates, every constituency's registered voters and the 4 December 2021 result for comparison. After
that the count is read from The Standard's results file (app/services/gambia_standard_client.py; on the server, the copy the owner's laptop carries to it,
app/services/gambia_relay.py) and from The Alkamba Times' results desk (app/services/gambia_alkamba_client.py): a constituency takes whichever says more (a
whole result over a partial one, the larger of two partial counts), and The Standard's where both are whole. It is summed to
constituencies, the seven administrative areas and the country. A count stamped before polls close is ignored, and a failed or emptied read never blanks
results already held.

How the winner is decided (any one is enough):
  * every constituency has been declared;
  * the lead is larger than every voter registered in the constituencies still to report;
  * the app's arithmetic rule, or its vote projection (app/services/vote_projection.py) at its 99.5% threshold -- and the projection calls nothing until every
    area holding a tenth or more of the electorate has reported at least one constituency. The model's error widths are conservative defaults, not fitted to
    past Gambian elections.

A constituency is either whole or partial (only some of its polling centres in). "Expected vote in" counts a whole constituency's registered voters and, of a
partial one, the share its votes so far are of the votes expected there; expected votes are registered voters at the turnout of the whole constituencies in so
far (the 2021 national turnout until one is). A partial count is never treated as finished: for the arithmetic, every registered voter there who is not yet
in its figures may still be.

Usage:
  python -m ingestion.build_gambia_presidential_results
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.services import call_characterization as characterization
from app.services import gambia_alkamba_client as alkamba
from app.services import gambia_relay
from app.services import gambia_standard_client as standard
from app.services import vote_projection
from ingestion import batch_log, portrait_manifest
from ingestion import gambia_candidates as roster
from ingestion.atomic_write import atomic_write_json
from ingestion.build_gambia_baseline_2021 import AREA_OF, OUT_PATH as BASELINE_PATH, SOURCE_URL as BASELINE_SOURCE

logger = logging.getLogger(__name__)

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC / "gambia_presidential_results.json"
OFFICIAL_PATH = Path(__file__).resolve().parent / "gambia_iec_official.json"     # the Commission's own final results (IEC file, 53 constituencies)
SHAPES_PATH = STATIC / "gambia_constituencies.geojson"

POLLS_CLOSE = datetime.fromisoformat(roster.POLLS_CLOSE)
COUNT_WINDOW = timedelta(days=3)
BLOCK = 500                      # registered voters per "station" the projection treats as one unit of vote still to come
EXTRA_UNIT_SD = 0.15             # Gambian constituencies differ sharply from their neighbours: wider than the default for a vote not yet reported
MAJOR_AREA_SHARE = 0.10
HEARD_SHARE = 0.05               # of an area's electorate: partial counts amounting to less do not yet say how the area is voting
MAX_PARTIAL = 0.95               # a partial count is never taken to be further on than this
TURNOUT_SHARE = 0.05             # of the national register: until finished constituencies cover this much, turnout is taken from 2021, not from them
CONTEST = "gambia_presidential"
SOURCES = [
    "https://iec.gm/",
    standard.PAGE_URL,
    alkamba.PAGE_URL,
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


def measure(rows: list[dict], baseline: dict) -> None:
    """Gives every constituency `fraction` (how much of its expected vote is in) and `votesLeft` (None while nothing anywhere is in)."""
    whole = [r for r in rows if r["votes"] and not r["partial"] and r["registered"]]
    sampled = sum(r["registered"] for r in whole)
    if whole and sampled >= TURNOUT_SHARE * sum(r["registered"] for r in rows):
        turnout = min(1.0, sum(r["total"] for r in whole) / sampled)
    else:
        last = baseline["constituencies"].values()
        turnout = sum(r["cast"] for r in last) / sum(r["electorate"] for r in last)
    started = any(r["votes"] for r in rows)
    for r in rows:
        if not r["votes"]:
            r["fraction"] = 0.0
        elif not r["partial"]:
            r["fraction"] = 1.0
        else:
            r["fraction"] = round(min(MAX_PARTIAL, r["total"] / (r["registered"] * turnout)), 4) if r["registered"] else 0.0
        r["votesLeft"] = round(r["registered"] * (1 - r["fraction"]) * turnout) if started else None


def aggregate(units: list[dict]) -> dict:
    """The summed count of some constituencies, with how much of their electorate it covers."""
    ids = [c["id"] for c in roster.CANDIDATES]
    reporting = [u for u in units if u["votes"]]
    votes = {c: sum(u["votes"].get(c, 0) for u in reporting) for c in ids}
    total = sum(votes.values())
    registered = sum(u["registered"] for u in units)
    covered = sum(u["registered"] * u["fraction"] for u in units)
    most_outstanding = sum(0 if u["votes"] and not u["partial"] else max(0, u["registered"] - u["total"]) for u in units)
    return {
        "votes": votes, "total": total, "constituencies": len(units), "reporting": len(reporting), "partial": sum(1 for u in reporting if u["partial"]),
        "provisional": sum(1 for u in reporting if u["status"] == "provisional"), "declared": sum(1 for u in reporting if u["status"] == "declared"),
        "registered": registered, "registeredReporting": round(covered), "mostOutstanding": most_outstanding,
        "expectedFraction": round(covered / registered, 4) if registered else None,
        "votesLeft": sum(u["votesLeft"] for u in units) if reporting else None,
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
    outstanding = national["mostOutstanding"]                       # every voter not yet in a figure, partial constituencies included
    all_declared = national["declared"] == national["constituencies"]
    batches = batch_log.record_batch(CONTEST, f"{national['reporting']}:{national['total']}", state_dir=state_dir)
    fraction = national["expectedFraction"]
    common = dict(live=True, is_final=all_declared, counted_votes=national["total"], fraction_counted=fraction, batches=batches, contenders=len(national["votes"]))

    units = []
    for key, c in constituencies.items():
        done = max(1, round(c["registered"] * c["fraction"] / BLOCK)) if c["votes"] else 0
        units.append(vote_projection.ProjectionUnit(key, c["area"], c["votes"] or {}, done, max(done + (1 if c["partial"] else 0), round(c["registered"] / BLOCK), 1)))
    weight: dict[str, int] = {}
    covered: dict[str, float] = {}
    heard: set[str] = set()
    for c in constituencies.values():
        weight[c["area"]] = weight.get(c["area"], 0) + c["registered"]
        covered[c["area"]] = covered.get(c["area"], 0) + c["registered"] * c["fraction"]
        if c["votes"] and not c["partial"]:
            heard.add(c["area"])
    heard |= {a for a, n in weight.items() if covered[a] >= HEARD_SHARE * n > 0}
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
          state_dir: Path | None = None, official: dict | None = None) -> dict:
    """`registered` is each constituency's {registered, pollingCentres} as last read, used when there is no feed to say."""
    names = constituency_names() if names is None else names
    closed = now >= POLLS_CLOSE
    held = previous.get("constituencies") or {}
    publishers = list(feed.publishers) if feed else []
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
            "status": "awaiting", "updatedAt": None, "votes": None, "total": 0, "partial": False, "note": None,
        }
        count = usable.constituencies[key] if usable else None
        # figures already held from a source that was not read this time stay, unless what was read says at least as much
        unread = closed and bool(kept.get("votes")) and (not usable or kept.get("publisher") not in [name for name, _page in publishers])
        if count and count.votes and not (unread and rank(kept["votes"], kept.get("partial", False)) > rank(count.votes, count.partial)):
            row.update(status=count.status, updatedAt=count.updated_at, votes=count.votes, total=sum(count.votes.values()), publisher=count.publisher,
                       partial=count.partial, note=count.note)
        elif unread:
            row.update(status=kept["status"], updatedAt=kept.get("updatedAt"), votes=kept["votes"], total=kept["total"], publisher=kept.get("publisher"),
                       partial=kept.get("partial", False), note=kept.get("note"))
        row["id"] = key
        final = ((official or {}).get("constituencies") or {}).get(key)
        if final:                                   # the authority's figures are what is posted, whatever a newspaper's copy of them says
            row.update(status="declared", votes=dict(final), total=sum(final.values()), publisher=official["authority"], partial=False, note=None)
        constituencies[key] = row

    measure(list(constituencies.values()), baseline)
    national = aggregate(list(constituencies.values()))
    areas = {}
    for area, label in roster.AREAS.items():
        areas[area] = {"name": label, **aggregate([c for c in constituencies.values() if c["area"] == area])}
        areas[area]["leader"] = leader_of(areas[area]["votes"])
    call(national, constituencies, (previous.get("national") or {}).get("projection"), state_dir)
    for row in constituencies.values():
        del row["id"]
    status = "SCHEDULED" if not national["reporting"] else "FINAL" if national["declared"] == national["constituencies"] else "COUNTING"
    used = [(name, page) for name, page in (standard.PUBLISHER, alkamba.PUBLISHER) if any(r.get("publisher") == name for r in constituencies.values())]
    credit = used or publishers or [standard.PUBLISHER, alkamba.PUBLISHER]
    source = "Constituency results as declared to the Independent Electoral Commission, read from " + " and ".join(name for name, _page in credit)
    if official:
        source, credit = f"{official['authority']}: {official['title']} (official final results)", [(official["authority"], official["source"])]
    return {
        "status": status,
        "electionDate": roster.ELECTION_DATE,
        "pollsClose": roster.POLLS_CLOSE,
        "source": source,
        "sourceUrl": credit[0][1],
        "sources": SOURCES,
        "updatedAt": ((usable.last_result_at if usable else None) or previous.get("updatedAt")) if national["reporting"] else None,
        "withheld": usable.withheld if usable else [],
        "candidates": candidate_rows(),
        "national": national,
        "areas": areas,
        "constituencies": constituencies,
        "previous": before,
    }


def rank(votes: dict | None, partial: bool) -> tuple[int, int]:
    """How much a constituency's figures say: a whole result over a partial one over nothing, and the larger of two partial counts."""
    if not votes:
        return 0, 0
    return (1, sum(votes.values())) if partial else (2, 0)


def merge(first: standard.Feed | None, second: standard.Feed | None) -> standard.Feed | None:
    """One count from the two readings. For each constituency a whole result outranks a partial one and a partial one nothing; between two partial counts the
    larger; between two whole results the first source's."""
    if not first or not second:
        return first or second

    constituencies = {key: max((row, second.constituencies[key]), key=lambda c: rank(c.votes, c.partial)) for key, row in first.constituencies.items()}
    differ = sorted(key for key, row in first.constituencies.items()
                    if row.votes and not row.partial and (other := second.constituencies[key]).votes and not other.partial and other.votes != row.votes)
    if differ:
        logger.warning("The sources give different whole results for %s; %s is shown", ", ".join(differ), first.publishers[0][0])
    stamps = [s for s in (first.last_result_at, second.last_result_at) if s]
    return standard.Feed(first.generated_at, max(stamps, default=None), constituencies,
                         sorted(k for k in {*first.withheld, *second.withheld} if not constituencies[k].votes), first.publishers + second.publishers)


def read_standard() -> standard.Feed | None:
    try:
        return standard.parse(standard.fetch(), candidate_ids={c["id"] for c in roster.CANDIDATES}, constituency_ids=set(AREA_OF))
    except standard.Refused as refusal:
        logger.info("%s", refusal)
    except Exception:
        logger.warning("The Standard's results file could not be read", exc_info=True)
    return None


def read_alkamba(registered: dict[str, tuple[int, int | None]]) -> standard.Feed | None:
    try:
        return alkamba.parse(*alkamba.fetch(), registered=registered)
    except Exception:
        logger.warning("The Alkamba Times' results desk could not be read", exc_info=True)
    return None


def read_feed(previous: dict) -> standard.Feed | None:
    first = read_standard() or gambia_relay.read(candidate_ids={c["id"] for c in roster.CANDIDATES}, constituency_ids=set(AREA_OF), now=datetime.now(timezone.utc))
    if first:
        registered = {key: (row.registered, row.polling_centres) for key, row in first.constituencies.items()}
    else:
        registered = {key: (row.get("registered", 0), row.get("pollingCentres")) for key, row in (previous.get("constituencies") or {}).items()}
    second = read_alkamba(registered) if set(registered) == set(AREA_OF) else None
    return merge(first, second)


def counting_window(now: datetime) -> bool:
    return POLLS_CLOSE <= now < POLLS_CLOSE + COUNT_WINDOW


def main() -> bool:
    """Write the file. Returns True while the count is in progress (the updater then reads every minute)."""
    now = datetime.now(timezone.utc)
    previous = load_json(OUT_PATH)
    feed = read_feed(previous)
    if feed is None and not previous:
        raise RuntimeError("no results file could be read and none is held yet")
    data = build(feed, previous, load_json(BASELINE_PATH), {}, now, official=load_json(OFFICIAL_PATH) or None)
    if data != previous:
        atomic_write_json(OUT_PATH, data)
    nat = data["national"]
    print(f"gambia_presidential_results.json: {data['status']}, {nat['reporting']} of {nat['constituencies']} constituencies, {nat['total']:,} votes")
    return data["status"] != "FINAL" and counting_window(now)


if __name__ == "__main__":
    main()
