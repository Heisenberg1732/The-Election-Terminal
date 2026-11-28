"""Source registry for the November 3, 2026 U.S. general election -- Stage A of the "ALL 50 STATES + D.C." plan in improvements.txt (2026-10-22).

One versioned file, ingestion/us_2026_results_sources.json, holds exactly one entry per jurisdiction (50 states + D.C.). It records what is KNOWN and what is NOT:
the responsible authority and discovery URL (from the plan's Section 4 work queue), which existing adapters in this codebase cover the state, what the database holds for the
general election (contests, expected reporting units), the evidence gathered by probing the official discovery URL, and a capability matrix whose values start at "unknown" and
only change when a source has been proven. Nothing here says a feed is live: every entry starts at readiness DISCOVERY, and a configured primary/special feed is never
promoted to the general election (the plan's explicit warning for IA, SC, VA, WA and the Minnesota test feed).

Commands (run from the repo root, `python -m ingestion.us_2026_results_sources <command>`):
    build   regenerate the registry from this file's tables + the database (keeps probe evidence already recorded)
    portals   probe candidate election-night portals and fingerprint their platform (evidence only)
    ohio   inspect Ohio's IEEE 1622 XML results report (and recognise a test feed)
    ncsbe   inspect North Carolina's official 2026-11-03 precinct results file
    clarity   read the Clarity sites' own election lists (IA, SC) for a 2026-11-03 election
    enhanced-voting   read the Enhanced Voting sites' own listings (VA, WA) for the 2026-11-03 general and record what is there
    probe   request each discovery URL (bounded, polite) and record status / final URL / content type / time
    check   verify the Stage A gate (exactly 51 unique entries, valid readiness, no unmarked test feeds, honest unknowns); exit 1 on failure
    report  write ingestion/us_2026_results_gap_report.md from the registry
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "ingestion" / "us_2026_results_sources.json"
REPORT_PATH = ROOT / "ingestion" / "us_2026_results_gap_report.md"
SCHEMA_VERSION = 1
GENERAL_DATE = "2026-11-03"


def counting_has_started(now=None):
    return (now or datetime.now(timezone.utc)) >= datetime(2026, 11, 3, 23, tzinfo=timezone.utc)

READINESS = ("DISCOVERY", "SAMPLE_VERIFIED", "MAPPING_VERIFIED", "REPLAY_VERIFIED", "GENERAL_ENDPOINT_VERIFIED", "LIVE_VERIFIED", "CERTIFIED", "TEST_FIXTURE_VERIFIED")
CAPABILITY_VALUES = ("official_totals", "complete_local_detail", "partial_local_detail", "detail_published_later", "unavailable", "not_applicable", "unknown")
CAPABILITY_KEYS = ("us_senate", "us_house", "governor", "other_statewide", "state_legislature", "ballot_measures")

# (abbr, fips, name, units, initial action, official discovery seed) -- improvements.txt Section 4, verbatim.
# Units: C counties/equivalents, T New England towns/cities (TOWN_LEVEL_STATE_FIPS), A Alaska election reporting units, W D.C. wards/precincts.
STATES = [
    ("AL", "01", "Alabama", "C", "Discover general + local detail", "https://www.sos.alabama.gov/alabama-votes"),
    ("AK", "02", "Alaska", "A", "Revalidate existing provider", "https://www.elections.alaska.gov/"),
    ("AZ", "04", "Arizona", "C", "Discover general + local detail", "https://azsos.gov/elections"),
    ("AR", "05", "Arkansas", "C", "Discover general + local detail", "https://www.sos.arkansas.gov/elections"),
    ("CA", "06", "California", "C", "Revalidate existing provider", "https://www.sos.ca.gov/elections"),
    ("CO", "08", "Colorado", "C", "Discover general + local detail", "https://www.sos.state.co.us/pubs/elections/main.html"),
    ("CT", "09", "Connecticut", "T", "Revalidate existing provider", "https://portal.ct.gov/sots"),
    ("DE", "10", "Delaware", "C", "Revalidate existing provider", "https://elections.delaware.gov/"),
    ("DC", "11", "District of Columbia", "W", "Add general + ward/precinct route", "https://www.dcboe.org/"),
    ("FL", "12", "Florida", "C", "Revalidate existing provider", "https://dos.myflorida.com/elections/"),
    ("GA", "13", "Georgia", "C", "Revalidate existing provider", "https://sos.ga.gov/index.php/elections"),
    ("HI", "15", "Hawaii", "C", "Discover general + local detail", "https://elections.hawaii.gov/"),
    ("ID", "16", "Idaho", "C", "Discover general + local detail", "https://sos.idaho.gov/elections-division/"),
    ("IL", "17", "Illinois", "C", "Discover general + local detail", "https://www.elections.il.gov/"),
    ("IN", "18", "Indiana", "C", "Discover general + local detail", "https://www.in.gov/sos/elections/"),
    ("IA", "19", "Iowa", "C", "Replace/revalidate Clarity event", "https://sos.iowa.gov/"),
    ("KS", "20", "Kansas", "C", "Revalidate existing provider", "https://www.sos.ks.gov/"),
    ("KY", "21", "Kentucky", "C", "Discover general + local detail", "https://elect.ky.gov/Pages/default.aspx"),
    ("LA", "22", "Louisiana", "C", "Verify current stage/ballot rules", "https://www.sos.la.gov/ElectionsAndVoting/Pages/default.aspx"),
    ("ME", "23", "Maine", "T", "Add town + contest/round route", "https://www.maine.gov/sos/elections-voting/election-results-data"),
    ("MD", "24", "Maryland", "C", "Discover general + local detail", "https://www.elections.maryland.gov/"),
    ("MA", "25", "Massachusetts", "T", "Revalidate existing provider", "https://www.sec.state.ma.us/ele/eleidx.htm"),
    ("MI", "26", "Michigan", "C", "Complete county/clerk inventory", "https://www.michigan.gov/sos/elections/election-results-and-data"),
    ("MN", "27", "Minnesota", "C", "Download adapter; reject tests", "https://electionresults.sos.mn.gov/"),
    ("MS", "28", "Mississippi", "C", "Discover general + local detail", "https://www.sos.ms.gov/index.php/elections-voting"),
    ("MO", "29", "Missouri", "C", "Discover general + local detail", "https://www.sos.mo.gov/elections/"),
    ("MT", "30", "Montana", "C", "Discover general + local detail", "https://sosmt.gov/elections/"),
    ("NE", "31", "Nebraska", "C", "Include correct single chamber", "https://sos.nebraska.gov/index"),
    ("NV", "32", "Nevada", "C", "Discover general + local detail", "https://www.nvsos.gov/sos/elections"),
    ("NH", "33", "New Hampshire", "T", "Revalidate existing provider", "https://sos.nh.gov/"),
    ("NJ", "34", "New Jersey", "C", "Enumerate county/local sources", "https://www.state.nj.us/state/elections/index.shtml"),
    ("NM", "35", "New Mexico", "C", "Discover general + local detail", "https://www.sos.state.nm.us/"),
    ("NY", "36", "New York", "C", "General feed + ballot-line IDs", "https://elections.ny.gov/"),
    ("NC", "37", "North Carolina", "C", "Dashboard/download adapter", "https://www.ncsbe.gov/results-data/election-results"),
    ("ND", "38", "North Dakota", "C", "Discover general + local detail", "https://sos.nd.gov/elections"),
    ("OH", "39", "Ohio", "C", "Discover general + local detail", "https://www.sos.state.oh.us/elections/"),
    ("OK", "40", "Oklahoma", "C", "Revalidate existing provider", "https://oklahoma.gov/elections.html"),
    ("OR", "41", "Oregon", "C", "Discover general + local detail", "https://sos.oregon.gov/voting-elections/Pages/default.aspx"),
    ("PA", "42", "Pennsylvania", "C", "General + county/municipal audit", "https://www.dos.pa.gov/VotingElections/Pages/default.aspx"),
    ("RI", "44", "Rhode Island", "T", "Revalidate existing providers", "https://elections.ri.gov/"),
    ("SC", "45", "South Carolina", "C", "General, not Senate special only", "https://www.scvotes.gov/"),
    ("SD", "46", "South Dakota", "C", "Discover general + local detail", "https://sdsos.gov/elections-voting/default.aspx"),
    ("TN", "47", "Tennessee", "C", "Discover general + local detail", "https://sos.tn.gov/elections"),
    ("TX", "48", "Texas", "C", "State + county partial districts", "https://www.sos.state.tx.us/elections/index.shtml"),
    ("UT", "49", "Utah", "C", "Discover general + local detail", "https://vote.utah.gov/"),
    ("VT", "50", "Vermont", "T", "Add town/city reporting route", "https://sos.vermont.gov/elections/"),
    ("VA", "51", "Virginia", "C", "Revalidate Enhanced Voting event", "https://www.elections.virginia.gov/"),
    ("WA", "53", "Washington", "C", "Revalidate Enhanced Voting event", "https://www.sos.wa.gov/elections/"),
    ("WV", "54", "West Virginia", "C", "Discover general + local detail", "https://sos.wv.gov/elections/Pages/default.aspx"),
    ("WI", "55", "Wisconsin", "C", "General + county/municipal audit", "https://elections.wi.gov/"),
    ("WY", "56", "Wyoming", "C", "Add local feeds beyond state PDF", "https://sos.wyo.gov/Elections/Default.aspx"),
]

# Known, documented limits from the plan's Section 5 (R1-R7) and Section 1, keyed by abbreviation. These are facts the plan states or code comments confirm,
# carried into the registry as explicit gaps; nothing here is an inference about a state the plan does not discuss.
KNOWN_NOTES = {
    "MN": ["R3: electionresults.sos.mn.gov election 200 is the AUGUST primary; the November reporting page (ersElectionId=201) states TEST RESULTS and carries nonzero numbers -- "
           "test evidence only, never production configuration. Discover and verify the real general live environment separately.",
           "2026-10-22: an automated request to electionresults.sos.mn.gov is answered with a Radware CAPTCHA page. Not bypassed (plan Section 3); the official download route has to be "
           "confirmed another way or the state's published bulk files fetched under an arrangement that the site permits."],
    "NC": ["R4: NC SBE publishes county breakdowns/downloads, election-night updates about every 5-10 minutes; absentee/outstanding-ballot data is metadata, not vote totals."],
    "MI": ["R5: the official directory points to county and city/township clerks; the existing MichiganCountyResultsProvider needs a county-by-county audit, not a statewide tick."],
    "DC": ["R6: the results portal is JavaScript-rendered; inspect with a browser for the real data requests. The app uses 11001 for Ward 1, a string that also identifies D.C. as a "
           "county-equivalent -- never map a citywide total to Ward 1 by coincidence. Delegate is nonvoting; no U.S. Senate or governor race exists. Vote-center location is not voter ward."],
    "ME": ["R7: ranked-choice rules differ by contest; verify the current ballot and official tabulation instructions per contest (rounds, exhausted ballots, final round)."],
    "AK": ["R7: ranked-choice general; Alaska election districts/precincts do not automatically equal boroughs/census areas -- aggregate only with official nesting, otherwise keep district totals."],
    "WY": ["Existing support is a statewide election-night PDF: a starting point, not local coverage (county canvass certifies weeks later)."],
    "IA": ["Configured Clarity event (ingestion/clarity_elections.csv) is the June 2 2026 PRIMARY, not a verified Nov 3 general feed; contest IDs must be rediscovered."],
    "SC": ["Configured Clarity event and the NBC Senate-special provider are primary/runoff/special support, not proof of November general coverage."],
    "VA": ["Configured Enhanced Voting events are the August 2026 PRIMARIES, not a verified Nov 3 general feed."],
    "WA": ["Configured Enhanced Voting event is the 2026-08-04 PRIMARY, not a verified Nov 3 general feed."],
    "NY": ["Fusion/ballot-line candidates: combine lines only for the same candidate under verified rules; never add an already-combined total to its lines."],
    "LA": ["Louisiana stage/ballot rules (closed party primaries for Congress, runoff stages) must be verified per contest; no guessed legal timetable."],
    "NE": ["Nebraska's Legislature is a single nonpartisan chamber (stored as STATE_LEG_UPPER); include only that chamber."],
    "CT": ["Town-level map unit (COUSUB); distinguish same-name towns/cities."],
    "MA": ["Town-level map unit; existing provider covers specific town sites -- audit completeness against all towns."],
    "NH": ["Town-level map unit."],
    "RI": ["Town-level map unit; two RI providers plus an NBC fallback exist -- verify which is authoritative for the general."],
    "VT": ["Town-level map unit; distinguish same-name towns and cities (do not strip City/Town suffixes)."],
}

DECENTRALIZED_NOTE = "Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research."


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _existing_adapters() -> dict[str, list[str]]:
    """{state fips: [provider class names]} from the providers' declared STATE_FIPS_COVERAGE (what Python can serve; NOT what is configured for the general)."""
    from app.services import results_provider as rp

    out: dict[str, list[str]] = {}
    for name, cls in vars(rp).items():
        if isinstance(cls, type) and issubclass(cls, rp.ResultsProvider) and cls is not rp.ResultsProvider:
            for fips in getattr(cls, "STATE_FIPS_COVERAGE", None) or ():
                out.setdefault(fips, []).append(name)
    return {k: sorted(v) for k, v in out.items()}


def _database_facts() -> dict:
    """Contests the database already holds for the Nov 3 general (by office type), expected reporting units, vendor configs and time zones, per state fips."""
    from sqlalchemy import func

    from app.db import SessionLocal
    from app.models.election import ClarityCountyElection, ClarityElection, County, ElectionType, EnhancedVotingElection, Office, OfficeType, Race, State

    facts: dict[str, dict] = {}
    with SessionLocal() as db:
        for s in db.query(State).all():
            facts[s.fips] = {"timezones": s.timezone_ids.split(","), "contests": {}, "units": 0, "clarity": [], "clarity_county": [], "enhanced_voting": []}
        for fips, count in db.query(County.state_fips, func.count()).group_by(County.state_fips).all():
            facts.setdefault(fips, {"timezones": [], "contests": {}, "units": 0, "clarity": [], "clarity_county": [], "enhanced_voting": []})["units"] = count
        rows = (
            db.query(Office.state_fips, Office.type, func.count(Race.id))
            .join(Race, Race.office_id == Office.id)
            .filter(Race.election_type == ElectionType.GENERAL, Race.election_date == date.fromisoformat(GENERAL_DATE), Office.type != OfficeType.HYPOTHETICAL_MARGIN)
            .group_by(Office.state_fips, Office.type)
            .all()
        )
        for fips, office_type, count in rows:
            if fips in facts:
                facts[fips]["contests"][office_type.value] = count
        for row in db.query(ClarityElection).all():
            facts[row.state_fips]["clarity"].append({"election_id": row.election_id, "site_code": row.site_code, "last_verified": row.last_verified.isoformat(), "source_url": row.source_url})
        for row in db.query(ClarityCountyElection).join(County, County.fips == ClarityCountyElection.county_fips).add_columns(County.state_fips).all():
            facts[row[1]]["clarity_county"].append({"county_fips": row[0].county_fips, "election_id": row[0].election_id, "site_code": row[0].site_code, "last_verified": row[0].last_verified.isoformat()})
        for row in db.query(EnhancedVotingElection).all():
            facts[row.state_fips]["enhanced_voting"].append({"election_id": row.election_id, "party": row.party, "last_verified": row.last_verified.isoformat(), "source_url": row.source_url})
    return facts


def _unknown_capabilities() -> dict:
    return {key: {"statewide": "unknown", "local_detail": "unknown"} for key in CAPABILITY_KEYS}


def build_registry(existing: dict | None = None) -> dict:
    adapters = _existing_adapters()
    facts = _database_facts()
    previous = {e["abbr"]: e for e in (existing or {}).get("jurisdictions", [])}
    jurisdictions = []
    for abbr, fips, name, units, action, seed in STATES:
        f = facts.get(fips, {})
        contests = f.get("contests", {})
        gaps = list(KNOWN_NOTES.get(abbr, []))
        gaps.append("No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.")
        if units == "C":
            gaps.append(DECENTRALIZED_NOTE)
        if abbr == "DC" and "GOVERNOR" in contests:
            gaps.append("The database stores D.C.'s Mayor race (Lewis George, Gross, Hamilton, Khan) under the GOVERNOR office type; D.C. has no governor. Results must map to that Mayor race only, "
                        "and the Delegate (stored as HOUSE) must not count toward the voting House majority.")
        if not f.get("contests"):
            gaps.append("The database holds no Nov 3 general contests for this jurisdiction under the default election-year scope (confirm the ballot against the official list).")
        entry = {
            "abbr": abbr,
            "fips": fips,
            "name": name,
            "reporting_unit_class": {"C": "county_equivalent", "T": "new_england_town_city", "A": "alaska_election_district", "W": "dc_ward_precinct"}[units],
            "expected_map_units": f.get("units"),
            "initial_action": action,
            "authority": {"role": "state election authority (discovery seed)", "discovery_url": seed},
            "election": {"date": GENERAL_DATE, "stage": "general", "environment": "unverified", "source_election_id": None},
            "timezones": f.get("timezones", []),
            "readiness": "DISCOVERY",
            "adapter_family": None,
            "existing_adapters": adapters.get(fips, []),
            "configured_feeds": {
                "clarity_statewide": f.get("clarity", []),
                "clarity_county": f.get("clarity_county", []),
                "enhanced_voting": f.get("enhanced_voting", []),
                "note": "Configured events are earlier primaries/specials unless a row is explicitly verified for 2026-11-03; none is verified for the general here.",
            },
            "database_general_contests": contests,
            "capabilities": _unknown_capabilities(),
            "fallback_routes": [],
            "gaps": gaps,
            "evidence": [],
            "probe": (previous.get(abbr) or {}).get("probe"),
            "verified_utc": None,
        }
        old = previous.get(abbr)
        if old:                                                                         # a rebuild must not erase proven facts recorded by the discovery commands
            for key in ("evidence", "readiness", "election", "capabilities"):
                entry[key] = old[key]
            carried = [g for g in old["gaps"] if g not in entry["gaps"] and not g.startswith("No Nov 3 general-election endpoint")]
            entry["gaps"] = [g for g in entry["gaps"] if not (old["readiness"] != "DISCOVERY" and g.startswith("No Nov 3 general-election endpoint"))] + carried
        jurisdictions.append(entry)
    return {
        "schema_version": SCHEMA_VERSION,
        "election": {"date": GENERAL_DATE, "scope": "50 states + District of Columbia"},
        "readiness_states": list(READINESS),
        "capability_values": list(CAPABILITY_VALUES),
        "generated_utc": _now(),
        "source": "improvements.txt 2026-10-22 plan, Section 4 work queue; database facts read at generation time",
        "jurisdictions": jurisdictions,
    }


def load_registry() -> dict:
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


def write_registry(registry: dict) -> None:
    tmp = REGISTRY_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(registry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, REGISTRY_PATH)


# ---- probe ------------------------------------------------------------------------------------------------------------------------------------------------
def probe_url(client, url: str) -> dict:
    """One polite GET of an official discovery URL. Records what happened; never treats a 200 as a result feed."""
    started = time.monotonic()
    record = {"url": url, "checked_utc": _now()}
    try:
        response = client.get(url)
        final = str(response.url)
        record.update(
            status=response.status_code,
            final_url=final,
            redirected_host=urlparse(final).netloc.lower() != urlparse(url).netloc.lower(),
            content_type=response.headers.get("content-type", "").split(";")[0],
            bytes=len(response.content),
            error=None,
        )
    except Exception as exc:                                                           # recorded as a gap, never hidden
        record.update(status=None, final_url=None, redirected_host=None, content_type=None, bytes=None, error=f"{type(exc).__name__}: {exc}"[:300])
    record["elapsed_seconds"] = round(time.monotonic() - started, 2)
    return record


def probe_all(registry: dict, workers: int = 4) -> None:
    import httpx
    from concurrent.futures import ThreadPoolExecutor

    headers = {"User-Agent": "ElectionTerminal-source-discovery/1.0 (public official election pages; contact: project owner)"}
    with httpx.Client(timeout=httpx.Timeout(20.0), follow_redirects=True, headers=headers, verify=True) as client:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda e: probe_url(client, e["authority"]["discovery_url"]), registry["jurisdictions"]))
    for entry, result in zip(registry["jurisdictions"], results):
        entry["probe"] = result
        entry["evidence"] = [e for e in entry["evidence"] if e.get("kind") != "discovery_probe"] + [
            {"kind": "discovery_probe", "url": result["url"], "utc": result["checked_utc"], "summary": f"HTTP {result['status']}" if result["status"] else f"failed: {result['error']}"}
        ]


# ---- Enhanced Voting family (VA, WA) -----------------------------------------------------------------------------------------------------------------------
def _ev_json(url: str):
    """GET JSON from an Enhanced Voting public API (these sites serve gzip). Raises on any HTTP/parse problem."""
    import gzip
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "ElectionTerminal-source-discovery/1.0", "Accept-Encoding": "gzip"})
    body = urllib.request.urlopen(request, timeout=40).read()
    try:
        body = gzip.decompress(body)
    except OSError:
        pass
    return json.loads(body.decode("utf-8"))


# The Enhanced Voting "results/public" platform as used by this app's own providers (VA/WA vendor config; GA and RI provider constants _BASE_URL/_JURISDICTION).
ENHANCED_VOTING_SITES = {
    "VA": ("https://enr.elections.virginia.gov/results/public/api", "virginia"),
    "WA": ("https://results.votewa.gov/results/public/api", "washington"),
    "GA": ("https://results.sos.ga.gov/results/public/api", "Georgia"),
    "RI": ("https://electionresults.ri.gov/results/public/api", "RhodeIsland"),
    "UT": ("https://electionresults.utah.gov/results/public/api", "Utah"),       # electionresults.utah.gov redirects to /results/public/Utah (found 2026-10-22)
}


def discover_enhanced_voting_general(registry: dict, fetch=_ev_json) -> list[str]:
    """For each jurisdiction with an Enhanced Voting configuration, read the site's OWN jurisdiction listing, find the election dated 2026-11-03, read its detail and record
    what is actually there. A general whose detail says isProduction=true, with no test marker in its name, is an endpoint-verified (still EMPTY) general feed; anything else stays
    DISCOVERY with the reason. Nothing is asserted about contests or local detail: capabilities stay 'unknown' until a mapping is verified. Returns log lines."""
    from app.services.results_batch import TEST_MARKER

    log = []
    for entry in registry["jurisdictions"]:
        site = ENHANCED_VOTING_SITES.get(entry["abbr"])
        if site is None:
            continue
        api, slug = site
        configured = entry["configured_feeds"]["enhanced_voting"]
        entry["gaps"] = [g for g in entry["gaps"] if not g.startswith(("The general endpoint", "General listing", "The Enhanced Voting listing"))]      # regenerated below from this run
        try:
            listing = fetch(f"{api}/jurisdictions/{slug}")
        except Exception as exc:
            entry["gaps"].append(f"Enhanced Voting jurisdiction listing could not be read ({type(exc).__name__}: {exc}).")
            log.append(f"{entry['abbr']}: listing failed")
            continue
        generals = [e for e in listing.get("elections", []) if e.get("electionDate") == GENERAL_DATE]
        if not generals:
            entry["gaps"].append("The Enhanced Voting listing shows no election dated 2026-11-03 yet.")
            log.append(f"{entry['abbr']}: no general listed")
            continue
        chosen = generals[0]
        public_id = chosen.get("publicElectionId") or chosen.get("id")
        name = (chosen.get("name") or [{}])[0].get("text", "") if isinstance(chosen.get("name"), list) else str(chosen.get("name"))
        detail = fetch(f"{api}/elections/{slug}/{public_id}")
        # The detail's own totalVoters/ballotsCast read 0 even for finished elections (Utah 2024 general), so emptiness is judged from the contests: voteTotal per ballot item
        # and the reporting units of each.
        items_payload = fetch(f"{api}/elections/{slug}/{public_id}/ballot-items")
        items = items_payload["data"] if isinstance(items_payload, dict) and "data" in items_payload else items_payload
        contest_votes = [float(i.get("voteTotal") or 0) for i in items]
        units = (items[0].get("reportingStatus") or {}) if items else {}
        production = detail.get("isProduction") is True
        marker = TEST_MARKER.search(name)
        summary = (f"listing: {name!r} id {public_id!r} date {chosen.get('electionDate')}; detail: isProduction={detail.get('isProduction')}, ballotItemCount={detail.get('ballotItemCount')}, "
                   f"contests={len(items)}, contests with votes={sum(1 for v in contest_votes if v > 0)}, total votes={sum(contest_votes):,.0f}, "
                   f"reporting units {units.get('reportingUnits')}/{units.get('totalUnits')}, source lastUpdated={detail.get('lastUpdated')}, isOfficialResults={detail.get('isOfficialResults')}")
        entry["evidence"] = [e for e in entry["evidence"] if e.get("kind") != "ev_general_endpoint"] + [
            {"kind": "ev_general_endpoint", "url": f"{api}/elections/{slug}/{public_id}", "utc": _now(), "summary": summary}
        ]
        entry["election"]["source_election_id"] = str(public_id)
        counting_window = counting_has_started()
        if production and not marker and str(detail.get('electionDate', ''))[:10] == GENERAL_DATE and (sum(contest_votes) == 0 or counting_window):
            entry["election"]["environment"] = "live"
            entry["readiness"] = "GENERAL_ENDPOINT_VERIFIED"
            entry["gaps"] = [g for g in entry["gaps"] if "No Nov 3 general-election endpoint" not in g]
            entry["gaps"].append(
                f"The general endpoint {public_id!r} is verified as a configured production feed ({len(items)} contests, {sum(contest_votes):,.0f} votes, reporting units {units.get('reportingUnits')}/"
                f"{units.get('totalUnits')} at {_now()}). Endpoint availability alone does not certify runtime contest, candidate or locality mappings; inspect the general crosswalk and /api/ops/us-general.")
            log.append(f"{entry['abbr']}: general {public_id!r} endpoint verified (production)")
        else:
            entry["election"]["environment"] = "test" if not production else "unverified"
            entry["gaps"].append(f"General listing {public_id!r} is not accepted: isProduction={detail.get('isProduction')}, name marker={marker.group(0) if marker else None}, "
                                 f"votes already present={sum(contest_votes):,.0f} (a feed that already shows votes before election night is not accepted as an empty production general).")
            log.append(f"{entry['abbr']}: general {public_id!r} NOT accepted")
    return log


# ---- Clarity / Scytl family (IA, SC) -----------------------------------------------------------------------------------------------------------------------
CLARITY_SITES = {
    "SC": "https://www.enr-scvotes.org/SC/elections.json",
    "IA": "https://electionresults.iowa.gov/IA/elections.json",
    "CO": "https://results.enr.clarityelections.com/CO/elections.json",
    "WV": "https://results.enr.clarityelections.com/WV/elections.json",
    "KY": "https://results.enr.clarityelections.com/KY/elections.json",
    "AR": "https://results.enr.clarityelections.com/AR/elections.json",
}


def discover_clarity_general(registry: dict, fetch=_ev_json) -> list[str]:
    """Read each Clarity site's OWN election list (elections.json) and record whether a 2026-11-03 election is listed. An empty list, a blocked request or a list without a
    November election leaves the state at DISCOVERY with that evidence; a listed election is recorded for the next step (reading its detail) but is not promoted here."""
    log = []
    for entry in registry["jurisdictions"]:
        url = CLARITY_SITES.get(entry["abbr"])
        if url is None:
            continue
        try:
            listing = fetch(url)
            error = None
        except Exception as exc:
            listing, error = None, f"{type(exc).__name__}: {exc}"
        if error is not None:
            summary = f"election list not readable ({error})"
            entry["gaps"].append(f"Clarity election list {url} could not be read by an automated request ({error}); not bypassed.")
            log.append(f"{entry['abbr']}: unreadable")
        else:
            items = listing if isinstance(listing, list) else []
            november = [i for i in items if isinstance(i, dict) and str(i.get("Date", "")).startswith("11/3/2026")]                 # Clarity lists dates as M/D/YYYY ...
            summary = f"election list has {len(items)} entries, {len(november)} dated 2026-11-03"
            names = [f"{i.get('ElectionName', '')} ({str(i.get('Date', '')).split(' ')[0]}, EID {i.get('EID')})" for i in items if isinstance(i, dict)][:3]
            if names:
                summary += f"; most recent listed: {names}"
            entry["gaps"].append(f"Clarity election list {url} shows {len(items)} elections and {len(november)} for 2026-11-03 on {_now()[:10]}.")
            log.append(f"{entry['abbr']}: {summary}")
        entry["evidence"] = [e for e in entry["evidence"] if e.get("kind") != "clarity_listing"] + [{"kind": "clarity_listing", "url": url, "utc": _now(), "summary": summary}]
        entry["gaps"] = list(dict.fromkeys(entry["gaps"]))
    return log


# ---- North Carolina State Board of Elections public download (S3 bucket dl.ncsbe.gov) ---------------------------------------------------------------------------
NCSBE_PRECINCT_ZIP = "https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/results_pct_20261103.zip"
NCSBE_MAX_DOWNLOAD = 50 * 1024 * 1024
NCSBE_MAX_UNCOMPRESSED = 200 * 1024 * 1024
NCSBE_REQUIRED_COLUMNS = ("County", "Election Date", "Precinct", "Contest Name", "Choice", "Choice Party", "Election Day", "Early Voting", "Absentee by Mail", "Provisional", "Total Votes")


def _fetch_bytes(url: str) -> bytes:
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "ElectionTerminal-source-discovery/1.0"})
    with urllib.request.urlopen(request, timeout=90) as response:
        body = response.read(NCSBE_MAX_DOWNLOAD + 1)
    if len(body) > NCSBE_MAX_DOWNLOAD:
        raise ValueError("download larger than the safety limit")
    return body


def summarize_ncsbe_precinct_zip(payload: bytes) -> dict:
    """Inspect North Carolina's official precinct-level results file WITHOUT trusting it: one text member, bounded size, required columns present, election date read from
    the data. Returns the facts that matter (counties, precincts, contests by kind, total votes so far)."""
    import csv
    import io
    import zipfile
    from collections import Counter

    archive = zipfile.ZipFile(io.BytesIO(payload))
    members = [i for i in archive.infolist() if not i.is_dir()]
    if len(members) != 1:
        raise ValueError(f"expected exactly one data file in the archive, found {len(members)}")
    member = members[0]
    if member.file_size > NCSBE_MAX_UNCOMPRESSED or "/" in member.filename or ".." in member.filename:
        raise ValueError(f"archive member {member.filename!r} is unsafe or too large ({member.file_size} bytes)")
    text = archive.read(member).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    missing = [c for c in NCSBE_REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f"result file is missing columns {missing}")
    counties, precincts, contests, dates = set(), set(), Counter(), set()
    rows = total_votes = 0
    for row in reader:
        rows += 1
        counties.add(row["County"])
        precincts.add((row["County"], row["Precinct"]))
        contests[row["Contest Name"]] += 1
        dates.add(row["Election Date"])
        total_votes += int(row["Total Votes"]) if row["Total Votes"].isdigit() else 0
    names = list(contests)
    return {
        "member": member.filename, "rows": rows, "counties": len(counties), "county_precinct_pairs": len(precincts), "contests": len(contests), "election_dates": sorted(dates),
        "total_votes": total_votes,
        "us_senate": sum(1 for n in names if n == "US SENATE"), "us_house": sum(1 for n in names if n.startswith("US HOUSE OF REPRESENTATIVES")),
        "nc_house": sum(1 for n in names if n.startswith("NC HOUSE OF REPRESENTATIVES")), "nc_senate": sum(1 for n in names if n.startswith("NC STATE SENATE") or n.startswith("NC SENATE")),
        "governor": sum(1 for n in names if "GOVERNOR" in n),
    }


def discover_ncsbe_general(registry: dict, fetch=_fetch_bytes) -> list[str]:
    entry = next(e for e in registry["jurisdictions"] if e["abbr"] == "NC")
    try:
        facts = summarize_ncsbe_precinct_zip(fetch(NCSBE_PRECINCT_ZIP))
    except Exception as exc:
        entry["gaps"].append(f"NCSBE precinct file could not be read ({type(exc).__name__}: {exc}).")
        entry["gaps"] = list(dict.fromkeys(entry["gaps"]))
        return ["NC: precinct file unreadable"]
    summary = (f"official precinct results file {facts['member']}: {facts['rows']} rows, {facts['counties']} counties, {facts['county_precinct_pairs']} county-precinct pairs, "
               f"{facts['contests']} contests (US Senate {facts['us_senate']}, US House {facts['us_house']}, NC House {facts['nc_house']}, NC Senate {facts['nc_senate']}, governor {facts['governor']}), "
               f"election dates {facts['election_dates']}, total votes so far {facts['total_votes']}; columns carry Election Day / Early Voting / Absentee by Mail / Provisional / Total Votes")
    entry["evidence"] = [e for e in entry["evidence"] if e.get("kind") != "ncsbe_precinct_file"] + [{"kind": "ncsbe_precinct_file", "url": NCSBE_PRECINCT_ZIP, "utc": _now(), "summary": summary}]
    entry["gaps"] = [g for g in entry["gaps"] if "No Nov 3 general-election endpoint" not in g]
    if facts["election_dates"] == ["11/03/2026"] and facts["counties"] == 100:
        entry["election"].update(environment="live", source_election_id="2026_11_03")
        entry["readiness"] = "GENERAL_ENDPOINT_VERIFIED"
        entry["gaps"].append(
            f"The NCSBE precinct file for 2026-11-03 is verified as an official general structure ({facts['total_votes']} votes so far; refreshed under the same name). "
            "Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; "
            "never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.")
        return [f"NC: official 2026-11-03 precinct file verified ({facts['contests']} contests, {facts['counties']} counties, {facts['total_votes']} votes)"]
    entry["gaps"].append(f"NCSBE precinct file did not match expectations (dates {facts['election_dates']}, counties {facts['counties']}); not accepted.")
    return ["NC: file not accepted"]


# ---- Ohio Secretary of State "Ohio Decides" -- IEEE 1622 election-results XML --------------------------------------------------------------------------------------
OHIO_XML_URL = "https://liveresults.ohiosos.gov/Api/v1/download?filename=VSSC1622XmlFileBlob"
OHIO_MAX_BYTES = 40 * 1024 * 1024


def summarize_1622_xml(payload: bytes) -> dict:
    """Facts from an IEEE 1622-2 ElectionReport without trusting it: no DTD/entities (so no entity-expansion tricks), bounded size, the machine IsTest flag, the Status, the
    publisher's own Notes, how many county reporting units and contests, and the total of every vote count in the file."""
    import xml.etree.ElementTree as ET

    if len(payload) > OHIO_MAX_BYTES:
        raise ValueError("report larger than the safety limit")
    head = payload[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in payload[:200000].lower():
        raise ValueError("a DTD/entity declaration is not allowed in a results file")
    root = ET.fromstring(payload)
    local = lambda tag: tag.rsplit("}", 1)[-1]                      # noqa: E731
    county_ids: set[str] = set()
    contests = 0
    votes = 0
    for element in root.iter():
        name = local(element.tag)
        if name == "GpUnit" and element.get("Type") == "County":
            county_ids.add(re.sub(r" county$", "", (element.get("Name") or str(len(county_ids))).strip(), flags=re.IGNORECASE).lower())   # Ohio lists each county twice: "Adams" and "Adams County"
        elif name == "Contest":
            contests += 1
        elif name == "VoteCounts":
            try:
                votes += int(element.get("Count") or 0)
            except ValueError:
                pass
    notes = " ".join((e.text or "").strip() for e in root if local(e.tag) == "Notes")
    return {
        "format": root.get("Format"), "is_test": (root.get("IsTest") or "").lower() == "true", "status": root.get("Status"), "generated": root.get("GeneratedDate"),
        "issuer": root.get("Issuer"), "notes": notes[:300], "counties": len(county_ids), "contests": contests, "total_votes": votes,
    }


def discover_ohio_general(registry: dict, fetch=_fetch_bytes) -> list[str]:
    entry = next(e for e in registry["jurisdictions"] if e["abbr"] == "OH")
    entry["gaps"] = [g for g in entry["gaps"] if not g.startswith(("Ohio Decides", "The Ohio results"))]
    try:
        facts = summarize_1622_xml(fetch(OHIO_XML_URL))
    except Exception as exc:
        entry["gaps"].append(f"The Ohio results XML could not be read ({type(exc).__name__}: {exc}).")
        return ["OH: results XML unreadable"]
    summary = (f"Ohio Decides IEEE 1622 XML ({facts['format']}, status {facts['status']}, generated {facts['generated']}): IsTest={facts['is_test']}, {facts['contests']} contests, "
               f"{facts['counties']} county reporting units, total votes {facts['total_votes']:,}; publisher note: {facts['notes']!r}")
    entry["evidence"] = [e for e in entry["evidence"] if e.get("kind") != "oh_enr_xml"] + [{"kind": "oh_enr_xml", "url": OHIO_XML_URL, "utc": _now(), "summary": summary}]
    entry["gaps"] = [g for g in entry["gaps"] if "No Nov 3 general-election endpoint" not in g]
    if facts["is_test"]:
        entry["election"].update(environment="test", source_election_id="VSSC1622XmlFileBlob")
        entry["readiness"] = "TEST_FIXTURE_VERIFIED"
        entry["gaps"].append(
            "Ohio Decides serves the statewide report as IEEE 1622 XML with per-county vote counts, but on 2026-10-22 it is a TEST feed: IsTest=true and the publisher's note says the totals are "
            "mock elections run in preparation for November 3. It cannot be promoted to production until IsTest is false; re-check on election night. County detail exists in the file (one VoteCounts "
            "per county GpUnit); contest/candidate mapping and the unit crosswalk are not built.")
        return [f"OH: TEST feed recognised ({facts['contests']} contests, {facts['counties']} counties, IsTest=true) -- not promoted"]
    if facts["counties"] == 88 and (facts["total_votes"] == 0 or counting_has_started()):
        entry["election"].update(environment="live", source_election_id="VSSC1622XmlFileBlob")
        entry["readiness"] = "GENERAL_ENDPOINT_VERIFIED"
        entry["gaps"].append(f"The Ohio results XML (IsTest=false) is verified as a production feed ({facts['contests']} contests, 88 counties, {facts['total_votes']} votes); XML-to-app mappings require separate verification.")
        return ["OH: production feed verified"]
    entry["gaps"].append(f"Ohio results XML not accepted: IsTest={facts['is_test']}, counties={facts['counties']}, total votes={facts['total_votes']}.")
    return ["OH: file not accepted"]


# ---- Candidate results portals (reachability + platform fingerprint, nothing promoted) ----------------------------------------------------------------------------
# Election-night portals found by following each state's official pages / known hostnames. This records WHAT is reachable and which platform it looks like, so the next adapter can
# be chosen by family; it never marks a state beyond DISCOVERY.
PORTALS = {
    "PA": ["https://www.electionreturns.pa.gov/"],
    "NY": ["https://results.elections.ny.gov/"],
    "IN": ["https://enr.indianavoters.in.gov/site/index.html"],
    "MO": ["https://enr.sos.mo.gov/"],
    "TN": ["https://tnmap.tn.gov/electionresults/"],
    "ND": ["https://results.sos.nd.gov/"],
    "SD": ["https://electionresults.sd.gov/"],
    "NE": ["https://electionresults.nebraska.gov/"],
    "LA": ["https://voterportal.sos.la.gov/"],
    "VT": ["https://electionarchive.vermont.gov/"],
    "DC": ["https://electionresults.dcboe.org/"],
    "HI": ["https://elections.hawaii.gov/election-results/"],
    "IL": ["https://www.elections.il.gov/electionoperations/electionresults.aspx"],
    "MD": ["https://elections.maryland.gov/elections/2026/index.html"],
}
PORTAL_FINGERPRINTS = {
    "hart": r"hart", "electionstats": r"electionstats", "ieee1622": r"1622", "enhanced_voting": r"results/public", "clarity_scytl": r"clarity|scytl",
    "tenex": r"tenex", "knowink": r"knowink", "civix": r"civix", "enrapi": r"enrapi",
}


def _fetch_page(url: str) -> tuple[int, str, str]:
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "ElectionTerminal-source-discovery/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status, response.geturl(), response.read(2_000_000).decode("utf-8", "ignore")


def discover_portals(registry: dict, fetch=_fetch_page) -> list[str]:
    log = []
    for entry in registry["jurisdictions"]:
        for url in PORTALS.get(entry["abbr"], []):
            try:
                status, final, html = fetch(url)
            except Exception as exc:
                summary = f"portal {url} not readable ({type(exc).__name__}: {str(exc)[:80]})"
            else:
                title = re.search(r"<title[^>]*>([^<]*)", html, re.IGNORECASE)
                found = sorted(name for name, pattern in PORTAL_FINGERPRINTS.items() if re.search(pattern, html, re.IGNORECASE))
                general = bool(re.search(r"november\s+3,?\s+2026|2026\s+general", html, re.IGNORECASE))
                summary = (f"portal {url}: HTTP {status}, title {(title.group(1).strip() if title else '')[:60]!r}, platform hints {found or 'none'}, "
                           f"mentions a 2026 general: {general}, final URL {final}")
            entry["evidence"] = [e for e in entry["evidence"] if not (e.get("kind") == "portal_probe" and e.get("url") == url)] + [
                {"kind": "portal_probe", "url": url, "utc": _now(), "summary": summary}]
            log.append(f"{entry['abbr']}: {summary[:150]}")
    return log


# ---- check ------------------------------------------------------------------------------------------------------------------------------------------------
def check(registry: dict) -> list[str]:
    """Stage A gate. Returns a list of problems (empty = pass)."""
    problems: list[str] = []
    entries = registry.get("jurisdictions", [])
    abbrs = [e["abbr"] for e in entries]
    fips = [e["fips"] for e in entries]
    expected = {s[0] for s in STATES}
    if len(entries) != 51 or len(set(abbrs)) != 51 or len(set(fips)) != 51:
        problems.append(f"expected exactly 51 unique jurisdictions, found {len(entries)} entries / {len(set(abbrs))} abbreviations / {len(set(fips))} FIPS")
    if set(abbrs) != expected:
        problems.append(f"jurisdiction set differs from the plan: missing {sorted(expected - set(abbrs))}, extra {sorted(set(abbrs) - expected)}")
    for e in entries:
        tag = e.get("abbr")
        if e.get("readiness") not in READINESS:
            problems.append(f"{tag}: invalid readiness {e.get('readiness')!r}")
        if e.get("readiness") == "LIVE_VERIFIED" and e.get("election", {}).get("environment") != "live":
            problems.append(f"{tag}: LIVE_VERIFIED requires a verified live (non-test) environment")
        if e.get("readiness") == "TEST_FIXTURE_VERIFIED" and e.get("election", {}).get("environment") != "test":
            problems.append(f"{tag}: TEST_FIXTURE_VERIFIED entries must be marked environment=test")
        url = e.get("authority", {}).get("discovery_url", "")
        if urlparse(url).scheme != "https":
            problems.append(f"{tag}: discovery URL must be HTTPS ({url!r})")
        caps = e.get("capabilities", {})
        for key in CAPABILITY_KEYS:
            for scope in ("statewide", "local_detail"):
                if caps.get(key, {}).get(scope) not in CAPABILITY_VALUES:
                    problems.append(f"{tag}: capability {key}.{scope} missing or invalid")
        if e.get("readiness") == "DISCOVERY" and any(v.get(s) not in ("unknown", "not_applicable") for v in caps.values() for s in ("statewide", "local_detail")):
            problems.append(f"{tag}: capabilities were asserted without evidence (readiness is still DISCOVERY)")
        if e.get("readiness") not in ("DISCOVERY", "TEST_FIXTURE_VERIFIED") and not [x for x in e.get("evidence", []) if x.get("kind") != "discovery_probe"]:
            problems.append(f"{tag}: readiness {e['readiness']} has no supporting evidence")
        if not e.get("gaps"):
            problems.append(f"{tag}: unknown limitations must be listed in gaps")
        for feed_group in ("clarity_statewide", "enhanced_voting"):
            for feed in e.get("configured_feeds", {}).get(feed_group, []):
                chosen = e.get("election", {}).get("source_election_id")
                confirmed_general = any(f"id '{chosen}' date {GENERAL_DATE}" in x.get("summary", "") for x in e.get("evidence", []))      # the platform itself dates this id 2026-11-03
                if chosen == str(feed.get("election_id")) and e["readiness"] in ("GENERAL_ENDPOINT_VERIFIED", "LIVE_VERIFIED") and not confirmed_general:
                    problems.append(f"{tag}: configured primary/special event {feed.get('election_id')} was promoted to the general")
    mn = next((e for e in entries if e.get("abbr") == "MN"), None)
    if mn and not any("TEST RESULTS" in g for g in mn.get("gaps", [])):
        problems.append("MN: the November test-results warning (R3) must stay in the registry")
    dc = next((e for e in entries if e.get("abbr") == "DC"), None)
    if dc and "SENATE" in dc.get("database_general_contests", {}):
        problems.append("DC: the database lists a Senate race for D.C., which has none")
    if dc and "GOVERNOR" in dc.get("database_general_contests", {}) and not any("Mayor" in g for g in dc.get("gaps", [])):
        problems.append("DC: its GOVERNOR-typed race (the Mayor) must be documented in gaps")
    return problems


# ---- report -----------------------------------------------------------------------------------------------------------------------------------------------
def render_report(registry: dict) -> str:
    entries = registry["jurisdictions"]
    lines = [
        "# 2026 general election results -- source registry gap report",
        "",
        f"Generated {registry['generated_utc']} from `ingestion/us_2026_results_sources.json` (schema {registry['schema_version']}). 51 jurisdictions.",
        "Readiness reflects PROVEN facts only. DISCOVERY means no Nov 3 general feed has been verified; a reachable homepage is not a results feed. GENERAL_ENDPOINT_VERIFIED means the "
        "official site's own listing/detail shows a production general election dated 2026-11-03, still empty (no votes) -- not that contests or local detail are mapped.",
        "",
        "| State | Units | Map units | Existing adapters (any election) | DB general contests | Discovery probe | Readiness |",
        "|---|---|---|---|---|---|---|",
    ]
    for e in entries:
        probe = e.get("probe") or {}
        probe_text = "not probed" if not probe else (f"HTTP {probe['status']}" + (" (redirected host)" if probe.get("redirected_host") else "")) if probe.get("status") else f"failed: {probe.get('error')}"
        contests = ", ".join(f"{k} {v}" for k, v in sorted(e["database_general_contests"].items())) or "none"
        adapters = ", ".join(a.replace("ResultsProvider", "") for a in e["existing_adapters"]) or "-"
        if e["configured_feeds"]["clarity_statewide"] or e["configured_feeds"]["enhanced_voting"] or e["configured_feeds"]["clarity_county"]:
            adapters += " + vendor config"
        lines.append(f"| {e['abbr']} | {e['reporting_unit_class']} | {e['expected_map_units']} | {adapters} | {contests} | {probe_text} | {e['readiness']} |")
    lines += ["", "## Summary", ""]
    probed = [e for e in entries if e.get("probe")]
    ok = [e for e in probed if e["probe"].get("status") and e["probe"]["status"] < 400]
    lines += [
        f"- Jurisdictions with an existing adapter in code: {sum(1 for e in entries if e['existing_adapters'])} (declared coverage, not general-election proof).",
        f"- Jurisdictions with vendor (Clarity/Enhanced Voting) configuration: {sum(1 for e in entries if any(e['configured_feeds'][k] for k in ('clarity_statewide', 'clarity_county', 'enhanced_voting')))} (all earlier primaries/specials).",
        f"- Discovery URLs probed: {len(probed)}; reachable (HTTP < 400): {len(ok)}; blocked/failed: {len(probed) - len(ok)}.",
        f"- Verified Nov 3 general endpoints (production): {sum(1 for e in entries if e['readiness'] == 'GENERAL_ENDPOINT_VERIFIED')} ({', '.join(e['abbr'] for e in entries if e['readiness'] == 'GENERAL_ENDPOINT_VERIFIED') or 'none'}). Verified live with votes: {sum(1 for e in entries if e['readiness'] in ('LIVE_VERIFIED', 'CERTIFIED'))}.",
        "",
        "## Per-state gaps",
        "",
    ]
    for e in entries:
        lines.append(f"### {e['abbr']} -- {e['name']}")
        for gap in e["gaps"]:
            lines.append(f"- {gap}")
        probe = e.get("probe") or {}
        if probe.get("status") and probe["status"] >= 400:
            lines.append(f"- Discovery URL answered HTTP {probe['status']} to an automated request; use the official site in a browser to find the results location (recorded, not worked around).")
        if probe.get("error"):
            lines.append(f"- Discovery URL request failed ({probe['error']}); official fallback research needed.")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    command = argv[0] if argv else "check"
    sys.path.insert(0, str(ROOT))
    if command == "build":
        existing = load_registry() if REGISTRY_PATH.exists() else None
        registry = build_registry(existing)
        write_registry(registry)
        print(f"wrote {REGISTRY_PATH} ({len(registry['jurisdictions'])} jurisdictions)")
        return 0
    if command == "probe":
        registry = load_registry()
        probe_all(registry)
        registry["generated_utc"] = _now()
        write_registry(registry)
        ok = sum(1 for e in registry["jurisdictions"] if e["probe"]["status"] and e["probe"]["status"] < 400)
        print(f"probed {len(registry['jurisdictions'])} discovery URLs: {ok} reachable")
        return 0
    if command == "enhanced-voting":
        registry = load_registry()
        for line in discover_enhanced_voting_general(registry):
            print(line)
        registry["generated_utc"] = _now()
        write_registry(registry)
        return 0
    if command == "portals":
        registry = load_registry()
        for line in discover_portals(registry):
            print(line)
        registry["generated_utc"] = _now()
        write_registry(registry)
        return 0
    if command == "ohio":
        registry = load_registry()
        for line in discover_ohio_general(registry):
            print(line)
        registry["generated_utc"] = _now()
        write_registry(registry)
        return 0
    if command == "ncsbe":
        registry = load_registry()
        for line in discover_ncsbe_general(registry):
            print(line)
        registry["generated_utc"] = _now()
        write_registry(registry)
        return 0
    if command == "clarity":
        registry = load_registry()
        for line in discover_clarity_general(registry):
            print(line)
        registry["generated_utc"] = _now()
        write_registry(registry)
        return 0
    if command == "check":
        problems = check(load_registry())
        for problem in problems:
            print("FAIL:", problem)
        print("Stage A gate:", "PASS" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    if command == "report":
        REPORT_PATH.write_text(render_report(load_registry()), encoding="utf-8")
        print(f"wrote {REPORT_PATH}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
