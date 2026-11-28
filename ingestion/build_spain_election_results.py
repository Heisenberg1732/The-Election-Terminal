"""Build the pre-results Spain 2026 Congress/Senate shell.

The November 29 election and Congress's 52 seat magnitudes were verified
against BOE-A-2026-20742 on November 9. Votes stay null until a verified
public live adapter supplies them. The source watcher is discovery only.

This command recreates a pre-election shell: do not run it over live counts.
It reads the existing province/Senate geometries and the sourced decree
allocation file, preserving this program's established static JSON schema.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app.services import call_characterization as characterization
from app.services import spain_client as client
from app.services import spain_projection
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
SCHEMA_VERSION = 1


def _load_provinces_geojson() -> dict:
    path = STATIC_DATA_DIR / "spain_provinces.geojson"
    if not path.exists():
        raise RuntimeError(
            "spain_provinces.geojson does not exist yet -- run "
            "`python -m ingestion.build_spain_boundaries` first; this script "
            "reads that file's own real province list rather than duplicating it."
        )
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _senate_constituencies() -> dict:
    """The 60 Senate constituencies (see ingestion/build_spain_senate_boundaries.py) with their fixed seat counts and no results: the seats per constituency are constitutional (art. 69), unlike
    Congress's, so they are carried here; votes and candidates stay null/empty until a real count or nomination list exists."""
    path = STATIC_DATA_DIR / "spain_senate_constituencies.geojson"
    if not path.exists():
        return {}
    features = json.loads(path.read_text(encoding="utf-8"))["features"]
    return {
        f["id"]: {
            "name": f["properties"]["name"], "seats": f["properties"]["seats"], "kind": f["properties"]["kind"], "provinceId": f["properties"]["provinceId"],
            "candidates": [], "votes": None, "countedUnits": None, "totalUnits": None, "certified": False,
        }
        for f in features
    }


def build_results_json() -> dict:
    provinces_geojson = _load_provinces_geojson()
    allocation=json.loads((STATIC_DATA_DIR/'spain_congress_magnitudes_2026.json').read_text(encoding='utf-8'))
    magnitudes=allocation['provinces']
    ids={f['properties']['id'] for f in provinces_geojson['features']}
    if (allocation.get('electionDate')!=client.ELECTION_DATE.isoformat()
        or allocation.get('sourceUrl')!=client.DECREE_URL or set(magnitudes)!=ids
        or any(type(v.get('seats')) is not int or v['seats']<1 for v in magnitudes.values())
        or sum(v['seats'] for v in magnitudes.values())!=client.CONGRESS_TOTAL_SEATS):
        raise ValueError('Spain Congress decree allocations missing or invalid')
    congress_provinces = {
        feature["properties"]["id"]: {
            "name": feature["properties"]["name"],
            # Exact allocation from the verified convocation decree annex.
            "seatMagnitude": magnitudes[feature['properties']['id']]['seats'],
            "parties": [],
            "votes": None,
            "blankBallots": None,
            "invalidBallots": None,
            "electorate": None,
            "turnout": None,
            "countedUnits": None,
            "totalUnits": None,
            "certified": False,
        }
        for feature in provinces_geojson["features"]
    }

    return {
        "meta": {
            "schemaVersion": SCHEMA_VERSION,
            "electionId": "spain-2026-general",
            "electionDate": client.ELECTION_DATE.isoformat(),
            # A decreed election is still not a live results feed.
            "status": client.ELECTION_STATUS,
            "sourceUrls": [
                client.DECREE_URL,
                client.SENATE_REFORM_URL,
                "https://www.lamoncloa.gob.es/presidente/intervenciones/paginas/2026/20260905-sanchez-decl-inst-convocatoria-elecciones.aspx",
                "https://www.boe.es/buscar/act.php?id=BOE-A-1985-11672",
            ],
            "decreeVerifiedOn": allocation['verifiedOn'],
            "fetchedAt": datetime.now(timezone.utc).isoformat(),
            "pollOpenLocal": client.POLL_OPEN_LOCAL.isoformat(),
            "pollCloseLocal": client.POLL_CLOSE_LOCAL.isoformat(),
            "timezones": [client.MAINLAND_TIMEZONE, client.CANARY_TIMEZONE],
        },
        "congress": {
            "totalSeats": client.CONGRESS_TOTAL_SEATS,
            "majoritySeats": client.CONGRESS_MAJORITY_SEATS,
            "constituencyCount": client.CONGRESS_CONSTITUENCY_COUNT,
            "thresholdPct": client.CONGRESS_THRESHOLD_PCT,
            "parties": [],
            "provinces": congress_provinces,
        },
        "senate": {
            # Separate candidate-based Senate constituencies, not Congress lists.
            "electedSeatsTotal": client.SENATE_ELECTED_SEATS_TOTAL,
            "constituencyCount": client.SENATE_CONSTITUENCY_COUNT,
            "constituencies": _senate_constituencies(),
        },
    }


def with_seat_projection(results: dict, previous: dict | None = None) -> dict:
    """Adds `seatProjection`, `projection` (the call for the party with the most seats) and `callCharacterization` to `congress` once the provinces carry a live count (a seat magnitude, party votes
    and counting progress for every one of them -- see app/services/spain_projection.py). Until a results feed fills those fields this leaves the file as it was: nothing is projected from
    an empty count."""
    congress = results["congress"]
    block = spain_projection.project_congress(congress["provinces"])
    if block is None:
        return results
    provinces = congress["provinces"].values()
    counted, total = sum(p["countedUnits"] for p in provinces), sum(p["totalUnits"] for p in provinces)
    valid = sum(party["votes"] for p in provinces for party in p["parties"] if party.get("votes") is not None)
    fraction = counted / total if total else None
    common = dict(live=counted > 0, is_final=block["final"], counted_votes=valid, fraction_counted=fraction, batches=None, contenders=len(block["lists"]))
    early = characterization.characterize(called=False, **common)
    call = spain_projection.largest_party_call(block, too_early=bool(early and early.state == characterization.TOO_EARLY), previous=(previous or {}).get("congress", {}).get("projection"))
    congress["seatProjection"] = block
    congress["projection"] = call
    congress["callCharacterization"] = characterization.as_json(characterization.characterize(called=bool(call and call["state"] == "PROJECTED"), **common))
    return results


def build_and_write_all() -> dict:
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    out_path = STATIC_DATA_DIR / "spain_election_results.json"
    if out_path.exists():
        previous = json.loads(out_path.read_text(encoding="utf-8"))
        if (previous.get('meta', {}).get('status') in {'COUNTING', 'FINAL'}
                or any(previous.get(c, {}).get('votes') for c in ('congress', 'senate'))):
            raise ValueError('Refusing to replace live Spain returns with an empty election shell')
    results_json = build_results_json()
    results_json = with_seat_projection(results_json)
    atomic_write_json(out_path, results_json)
    print(
        f"Wrote spain_election_results.json "
        f"({len(results_json['congress']['provinces'])} Congress provinces, status={results_json['meta']['status']})"
    )
    return results_json


if __name__ == "__main__":
    build_and_write_all()
