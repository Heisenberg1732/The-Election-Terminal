"""Inventory/reconcile every U.S. Senate, House and gubernatorial portrait.

Only photo_url changes. Unreviewed source images remain outside the display
policy; the private evidence/backup records keep their previous references.
No failed or incomplete search is represented as proof that no photo exists.
"""
import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from app.services.us_portrait_policy import OFFICES, PLACEHOLDER, reviewed_paths
from ingestion import portrait_manifest as pm
from ingestion.us_studio_portraits import read, write

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "data/us_public_portraits"
DB = ROOT / "data/election.db"
QUERY = """select c.id,c.race_id,c.name,c.party,c.incumbent,c.withdrawn,c.photo_url,
 o.type as office,o.district,s.abbr as state,r.election_date,r.election_type
 from candidates c join races r on r.id=c.race_id
 join offices o on o.id=r.office_id join states s on s.fips=o.state_fips
 where o.type in ({}) order by c.id""".format(",".join("?" for _ in OFFICES))


def rows(connection):
    connection.row_factory = sqlite3.Row
    return [dict(r) for r in connection.execute(QUERY, sorted(OFFICES))]


def candidate_integrity(connection):
    data = [tuple(r) for r in connection.execute(
        "select id,race_id,name,party,incumbent,withdrawn from candidates order by id")]
    return {"rows": len(data), "sha256": hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()}


def checked_paths(manifest):
    """Offline publication audit: permission metadata AND actual local bytes."""
    good, rejected = set(), []
    for url in reviewed_paths(manifest):
        file = pm.STATIC / url.removeprefix("/static/")
        try:
            asset = manifest["assets"][url]
            if hashlib.sha256(file.read_bytes()).hexdigest() != asset["sha256"]:
                raise ValueError("Published hash differs")
            with Image.open(file) as im:
                if im.size != (512, 256) or im.mode != "RGBA" or im.getchannel("A").getextrema() != (0, 255):
                    raise ValueError("Expected transparent photographic cutout")
                person = manifest["people"][asset["person"]]
                if person["rights"].get("attribution_required") and any(not im.info.get(k) for k in ("Author", "License", "Source", "Modifications")):
                    raise ValueError("Missing embedded attribution")
            good.add(url)
        except (OSError, KeyError, ValueError) as exc:
            rejected.append({"url": url, "reason": str(exc)})
    return frozenset(good), rejected


def plan(current, manifest, allowed):
    result = []
    for row in current:
        old = row["photo_url"]
        asset = manifest["assets"].get(old or "", {})
        new = old if old in allowed else PLACEHOLDER
        if new == PLACEHOLDER and (asset.get("studio_approved") or asset.get("portrait_approved")) and asset.get("photographic"):
            # A new reviewed portrait can supersede an older reviewed version
            # of this same verified person. Never bridge an unreviewed name hit.
            canonical = manifest.get("people", {}).get(asset.get("person"), {}).get("canonical")
            if canonical in allowed:
                new = canonical
        selected_asset = manifest['assets'].get(new or '', {})
        owner_selected = new != PLACEHOLDER and selected_asset.get('owner_use_approved') is True
        result.append({**row, "new_photo_url": new,
                       "disposition": "owner_selected_rights_unverified_portrait" if owner_selected else
                                      "reviewed_public_use_portrait" if new != PLACEHOLDER else "person_placeholder",
                       "reason": "Owner explicitly requested this source; reuse rights remain unverified" if owner_selected else
                                 "Reviewed source and actual derivative verified" if new != PLACEHOLDER else
                                 "Suitable public-use portrait not verified; this is not an absence claim",
                       "previous_source": asset.get("source"), "previous_person": asset.get("person")})
    return result


def run(*, apply=False):
    manifest = pm.load()
    allowed, rejected = checked_paths(manifest)
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=60) as con:
        current = rows(con)
        baseline = candidate_integrity(con)
    planned = plan(current, manifest, allowed)
    changes = [{"id": r["id"], "name": r["name"], "race_id": r["race_id"],
                "old": r["photo_url"], "new": r["new_photo_url"]}
               for r in planned if r["photo_url"] != r["new_photo_url"]]
    stamp = datetime.now(timezone.utc).isoformat()
    summary = {"at": stamp, "scope_entries": len(planned), "by_office": dict(Counter(r["office"] for r in planned)),
               "dispositions": dict(Counter(r["disposition"] for r in planned)),
               "photo_reference_changes": len(changes), "asset_failures": rejected,
               "non_photo_integrity_before": baseline, "applied": False}
    write(WORK / "inventory.json", planned)
    if apply and changes:
        backup = WORK / "backups" / stamp.replace(":", "-")
        write(backup / "candidate_photo_changes.json", changes)
        write(backup / "integrity_before.json", baseline)
        with sqlite3.connect(DB, timeout=60) as con:
            con.execute("BEGIN IMMEDIATE")
            assert candidate_integrity(con) == baseline, "Candidate roster changed; regenerate plan"
            for item in changes:
                cursor = con.execute("update candidates set photo_url=? where id=? and name=? and race_id=? and photo_url IS ?",
                                     (item["new"], item["id"], item["name"], item["race_id"], item["old"]))
                assert cursor.rowcount == 1, f"Candidate {item['id']} photo changed; regenerate plan"
            assert candidate_integrity(con) == baseline
        summary.update(applied=True, backup=str(backup.relative_to(ROOT)), non_photo_fields_unchanged=True)
        journal = read(WORK / "publication.json", [])
        write(WORK / "publication.json", journal + [{"at": stamp, "changes": changes, "backup": summary["backup"]}])
    write(WORK / "verification.json", summary)
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["inventory", "reconcile"])
    args = parser.parse_args()
    run(apply=args.command == "reconcile")
