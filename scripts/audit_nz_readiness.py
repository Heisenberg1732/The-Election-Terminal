"""Read-only New Zealand feed audit. Writes evidence only, never election data.

Usage: python -B scripts/audit_nz_readiness.py --output output/audits/nz_readiness_2026-11-04
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from xml.etree import ElementTree as ET

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.services.nz_results_client import BASE


async def audit(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    requests = []
    rate_lock = asyncio.Lock()
    slots = asyncio.Semaphore(3)
    next_request = 0.0

    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=6), follow_redirects=False) as client:

        async def fetch(path):
            nonlocal next_request
            async with slots:
                async with rate_lock:
                    await asyncio.sleep(max(0, next_request - time.monotonic()))
                    next_request = time.monotonic() + 0.25
                response = await client.get(BASE + path)
                requests.append(dict(path=path, status=response.status_code, bytes=len(response.content)))
                response.raise_for_status()
                if len(response.content) > 5_000_000:
                    raise ValueError("oversized XML")
                (output / ("feed_" + path.replace("/", "_"))).write_bytes(response.content)
                return ET.fromstring(response.content)

        election, electorates, parties, candidates = await asyncio.gather(*(fetch(p) for p in ("election.xml", "electorates.xml", "parties.xml", "candidates.xml")))
        summary = dict(
            checked_at=datetime.now(timezone.utc).isoformat(), polls_close_utc="2026-11-07T06:00:00+00:00", polls_close_est="2026-11-07T01:00:00-05:00", source=BASE, application_modified=False
        )
        national_votes = sum(int(p.findtext("votes") or 0) for p in election.findall("./partystatus/party"))
        summary.update(national_party_votes=national_votes, source_updated=election.get("updated"))
        summary["registered_parties"] = [dict(id=p.get("p_no"), name=p.findtext("party_name")) for p in parties if p.findtext("registered") == "yes"]
        summary["metadata_candidates"] = len(candidates)
        summary["metadata_electorate_candidates"] = sum(c.findtext("electorate") != "0" for c in candidates)
        summary["metadata_list_only_candidates"] = sum(c.findtext("electorate") == "0" for c in candidates)
        checks = []

        async def electorate_check(item):
            number = item.get("e_no")
            if not number or not number.isdigit():
                raise ValueError("invalid electorate id")
            path = f"e{int(number):02}/e{int(number):02}.xml"
            try:
                data = await fetch(path)
                if data.tag != "electorate" or data.get("e_no") != number:
                    raise ValueError("wrong electorate identity")
                counts = [int(n.text or 0) for n in data.findall("./candidatevotes/candidate/votes")]
                if any(v < 0 for v in counts):
                    raise ValueError("negative candidate count")
                checks.append(
                    dict(
                        id=number,
                        name=item.findtext("electorate_name"),
                        candidate_votes=sum(counts),
                        candidate_choices=len(counts),
                        final_attribute=data.get("final"),
                        source_updated=data.get("updated"),
                        places=int(data.findtext("./statistics/total_voting_places") or 0),
                        places_counted=int(data.findtext("./statistics/total_voting_places_counted") or 0),
                        party_votes=sum(int(n.text or 0) for n in data.findall("./partyvotes/party/votes")),
                    )
                )
            except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
                checks.append(dict(id=number, name=item.findtext("electorate_name"), error=str(exc)))

        await asyncio.gather(*(electorate_check(item) for item in electorates))
        summary["electorates"] = sorted(checks, key=lambda c: int(c["id"]))
        summary["electorates_accessible"] = sum("error" not in c for c in checks)
        summary["zero_count_final_flags"] = sum(c.get("final_attribute") == "true" and c.get("candidate_votes") == 0 for c in checks)
        for path in ("e01/votingplaces/01-01001.xml", "votingplaces.xml"):
            try:
                root = await fetch(path)
                summary[path] = dict(root=root.tag, attributes=root.attrib, elements=len(root))
            except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
                summary[path] = dict(error=str(exc))
        app_data = json.loads((ROOT / "app/static/data/nz_election_results.json").read_text(encoding="utf-8"))
        geometry = json.loads((ROOT / "app/static/data/nz_electorates.geojson").read_text(encoding="utf-8"))
        names = {e.findtext("electorate_name") for e in electorates}
        app_names = {e["name"] for e in app_data["electorates"]}
        geo_names = {f["properties"]["name"] for f in geometry["features"]}
        summary["application"] = dict(
            electorates=len(app_names),
            polygons=len(geometry["features"]),
            general_polygons=sum(f["properties"]["electorateType"] == "GENERAL" for f in geometry["features"]),
            maori_polygons=sum(f["properties"]["electorateType"] == "MAORI" for f in geometry["features"]),
            parties=len(app_data["partyVote"]["parties"]),
            candidate_slots=sum(len(e["candidates"]) for e in app_data["electorates"]),
            exact_official_name_matches=len(names & app_names & geo_names),
            official_names_needing_alias=sorted(names - geo_names),
            geometry_names_needing_alias=sorted(geo_names - names),
        )
        summary["requests"] = requests
        (output / "readiness_probe.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in summary.items() if k not in ("requests", "electorates", "registered_parties")}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(audit(parser.parse_args().output))
