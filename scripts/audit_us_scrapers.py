"""Read-only 51-jurisdiction scraper audit; never publishes election results.

Run: python -B -m scripts.audit_us_scrapers [--probe]
Network checks identify reachable discovery pages, not election-night readiness.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

import requests

from app.services import results_provider as rp
from app.services import enhanced_voting_client
from app.services.ncsbe_client import NcsbeResultsProvider

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/audits/us_scrapers_2026-11-02"
DATE = "2026-11-03"
OFFICES = ("SENATE", "HOUSE", "HOUSE_SPECIAL", "GOVERNOR", "LIEUTENANT_GOVERNOR", "ATTORNEY_GENERAL",
           "SECRETARY_OF_STATE", "OTHER_STATEWIDE", "BALLOT_MEASURE", "STATE_HOUSE", "STATE_LEG_UPPER", "STATE_LEG_LOWER")


def inventory():
    db = sqlite3.connect(f"file:{(ROOT / 'data/election.db').as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    registry = json.loads((ROOT / "ingestion/us_2026_results_sources.json").read_text(encoding="utf-8"))
    races = [dict(row) for row in db.execute("""
        SELECT r.id, r.election_type, r.party, r.status, o.state_fips, o.type, o.district, o.title,
            (SELECT count(*) FROM candidates c WHERE c.race_id=r.id AND c.withdrawn=0) AS active_candidates
        FROM races r JOIN offices o ON o.id=r.office_id WHERE r.election_date=?
        ORDER BY o.state_fips,o.type,o.district,r.id
    """, (DATE,))]
    by_state = defaultdict(list)
    for race in races:
        by_state[race["state_fips"]].append(race)
    closes = defaultdict(list)
    for row in db.execute("SELECT * FROM poll_closes WHERE election_date=?", (DATE,)):
        closes[row["state_fips"]].append(dict(row))
    ev = [dict(row) for row in db.execute("SELECT * FROM enhanced_voting_elections")]
    clarity = [dict(row) for row in db.execute("SELECT * FROM clarity_elections")]
    providers = []
    for cls in [NcsbeResultsProvider, *[c for c in vars(rp).values() if isinstance(c, type) and issubclass(c, rp.ResultsProvider)]]:
        if cls.__name__ in {p["name"] for p in providers}:
            continue
        providers.append({"name": cls.__name__, "general_enabled": cls.GENERAL_ELECTION_READY,
                          "fixed_states": sorted(cls.STATE_FIPS_COVERAGE) if cls.STATE_FIPS_COVERAGE else None})
    ev_offices = {t.value for t in enhanced_voting_client._OFFICE_KEYWORDS}
    routes = {
        "37": {"NcsbeResultsProvider": {"SENATE", "HOUSE", "STATE_LEG_UPPER", "STATE_LEG_LOWER", "BALLOT_MEASURE"}},
        "13": {"GeorgiaResultsProvider": ev_offices | {"HOUSE_SPECIAL"}},
        "09": {"ConnecticutResultsProvider": set()},           # election selector only accepts party primaries
        "40": {"OklahomaResultsProvider": {"BALLOT_MEASURE"}},  # candidate races reject party=None
        "44": {"RhodeIslandV2ResultsProvider": set()},          # all general races reject party=None
    }
    for fips in {row["state_fips"] for row in ev}:
        routes.setdefault(fips, {})["EnhancedVotingResultsProvider"] = ev_offices
    jurisdictions = []
    for entry in registry["jurisdictions"]:
        fips = entry["fips"]
        state_races = by_state[fips]
        general = [r for r in state_races if r["election_type"] == "GENERAL"]
        counts = Counter(r["type"] for r in general)
        candidates_missing = [r["id"] for r in general if r["active_candidates"] == 0]
        active_routes = routes.get(fips, {})
        supported = set().union(*active_routes.values()) if active_routes else set()
        office_status = {office: {"loaded_races": counts[office],
            "routing": "POTENTIAL_UNVERIFIED" if office in supported else "NO_GENERAL_ROUTE",
            "note": "No loaded race does not establish that this office is not on the ballot." if not counts[office] else ""}
            for office in OFFICES}
        jurisdictions.append({"abbr": entry["abbr"], "fips": fips, "name": entry["name"],
            "discovery_url": entry["authority"]["discovery_url"], "registry_readiness": entry["readiness"],
            "registry_evidence": entry.get("evidence", []), "general_race_count": len(general),
            "nov3_stages": dict(Counter(r["election_type"] for r in state_races)), "office_counts": dict(counts),
            "general_routes": {name: sorted(offices) for name, offices in active_routes.items()},
            "offices": office_status, "general_races_without_candidates": candidates_missing,
            "poll_closes": closes[fips],
            "configured_ev": [e for e in ev if e["state_fips"] == fips],
            "configured_clarity": [c for c in clarity if c["state_fips"] == fips],
            "potentially_routable_loaded_races": sum(r["type"] in supported for r in general),
            "loaded_races_without_general_route": [r["id"] for r in general if r["type"] not in supported],
            "races": state_races})
    db.close()
    assert len(jurisdictions) == len({s["abbr"] for s in jurisdictions}) == 51
    return {"checked_utc": datetime.now(timezone.utc).isoformat(), "election_date": DATE,
            "database_mode": "read-only", "ap_key_present": bool(os.environ.get("AP_ELECTIONS_API_KEY")),
            "providers": providers, "jurisdictions": jurisdictions,
            "limits": ["Routing potential is not a live-source or contest-mapping verification.",
                       "Candidate roster and applicable-offices completeness need official ballot comparison.",
                       "No future election-night update can be measured before it happens."]}


def probe(url):
    start = time.monotonic()
    evidence = {"url": url, "checked_utc": datetime.now(timezone.utc).isoformat(), "purpose": "discovery_only"}
    try:
        with requests.get(url, timeout=(5, 12), headers={"User-Agent": "ElectionTerminal/1.0 source-readiness audit"}, stream=True) as response:
            chunks, length = [], 0
            for chunk in response.iter_content(65536):
                chunks.append(chunk)
                length += len(chunk)
                if length >= 2 * 1024 * 1024:
                    break
            payload = b"".join(chunks)
            evidence.update(status=response.status_code, final_url=response.url,
                content_type=response.headers.get("content-type"), bytes_read=len(payload),
                sha256=hashlib.sha256(payload).hexdigest())
    except requests.RequestException as exc:
        evidence.update(status=None, error=f"{type(exc).__name__}: {exc}")
    evidence["elapsed_seconds"] = round(time.monotonic() - start, 3)
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    data = inventory()
    (OUT / "inventory.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    if args.probe:
        evidence = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            todo = {pool.submit(probe, s["discovery_url"]): s["abbr"] for s in data["jurisdictions"]}
            for job in as_completed(todo):
                abbr = todo[job]
                evidence[abbr] = job.result()
                print(f"{abbr}: discovery HTTP {evidence[abbr].get('status')} ({len(evidence)}/51)", flush=True)
                (OUT / "discovery_probes.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    with (OUT / "coverage_matrix.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["state", "office", "loaded_nov3_general_races", "routing", "potential_adapters", "official_discovery_url"])
        for state in data["jurisdictions"]:
            for office, status in state["offices"].items():
                adapters = [name for name, offices in state["general_routes"].items() if office in offices]
                writer.writerow([state["abbr"], office, status["loaded_races"], status["routing"], "; ".join(adapters), state["discovery_url"]])
    print(json.dumps({"jurisdictions": 51, "loaded_general_races": sum(s["general_race_count"] for s in data["jurisdictions"]),
        "states_with_any_potential_general_route": [s["abbr"] for s in data["jurisdictions"] if any(s["general_routes"].values())],
        "potentially_routable_loaded_races": sum(s["potentially_routable_loaded_races"] for s in data["jurisdictions"]),
        "races_without_active_candidates": sum(len(s["general_races_without_candidates"]) for s in data["jurisdictions"])}), flush=True)


if __name__ == "__main__":
    main()
