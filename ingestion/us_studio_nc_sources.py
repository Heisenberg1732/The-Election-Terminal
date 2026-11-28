"""Collect NCGA member photos under its specific member-photo PD statement.

The broader nc.gov photo restrictions are NOT a general reuse permission.
Only current member-page photos covered by https://www.ncleg.gov/Disclaimer
are collected here. Publication still requires identity, style and cutout review.
"""
from concurrent.futures import ThreadPoolExecutor
import re
import subprocess

from PIL import Image, ImageOps

from ingestion.us_studio_portraits import WORK, candidate_rows, read, sha, write

POLICY = "https://www.ncleg.gov/Disclaimer"


def fetch(group):
    path = WORK / "sources" / (group["id"] + ".jpg")
    if not path.exists():
        temp = path.with_suffix(".download")
        result = subprocess.run(["curl.exe", "--silent", "--show-error", "--fail", "--location",
                                 "--connect-timeout", "7", "--max-time", "22", "--retry", "1",
                                 "--retry-all-errors", "--output", str(temp), group["source_url"]], capture_output=True)
        if result.returncode:
            temp.unlink(missing_ok=True)
            return {**group, "fetch_status": "fetch_error"}
        try:
            with Image.open(temp) as image:
                image.verify()
            temp.replace(path)
        except Exception:
            temp.unlink(missing_ok=True)
            return {**group, "fetch_status": "invalid_image"}
    with Image.open(path) as image:
        dimensions = list(ImageOps.exif_transpose(image).size)
    return {**group, "fetch_status": "downloaded", "sha256": sha(path), "dimensions": dimensions}


def main():
    rows = {r["id"]: r for r in candidate_rows()}
    groups = {}
    for lead in read(WORK / "state_portrait_leads.json", []):
        if lead["state"] != "NC" or lead["identity_status"] != "same_state_chamber_district_party":
            continue
        match = re.search(r"https://(?:www\.)?ncleg\.gov/Members/Biography/([HS])/(\d+)", lead.get("official_profiles") or "")
        if not match:
            continue
        chamber, member_id = match.groups()
        row = rows[lead["candidate_id"]]
        # Do not use broad OTHER party-family matching to resolve a namesake.
        if row["party"] not in {"REP", "DEM", "IND", "R", "D"}:
            continue
        group_id = f"NC-{chamber}-{member_id}"
        group = groups.setdefault(group_id, {
            "id": group_id, "person_id": "US-" + group_id, "name": lead["government_name"],
            "government_person_id": lead["government_person_id"], "member": {"id": {}}, "rows": [],
            "source_url": f"https://www.ncleg.gov/Members/MemberImage/{chamber}/{member_id}/High",
            "source_page": f"https://www.ncleg.gov/Members/Biography/{chamber}/{member_id}",
            "source_collection": POLICY, "source_kind": "ncga_official_member_portrait",
            "identity_evidence": "NCGA member ID, state, chamber, district, party and name matched to government roster " + lead["roster_url"],
            "rights": {"license": "Public domain", "author": "North Carolina General Assembly member photograph",
                       "license_url": POLICY, "attribution_required": False,
                       "permission_scope": "NCGA's specific member-webpage photograph public-domain statement; not a blanket licence for other state images."},
        })
        group["rows"].append({**row, "identity_status": lead["identity_status"]})
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(fetch, groups.values()))
    write(WORK / "nc_sources.json", results)
    manual = [g for g in read(WORK / "manual_sources.json", []) if g.get("source_kind") != "ncga_official_member_portrait"]
    manual.extend(g for g in results if g["fetch_status"] == "downloaded")
    write(WORK / "manual_sources.json", manual)
    print({"member_photos": len(results), "downloaded": sum(g["fetch_status"] == "downloaded" for g in results),
           "published_without_style_review": 0}, flush=True)


if __name__ == "__main__":
    main()
