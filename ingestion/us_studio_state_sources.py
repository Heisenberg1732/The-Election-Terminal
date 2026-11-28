"""Find current state-government portrait leads for the complete U.S. roster.

Uses Open States' documented nightly official-roster CSVs, including official
profile/photo URLs. Its metadata dedication is not treated as a licence for
third-party photographs. Images stay in the rights-review queue until their
government/campaign reuse terms and indoor portrait style are verified.
"""
from concurrent.futures import ThreadPoolExecutor
import csv
import io
from pathlib import Path
import subprocess
import sys

from ingestion.us_studio_portraits import WORK, candidate_rows, clean_name, fold, label_matches, party_family, read, tokens, write


def fetch_state(state: str) -> dict:
    path = WORK / "sources/state_rosters" / (state + ".csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://data.openstates.org/people/current/{state.lower()}.csv"
    result = subprocess.run(["curl.exe", "--silent", "--show-error", "--fail", "--location", "--http1.1", "--connect-timeout", "8", "--max-time", "25", "--retry", "1", "--retry-all-errors", "--retry-delay", "2", "--output", str(path.with_suffix(".download")), url], capture_output=True)
    if result.returncode:
        path.with_suffix(".download").unlink(missing_ok=True)
        return {"state": state, "status": "fetch_error", "url": url, "error": result.stderr.decode(errors="replace")[-180:]}
    path.with_suffix(".download").replace(path)
    try:
        rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
        if not rows or "image" not in rows[0] or "name" not in rows[0]:
            raise ValueError("Unexpected roster schema")
        return {"state": state, "status": "downloaded", "url": url, "people": rows}
    except Exception as e:
        return {"state": state, "status": "invalid_response", "url": url, "error": str(e)}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    candidates = candidate_rows()
    states = sorted({r["state"] for r in candidates})
    with ThreadPoolExecutor(max_workers=4) as pool:
        rosters = list(pool.map(fetch_state, states))
    write(WORK / "state_rosters.json", rosters)
    results = []
    for roster in rosters:
        if roster["status"] != "downloaded":
            continue
        for row in (c for c in candidates if c["state"] == roster["state"]):
            if len(tokens(clean_name(row["name"]))) < 2:
                continue
            matches = []
            for person in roster["people"]:
                if not person.get("image") or not label_matches(person["name"], [clean_name(row["name"])]) or party_family(person.get("current_party")) != party_family(row["party"]):
                    continue
                # District/chamber disambiguate legislators with common names.
                direct = row["office"] in {"STATE_LEG_LOWER", "STATE_LEG_UPPER", "STATE_HOUSE"}
                if direct:
                    chamber = "upper" if row["office"] == "STATE_LEG_UPPER" else "lower"
                    if person.get("current_chamber") != chamber or str(person.get("current_district", "")).lstrip("0") != str(row["district"] or "").lstrip("0"):
                        continue
                matches.append((person, direct))
            if len(matches) != 1:
                continue
            person, direct = matches[0]
            results.append({"candidate_id": row["id"], "candidate": row["name"], "state": row["state"], "office": row["office"],
                            "government_name": person["name"], "official_image_url": person["image"],
                            "official_profiles": person.get("links"), "source_pages": person.get("sources"),
                            "roster_url": roster["url"], "government_person_id": person["id"],
                            "identity_status": "same_state_chamber_district_party" if direct else "different_office_biography_review_required",
                            "rights_status": "individual_photo_permission_review_required", "style_status": "indoor_portrait_review_required"})
    write(WORK / "state_portrait_leads.json", results)
    print({"states_attempted": len(states), "rosters_downloaded": sum(r["status"] == "downloaded" for r in rosters),
           "candidate_records_with_official_photo_leads": len(results), "photos_published_without_rights_review": 0}, flush=True)


if __name__ == "__main__":
    main()
