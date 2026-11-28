"""Read-only, bounded election-day inventory discovery for 50 states and D.C."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/audits/us_readiness_2026-11-03"
BASE = "https://civicapi.org/api/v2/race/search"
DATE = "2026-11-03"


def fetch_state(state):
    rows, pages, ids = [], [], set()
    try:
        for number in range(20):
            params = {"country": "US", "province": state, "startDate": DATE,
                      "endDate": DATE, "limit": 1000, "offset": number * 1000}
            response = requests.get(BASE, params=params, timeout=(6, 30))
            response.raise_for_status()
            if len(response.content) > 15 * 1024 * 1024:
                raise ValueError("oversized inventory response")
            payload = response.json()
            batch = payload.get("races")
            if not isinstance(batch, list) or payload.get("offset") != params["offset"]:
                raise ValueError("invalid or ignored pagination")
            new_ids = {r["id"] for r in batch}
            if ids & new_ids or len(new_ids) != len(batch):
                raise ValueError("repeated inventory IDs; pagination incomplete")
            ids |= new_ids
            rows.extend(batch)
            pages.append({"url": response.url, "status": response.status_code, "count": len(batch),
                          "sha256": hashlib.sha256(response.content).hexdigest()})
            if len(batch) < 1000:
                break
        else:
            raise ValueError("pagination exceeded bounded audit limit")
        if any(r.get("country") != "US" or r.get("province") != state
               or not str(r.get("election_date", "")).startswith(DATE) for r in rows):
            raise ValueError("inventory includes wrong date/country/state")
        result = {"state": state, "complete_pagination": True, "pages": pages,
                  "races": rows, "types": dict(Counter(r.get("type") for r in rows)),
                  "scopes": dict(Counter(r.get("election_type") for r in rows))}
    except Exception as exc:
        result = {"state": state, "complete_pagination": False, "pages": pages,
                  "races": rows, "error": f"{type(exc).__name__}: {exc}"}
    result["checked_utc"] = datetime.now(timezone.utc).isoformat()
    (OUT / f"civic_all_{state}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return {k: v for k, v in result.items() if k != "races"} | {"race_count": len(rows)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    registry = json.loads((ROOT / "ingestion/us_2026_results_sources.json").read_text(encoding="utf-8"))
    states = [r["abbr"] for r in registry["jurisdictions"]]
    assert len(set(states)) == 51
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(fetch_state, state): state for state in states}
        for job in as_completed(jobs):
            result = job.result()
            results.append(result)
            print(result["state"], result["race_count"], result["complete_pagination"], result.get("error", ""), flush=True)
            (OUT / "civic_inventory_checks.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


def fetch_core(state):
    """Partition around the API's unstable pagination of very large local lists.

    Federal and statewide scopes are small. Legislature searches are separate
    because this API classifies individual legislative districts as Local.
    Never turn an incomplete broad list into a coverage claim.
    """
    parts = [("General", {"election_type": "General"}),
             ("Statewide", {"election_type": "Statewide"}),
             ("lower", {"query": "State House"}),
             ("upper", {"query": "State Senate"})]
    if state == "NE":
        parts.append(("unicameral", {"query": "Legislature"}))
    if state == "DC":
        parts.append(("mayor", {"query": "Mayor"}))
    rows, evidence = {}, []
    complete = True
    for label, extra in parts:
        params = {"country": "US", "province": state, "startDate": DATE, "endDate": DATE, "limit": 1000, **extra}
        try:
            response = requests.get(BASE, params=params, timeout=(6, 30))
            response.raise_for_status()
            payload = response.json()
            batch = payload["races"]
            if len(batch) >= 1000 or any(r.get("country") != "US" or r.get("province") != state
                    or not str(r.get("election_date", "")).startswith(DATE) for r in batch):
                raise ValueError("partition truncated or contains wrong identity")
            rows.update({r["id"]: r for r in batch})
            evidence.append({"partition": label, "count": len(batch), "url": response.url,
                             "sha256": hashlib.sha256(response.content).hexdigest()})
        except Exception as exc:
            complete = False
            evidence.append({"partition": label, "error": f"{type(exc).__name__}: {exc}"})
    result = {"state": state, "complete_partitions": complete, "partitions": evidence,
              "races": list(rows.values()), "checked_utc": datetime.now(timezone.utc).isoformat()}
    (OUT / f"civic_core_{state}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return {k: v for k, v in result.items() if k != "races"} | {"race_count": len(rows)}


def core_main():
    registry = json.loads((ROOT / "ingestion/us_2026_results_sources.json").read_text(encoding="utf-8"))
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(fetch_core, r["abbr"]) for r in registry["jurisdictions"]]
        for job in as_completed(jobs):
            result = job.result()
            results.append(result)
            print(result["state"], result["race_count"], result["complete_partitions"], flush=True)
            (OUT / "civic_core_checks.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    import sys
    core_main() if "--core" in sys.argv else main()
