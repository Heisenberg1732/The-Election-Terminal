"""Inspect public general-election payloads without writing application data."""
from __future__ import annotations

import asyncio
from collections import Counter
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from app.models.election import ElectionType, OfficeType
from app.services import enhanced_voting_client as ev
from app.services import connecticut_client as ct
from app.services import live_updater
from app.services import ncsbe_client as nc
from app.services import results_provider as rp
from scripts.audit_us_scrapers import OUT

ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-11-03"
EV_SITES = {
    "VA": ("https://enr.elections.virginia.gov/results/public/api", "virginia"),
    "WA": ("https://results.votewa.gov/results/public/api", "washington"),
    "UT": ("https://electionresults.utah.gov/results/public/api", "Utah"),
    "GA": ("https://results.sos.ga.gov/results/public/api", "Georgia"),
    "RI": ("https://electionresults.ri.gov/results/public/api", "RhodeIsland"),
}


async def ev_probe(abbr, root, slug, inventory):
    evidence = {"state": abbr, "checked_utc": datetime.now(timezone.utc).isoformat(), "requests": []}
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=6), follow_redirects=True) as client:
        async def get(url):
            response = await client.get(url)
            evidence["requests"].append({"url": url, "status": response.status_code,
                "final_url": str(response.url), "sha256": hashlib.sha256(response.content).hexdigest(), "bytes": len(response.content)})
            response.raise_for_status()
            payload = response.json()
            tag = "jurisdiction" if "/jurisdictions/" in url else "items" if url.endswith("ballot-items") else "metadata" if url.endswith(election_id) else "detail"
            (OUT / f"{abbr}_{tag}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return payload
        election_id = ""
        try:
            listing = await get(f"{root}/jurisdictions/{slug}")
            candidates = [e for e in listing.get("elections", []) if str(e.get("electionDate", ""))[:10] == DAY]
            evidence["dated_elections"] = candidates
            if not candidates:
                return {**evidence, "result": "NO_DATED_GENERAL_LISTED"}
            chosen = candidates[0]
            election_id = chosen["publicElectionId"]
            base = f"{root}/elections/{slug}/{election_id}"
            metadata = await get(base)
            payload = await get(base + "/ballot-items")
            items = payload.get("data", []) if isinstance(payload, dict) else payload
            evidence.update(election_id=election_id, source_date=metadata.get("electionDate"),
                is_production=metadata.get("isProduction"), is_official=metadata.get("isOfficialResults"),
                contests=len(items), declared_contests=metadata.get("ballotItemCount"),
                pagination={k: payload.get(k) for k in ("limit", "offset", "totalRecordCount")} if isinstance(payload, dict) else {},
                contests_with_votes=sum((c.get("voteTotal") or 0) > 0 for c in items))
            names = [ev._english_text(item.get("name")) for item in items]
            evidence["contest_names"] = names
            matched = []
            for race in inventory["races"]:
                if race["election_type"] != "GENERAL":
                    continue
                contest = ev.match_contest(items, OfficeType(race["type"]), race["district"])
                matched.append({"race_id": race["id"], "office": race["type"], "district": race["district"],
                    "contest_id": contest.get("id") if contest else None,
                    "source_name": ev._english_text(contest.get("name")) if contest else None})
            evidence["contest_matches"] = matched
            evidence["match_counts"] = dict(Counter(row["office"] for row in matched if row["contest_id"]))
            candidate = next((c for c in items if ev.match_contest([c], OfficeType.HOUSE, "1")), None)
            if candidate:
                detail = await get(base + "/ballot-items/" + str(candidate["id"]))
                localities = ev.breakdown_to_localities(detail)
                evidence["sample_detail"] = {"contest_id": candidate["id"], "localities": len(localities),
                    "names": [loc.locality_name for loc in localities]}
            evidence["result"] = "PAYLOAD_INSPECTED_EMPTY" if not evidence["contests_with_votes"] else "PAYLOAD_HAS_VOTES_REQUIRES_ENVIRONMENT_REVIEW"
        except Exception as exc:
            evidence.update(result="REQUEST_OR_PARSE_FAILED", error=f"{type(exc).__name__}: {exc}")
    return evidence


async def nc_probe(inventory):
    evidence = {"state": "NC", "url": nc.RESULTS_URL, "checked_utc": datetime.now(timezone.utc).isoformat()}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=6), follow_redirects=False) as client:
            response = await client.get(nc.RESULTS_URL)
            evidence.update(status=response.status_code, bytes=len(response.content), sha256=hashlib.sha256(response.content).hexdigest())
            response.raise_for_status()
        (OUT / "NC_precinct_results.zip").write_bytes(response.content)
        parsed = await asyncio.to_thread(nc.parse_precinct_zip, response.content)
        evidence.update(election_dates=sorted(parsed.election_dates), contests=len(parsed.contests), contest_names=sorted(parsed.contests))
        matches = []
        for race in inventory["races"]:
            name = nc.contest_name_for(OfficeType(race["type"]), race["district"])
            contest = parsed.contests.get(name)
            matches.append({"race_id": race["id"], "office": race["type"], "district": race["district"],
                "matched": contest is not None, "contest_name": name,
                "vote_for": contest.vote_for if contest else None,
                "counties": sorted(contest.counties) if contest else [],
                "total_votes": contest.contest_total() if contest else None,
                "source_candidates": [name for name, party in contest.choices] if contest else []})
        evidence["contest_matches"] = matches
        evidence["matched_by_office"] = dict(Counter(m["office"] for m in matches if m["matched"]))
        evidence["result"] = "PARSED_OFFICIAL_FILE"
    except Exception as exc:
        evidence.update(result="REQUEST_OR_PARSE_FAILED", error=f"{type(exc).__name__}: {exc}")
    return evidence


async def reproduce_guards():
    results = {}
    def race(state):
        return SimpleNamespace(office=SimpleNamespace(state_fips=state, type=OfficeType.GOVERNOR, district=None),
            election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), party=None, candidates=[])
    for name, cls, state in (("OK_general_candidate_guard", rp.OklahomaResultsProvider, "40"),
                             ("RI_general_candidate_guard", rp.RhodeIslandV2ResultsProvider, "44")):
        provider = cls(session_factory=lambda: None)
        data = await provider.fetch_results(race(state))
        results[name] = {"returned_none_before_fetch": data is None}
    results["CT_general_selector_guard"] = {"synthetic_fixture_only": True,
        "returns_none_for_dated_general": ct.find_election_id([{"Name": "11/03/2026 -- General Election", "ID": "fixture-general"}], None, DAY) is None}
    class FakeSession:
        def query(self, *args): return self
        def filter(self, *args): return self
        def order_by(self, *args): return self
        def first(self): return SimpleNamespace(pct_reporting=1.0, is_final=False, reporting_basis="counties_reporting")
    continued = race("37")
    continued.id = 1
    continued.office.type = OfficeType.HOUSE
    results["county_participation_stops_called_house_refresh"] = {"synthetic_fixture_only": True,
        "needs_continued_polling": live_updater._race_needs_continued_polling(FakeSession(), continued),
        "note": "100% of counties have some votes; no source says the count is final."}
    for label, metadata_status, metadata in (("unknown_date_falls_through", 503, {}),
                                            ("test_environment_accepted", 200, {"electionDate": DAY, "isProduction": False, "name": "TEST"})):
        ev._cache.clear()
        ev._election_date_cache.clear()
        def handler(request):
            if str(request.url).endswith("/ballot-items"):
                return httpx.Response(200, json={"data": [{"id": "fixture", "name": [{"languageId": "en", "text": "Governor"}],
                    "voteTotal": 123, "summaryResults": {"ballotOptions": [{"name": [{"languageId": "en", "text": "Fixture candidate"}], "voteCount": 123}]}}]})
            return httpx.Response(metadata_status, json=metadata)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = rp.EnhancedVotingResultsProvider(lambda: None, http_client=client)
            provider._configs = lambda: {"51": [SimpleNamespace(base_url="https://example.test/elections/virginia", election_id="primary", party=None)]}
            async def no_counties(*args):
                return []
            provider._county_records = no_counties
            records = await provider.fetch_results(race("51"))
            results[label] = {"synthetic_fixture_only": True, "returned_candidate_records": len(records or []),
                "unsafe_acceptance_reproduced": bool(records)}
    return results


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    inventory = json.loads((OUT / "inventory.json").read_text())
    states = {s["abbr"]: s for s in inventory["jurisdictions"]}
    results = await asyncio.gather(*[ev_probe(abbr, root, slug, states[abbr]) for abbr, (root, slug) in EV_SITES.items()], nc_probe(states["NC"]))
    (OUT / "general_feed_checks.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    guards = await reproduce_guards()
    (OUT / "isolated_regressions.json").write_text(json.dumps(guards, indent=2), encoding="utf-8")
    print(json.dumps([{k: v for k, v in e.items() if k not in {"requests", "contest_names", "contest_matches", "dated_elections"}} for e in results], indent=2))
    print(json.dumps(guards, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
