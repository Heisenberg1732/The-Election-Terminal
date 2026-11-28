"""Archive production/date/candidate/locality evidence; never writes app data."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/audits/us_readiness_2026-11-03"
DETAILS = OUT / "source_details"
_lock = threading.Lock()
_next_request = 0.0


def one(record):
    global _next_request
    rid = record["source"]["id"]
    path = DETAILS / f"{rid}.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        with _lock:
            delay = max(0, _next_request - time.monotonic())
            _next_request = max(_next_request, time.monotonic()) + .2
        if delay:
            time.sleep(delay)
        try:
            response = requests.get(f"https://civicapi.org/api/v2/race/{rid}", timeout=(6, 25))
            response.raise_for_status()
            if len(response.content) > 15*1024*1024:
                raise ValueError("oversized detail response")
            data = response.json()
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            return {"source_id": rid, "state": record["state"], "verified": False, "error": f"{type(exc).__name__}: {exc}"}
    row = record["source"]
    valid = (data.get("test_data") is False and data.get("country") == "US"
             and data.get("province") == record["state"] and str(data.get("election_date", "")).startswith("2026-11-03")
             and data.get("election_type") == row["type"] and data.get("election_scope") == row["election_type"]
             and data.get("election_name") == row["election_name"] and isinstance(data.get("candidates"), list) and bool(data["candidates"]))
    return {"source_id": rid, "state": record["state"], "verified": valid,
            "candidates": len(data.get("candidates", [])), "regions": len(data.get("region_results") or {}),
            "test_data": data.get("test_data"), "checked_utc": datetime.now(timezone.utc).isoformat()}


def main():
    DETAILS.mkdir(parents=True, exist_ok=True)
    rows = json.loads((OUT / "classified_inventory.json").read_text(encoding="utf-8"))["records"]
    # Major races first, then legislative records. Only four active downloads,
    # with a global five-per-second start budget and bounded request timeouts.
    rows.sort(key=lambda r: r["target"]["office_type"].startswith("STATE_"))
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(one, row) for row in rows]
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            if len(results) % 50 == 0 or not result["verified"] or len(results) == len(rows):
                print(len(results), "/", len(rows), "verified", sum(r["verified"] for r in results), result.get("error", ""), flush=True)
                (OUT / "detail_preflight.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
