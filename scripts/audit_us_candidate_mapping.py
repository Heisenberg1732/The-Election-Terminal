"""Compare archived official general choices to required database identifiers."""
from collections import defaultdict
import json
import sqlite3

from app.services import enhanced_voting_client as ev, ncsbe_client as nc
from scripts.audit_us_scrapers import OUT, ROOT


def main():
    checks = json.loads((OUT / "general_feed_checks.json").read_text(encoding="utf-8"))
    db = sqlite3.connect(f"file:{(ROOT / 'data/election.db').as_posix()}?mode=ro", uri=True)
    by_race = defaultdict(list)
    for rid, name in db.execute("select race_id,name from candidates where withdrawn=0"):
        by_race[rid].append(name)
    records = []
    for state in ("VA", "WA", "UT", "NC"):
        source = next(e for e in checks if e["state"] == state)
        matches = source.get("contest_matches", [])
        if state == "NC":
            parsed = nc.parse_precinct_zip((OUT / "NC_precinct_results.zip").read_bytes())
        else:
            payload = json.loads((OUT / f"{state}_items.json").read_text(encoding="utf-8"))
            items = payload["data"] if isinstance(payload, dict) else payload
        for match in matches:
            if state == "NC":
                contest = parsed.contests.get(match.get("contest_name"))
                if not contest:
                    continue
                names = {nc.MEASURE_CHOICES.get(n, n) if match["office"] == "BALLOT_MEASURE" else n for n, party in contest.choices}
            else:
                contest = next((i for i in items if i["id"] == match.get("contest_id")), None)
                if not contest:
                    continue
                names = {r.name for r in ev.contest_to_results(contest)}
            expected = set(by_race[match["race_id"]])
            records.append({"state": state, "race_id": match["race_id"], "office": match["office"],
                "db_missing_from_source": sorted(expected - names), "source_not_in_db": sorted(names - expected),
                "exact_matches": len(expected & names)})
    db.close()
    (OUT / "candidate_mapping_check.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    for state in ("NC", "VA", "WA", "UT"):
        rows = [r for r in records if r["state"] == state]
        bad = [r for r in rows if r["db_missing_from_source"] or r["source_not_in_db"]]
        print(state, {"matched_contests": len(rows), "exact_db_names": sum(r["exact_matches"] for r in rows),
                      "contests_with_name_mismatch": len(bad), "examples": bad[:2]})


if __name__ == "__main__":
    main()
