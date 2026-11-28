"""Stage A of the 2026 all-states results plan (improvements.txt, 2026-10-22): the 51-jurisdiction source registry and its gate. Offline: the registry file is read as committed;
probes use a fake HTTP client."""
import copy
import json
import re

import pytest

from ingestion import us_2026_results_sources as src


@pytest.fixture(scope="module")
def registry():
    return src.load_registry()


def test_the_committed_registry_passes_the_stage_a_gate(registry):
    assert src.check(registry) == []


def test_exactly_fifty_states_and_dc_each_once(registry):
    abbrs = [e["abbr"] for e in registry["jurisdictions"]]
    assert len(abbrs) == 51 == len(set(abbrs)) and "DC" in abbrs
    assert len({e["fips"] for e in registry["jurisdictions"]}) == 51
    assert all(e["fips"].isdigit() and len(e["fips"]) == 2 for e in registry["jurisdictions"])             # strings, leading zeros preserved


ENDPOINT_VERIFIED = {"VA", "WA", "NC", "UT", "RI"}                                                      # (Ohio is TEST_FIXTURE_VERIFIED, below)                                                                    # production 2026-11-03 generals found empty: Enhanced Voting (VA, WA), NCSBE file (NC)
ENDPOINT_VERIFIED.add('GA')  # positively verified production feed discovered on Nov. 3
EV_VERIFIED = {"VA", "WA", "UT", "RI", "GA"}


def test_nothing_is_claimed_beyond_the_evidence(registry):
    for e in registry["jurisdictions"]:
        if e["abbr"] == "OH":
            assert e["readiness"] == "GENERAL_ENDPOINT_VERIFIED" and e["election"]["environment"] == "live"      # the Ohio Decides XML turned production (IsTest=False) once the general was counted
            assert any(x["kind"] == "oh_enr_xml" and "IsTest=False" in x["summary"] for x in e["evidence"])
            assert e["gaps"]                                                                                      # a verified endpoint alone does not certify mapped live delivery
            assert all(v["statewide"] == "unknown" and v["local_detail"] == "unknown" for v in e["capabilities"].values())
            continue
        assert e["readiness"] == ("GENERAL_ENDPOINT_VERIFIED" if e["abbr"] in ENDPOINT_VERIFIED else "DISCOVERY"), e["abbr"]
        if e["abbr"] in ENDPOINT_VERIFIED:
            assert e["election"]["environment"] == "live" and e["election"]["source_election_id"]
            if e["abbr"] in EV_VERIFIED:
                assert any(x["kind"] == "ev_general_endpoint" and "isProduction=True" in x["summary"] and re.search(r"contests with votes=\d+", x["summary"]) for x in e["evidence"])       # 0 before the count, the real number after
            else:
                assert any(x["kind"] == "ncsbe_precinct_file" and re.search(r"total votes so far \d+|county-precinct pairs", x["summary"]) for x in e["evidence"])
            assert e['gaps']  # endpoint checks alone do not certify mapped live delivery
        else:
            assert e["election"]["environment"] == "unverified" and e["election"]["source_election_id"] is None
        assert all(v["statewide"] == "unknown" and v["local_detail"] == "unknown" for v in e["capabilities"].values())          # no contest/locality mapping is proven yet
        assert e["gaps"], e["abbr"]


def test_new_england_states_use_town_units_and_dc_wards(registry):
    by = {e["abbr"]: e for e in registry["jurisdictions"]}
    for abbr in ("CT", "MA", "ME", "NH", "RI", "VT"):
        assert by[abbr]["reporting_unit_class"] == "new_england_town_city", abbr
    assert by["DC"]["reporting_unit_class"] == "dc_ward_precinct" and by["AK"]["reporting_unit_class"] == "alaska_election_district"
    assert all(by[a]["reporting_unit_class"] == "county_equivalent" for a in ("TX", "PA", "MI", "WI"))


def test_known_hazards_are_carried_into_the_registry(registry):
    by = {e["abbr"]: e for e in registry["jurisdictions"]}
    assert any("TEST RESULTS" in g for g in by["MN"]["gaps"])                                       # the Minnesota test feed (R3)
    assert any("11001" in g for g in by["DC"]["gaps"]) and any("Mayor" in g for g in by["DC"]["gaps"])
    assert any("PRIMAR" in g for g in by["VA"]["gaps"]) and any("PRIMAR" in g for g in by["WA"]["gaps"]) and any("PRIMAR" in g for g in by["IA"]["gaps"])
    assert "SENATE" not in by["DC"]["database_general_contests"]                                      # D.C. has no senators


def test_vendor_primary_events_are_not_presented_as_general_feeds(registry):
    by = {e["abbr"]: e for e in registry["jurisdictions"]}
    for abbr in ("VA", "WA", "IA", "SC"):
        configured = by[abbr]["configured_feeds"]
        assert configured["clarity_statewide"] or configured["enhanced_voting"] or by[abbr]["existing_adapters"], abbr
        chosen = by[abbr]["election"]["source_election_id"]
        assert chosen is None or ("Primary" not in chosen and "08" not in chosen[-2:] and "0804" not in chosen)       # a configured primary/special id is never taken as the general id
        if chosen:                                                                                       # a configured election may be the general only if the platform itself dated it 2026-11-03
            assert any(f"id '{chosen}' date 2026-11-03" in x["summary"] for x in by[abbr]["evidence"])
        if abbr in ("IA", "SC"):
            assert by[abbr]["election"]["source_election_id"] is None                                    # no general endpoint found for these yet


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda r: r["jurisdictions"].append(copy.deepcopy(r["jurisdictions"][0])), "51 unique"),
        (lambda r: r["jurisdictions"].pop(), "differs from the plan"),
        (lambda r: r["jurisdictions"][0].update(readiness="WORKS"), "invalid readiness"),
        (lambda r: r["jurisdictions"][1]["capabilities"]["us_senate"].update(statewide="official_totals"), "without evidence"),
        (lambda r: r["jurisdictions"][2].update(readiness="MAPPING_VERIFIED"), "no supporting evidence"),
        (lambda r: r["jurisdictions"][3].update(readiness="LIVE_VERIFIED"), "LIVE_VERIFIED requires"),
        (lambda r: r["jurisdictions"][4]["authority"].update(discovery_url="http://example.org/"), "must be HTTPS"),
        (lambda r: r["jurisdictions"][5].update(gaps=[]), "gaps"),
        (lambda r: next(e for e in r["jurisdictions"] if e["abbr"] == "MN").update(gaps=["x"]), "MN: the November test-results warning"),
        (lambda r: next(e for e in r["jurisdictions"] if e["abbr"] == "DC")["database_general_contests"].update(SENATE=1), "D.C., which has none"),
        (lambda r: next(e for e in r["jurisdictions"] if e["abbr"] == "TX").update(readiness="TEST_FIXTURE_VERIFIED"), "marked environment=test"),
    ],
)
def test_the_gate_rejects_bad_registries(registry, mutate, expected):
    broken = copy.deepcopy(registry)
    mutate(broken)
    problems = src.check(broken)
    assert any(expected in p for p in problems), problems


def test_a_configured_primary_promoted_to_the_general_is_rejected(registry):
    broken = copy.deepcopy(registry)
    va = next(e for e in broken["jurisdictions"] if e["abbr"] == "VA")
    feed = va["configured_feeds"]["enhanced_voting"][0]
    va["election"]["source_election_id"] = str(feed["election_id"])
    va["election"]["environment"] = "live"
    va["readiness"] = "LIVE_VERIFIED"
    va["evidence"].append({"kind": "replay", "url": "x", "utc": "2026-11-03T00:00:00+00:00", "summary": "x"})
    assert any("promoted to the general" in p for p in src.check(broken))


def test_probe_records_status_errors_and_redirected_hosts_without_calling_anything_a_feed():
    class Response:
        status_code = 200
        url = "https://new.example.gov/elections"
        headers = {"content-type": "text/html; charset=utf-8"}
        content = b"<html></html>"

    class Client:
        def get(self, url):
            if "down" in url:
                raise TimeoutError("timed out")
            return Response()

    ok = src.probe_url(Client(), "https://old.example.gov/elections")
    assert ok["status"] == 200 and ok["redirected_host"] is True and ok["content_type"] == "text/html" and ok["bytes"] == 13 and ok["error"] is None
    down = src.probe_url(Client(), "https://down.example.gov/")
    assert down["status"] is None and "TimeoutError" in down["error"]


def test_report_lists_every_jurisdiction_and_states_no_feed_is_verified(registry):
    text = src.render_report(registry)
    for e in registry["jurisdictions"]:
        assert f"| {e['abbr']} |" in text and f"### {e['abbr']} --" in text
    assert "Verified Nov 3 general endpoints (production): 7 (GA, NC, OH, RI, UT, VA, WA)" in text
    json.loads(src.REGISTRY_PATH.read_text(encoding="utf-8"))                                           # the committed file is valid JSON


def test_enhanced_voting_discovery_accepts_only_a_production_general_without_test_markers(monkeypatch):
    monkeypatch.setattr(src,'counting_has_started',lambda:False)
    def make(production, name, votes=0):
        def fetch(url):
            if "/jurisdictions/" in url and "/Georgia" in url:
                return {"elections": [{"publicElectionId": "old", "electionDate": "2026-08-04", "name": [{"languageId": "en", "text": "2026 August Primary"}]}]}   # no general listed yet
            if "/jurisdictions/" in url:
                return {"elections": [{"publicElectionId": "gen-1", "electionDate": "2026-11-03", "name": [{"languageId": "en", "text": name}]},
                                      {"publicElectionId": "old", "electionDate": "2026-08-04", "name": [{"languageId": "en", "text": "2026 August Primary"}]}]}
            if url.endswith("/ballot-items"):
                return {"data": [{"id": "1", "voteTotal": votes, "reportingStatus": {"reportingUnits": 0, "totalUnits": 133}}]}
            return {"electionDate": "2026-11-03", "isProduction": production, "ballotItemCount": 1, "contestGroups": [], "totalVoters": 0.0, "ballotsCast": 0.0, "lastUpdated": "2026-10-22T00:00:00Z", "isOfficialResults": False}
        return fetch

    def fresh():
        reg = copy.deepcopy(src.load_registry())
        for e in reg["jurisdictions"]:                                                                  # start from a clean DISCOVERY state for the two EV states
            if e["abbr"] in EV_VERIFIED:
                e.update(readiness="DISCOVERY", evidence=[x for x in e["evidence"] if x["kind"] != "ev_general_endpoint"])
                e["election"].update(environment="unverified", source_election_id=None)
        return reg

    ok = fresh()
    log = src.discover_enhanced_voting_general(ok, fetch=make(True, "2026 November General"))
    assert len(log) == 5 and sum("endpoint verified" in line for line in log) == 4 and sum("no general listed" in line for line in log) == 1
    assert {e["abbr"] for e in ok["jurisdictions"] if e["readiness"] == "GENERAL_ENDPOINT_VERIFIED"} == (ENDPOINT_VERIFIED - {'GA'}) | {'OH'}
    assert src.check(ok) == []

    for production, name, votes in ((False, "2026 November General", 0), (True, "2026 November General - TEST", 0), (True, "2026 November General", 1200)):
        bad = fresh()
        src.discover_enhanced_voting_general(bad, fetch=make(production, name, votes))
        assert all(e["readiness"] == "DISCOVERY" for e in bad["jurisdictions"] if e["abbr"] in EV_VERIFIED), (production, name, votes)
        assert all(e["election"]["environment"] != "live" for e in bad["jurisdictions"] if e["abbr"] in EV_VERIFIED)

    monkeypatch.setattr(src,'counting_has_started',lambda:True)
    counted=fresh()
    src.discover_enhanced_voting_general(counted,fetch=make(True,'2026 November General',1200))
    assert all(e['readiness']=='GENERAL_ENDPOINT_VERIFIED' for e in counted['jurisdictions'] if e['abbr'] in EV_VERIFIED-{'GA'})
    test=fresh()
    src.discover_enhanced_voting_general(test,fetch=make(False,'2026 November General',1200))
    assert all(e['election']['environment']!='live' for e in test['jurisdictions'] if e['abbr'] in EV_VERIFIED)


def test_clarity_discovery_records_empty_listed_and_blocked_lists_without_promoting_anything():
    reg = copy.deepcopy(src.load_registry())

    def fetch(url):
        if "scvotes" in url:
            return []
        if "iowa" in url:
            raise PermissionError("403 Forbidden")
        return [{"State": "XX", "EID": "1", "ElectionName": "2026 Primary", "Date": "6/30/2026 12:00:00 AM"}]          # the other Clarity sites: a primary only

    log = src.discover_clarity_general(reg, fetch=fetch)
    by = {e["abbr"]: e for e in reg["jurisdictions"]}
    assert len(log) == len(src.CLARITY_SITES) and by["SC"]["readiness"] == "DISCOVERY" and by["IA"]["readiness"] == "DISCOVERY"
    assert any(x["kind"] == "clarity_listing" and "0 entries" in x["summary"] for x in by["SC"]["evidence"])
    assert any(x["kind"] == "clarity_listing" and "not readable" in x["summary"] for x in by["IA"]["evidence"])

    reg2 = copy.deepcopy(src.load_registry())
    src.discover_clarity_general(reg2, fetch=lambda url: [{"State": "SC", "EID": "130001", "ElectionName": "2026 General", "Date": "11/3/2026 12:00:00 AM"}])
    sc2 = next(e for e in reg2["jurisdictions"] if e["abbr"] == "SC")
    assert sc2["readiness"] == "DISCOVERY" and any("1 dated 2026-11-03" in x["summary"] for x in sc2["evidence"])      # listed, but not verified/mapped: not promoted here
    assert src.check(reg2) == []


def _nc_zip(rows, date="11/03/2026", extra_members=0, columns=None):
    import io
    import zipfile

    header = columns or ["County", "Election Date", "Precinct", "Contest Group ID", "Contest Type", "Contest Name", "Choice", "Choice Party", "Vote For", "Election Day", "Early Voting", "Absentee by Mail", "Provisional", "Total Votes", "Real Precinct"]
    lines = ["\t".join(header)] + ["\t".join(r) for r in rows]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("results_pct_20261103.txt", "\n".join(lines))
        for n in range(extra_members):
            z.writestr(f"extra{n}.txt", "x")
    return buf.getvalue()


def _nc_row(county, contest, votes="0", date="11/03/2026"):
    return [county, date, "01", "1", "S", contest, "Cand", "REP", "1", votes, "0", "0", "0", votes, "Y"]


def test_ncsbe_file_summary_reads_counts_and_refuses_unsafe_or_malformed_archives():
    rows = [_nc_row(f"C{n:03}", c) for n in range(100) for c in ("US SENATE", "US HOUSE OF REPRESENTATIVES DISTRICT 01", "NC HOUSE OF REPRESENTATIVES DISTRICT 001")]
    facts = src.summarize_ncsbe_precinct_zip(_nc_zip(rows))
    assert facts["counties"] == 100 and facts["contests"] == 3 and facts["us_senate"] == 1 and facts["us_house"] == 1 and facts["nc_house"] == 1 and facts["total_votes"] == 0
    assert facts["election_dates"] == ["11/03/2026"] and facts["governor"] == 0
    with pytest.raises(ValueError, match="exactly one"):
        src.summarize_ncsbe_precinct_zip(_nc_zip(rows, extra_members=1))
    with pytest.raises(ValueError, match="missing columns"):
        src.summarize_ncsbe_precinct_zip(_nc_zip(rows, columns=["County", "Election Date"]))


def test_ncsbe_discovery_accepts_only_the_november_file_with_all_counties_and_never_trusts_votes_blindly():
    reg = copy.deepcopy(src.load_registry())
    nc = next(e for e in reg["jurisdictions"] if e["abbr"] == "NC")
    nc.update(readiness="DISCOVERY", evidence=[], gaps=["No Nov 3 general-election endpoint x"])
    nc["election"].update(environment="unverified", source_election_id=None)
    good = _nc_zip([_nc_row(f"C{n:03}", "US SENATE") for n in range(100)])
    assert "verified" in src.discover_ncsbe_general(reg, fetch=lambda url: good)[0] and nc["readiness"] == "GENERAL_ENDPOINT_VERIFIED" and src.check(reg) == []

    for bad in (_nc_zip([_nc_row(f"C{n:03}", "US SENATE") for n in range(60)]), _nc_zip([_nc_row(f"C{n:03}", "US SENATE", date="03/03/2026") for n in range(100)])):
        reg2 = copy.deepcopy(src.load_registry())
        nc2 = next(e for e in reg2["jurisdictions"] if e["abbr"] == "NC")
        nc2.update(readiness="DISCOVERY", evidence=[])
        nc2["election"].update(environment="unverified", source_election_id=None)
        assert "not accepted" in src.discover_ncsbe_general(reg2, fetch=lambda url, b=bad: b)[0] and nc2["readiness"] == "DISCOVERY"

    def boom(url):
        raise ConnectionError("down")

    reg3 = copy.deepcopy(src.load_registry())
    assert "unreadable" in src.discover_ncsbe_general(reg3, fetch=boom)[0]


def _ohio_xml(is_test=True, votes=0, counties=88, doctype=False):
    units = "".join(f'<GpUnit ObjectId="_u{n}" Name="C{n}" Type="County"/><GpUnit ObjectId="_v{n}" Name="C{n} County" Type="County"/>' for n in range(counties))     # listed twice, as in the real file
    selection = f'<VoteCounts Type="Total" Count="{votes}"><GpUnitId>_u1</GpUnitId></VoteCounts>'
    head = '<!DOCTYPE x [<!ENTITY a "b">]>' if doctype else ""
    return (f'{head}<ElectionReport xmlns="urn:x" Format="SummaryContest" GeneratedDate="2026-10-23T01:06:34Z" IsTest="{str(is_test).lower()}" Issuer="Ohio" Status="UnofficialPartial">'
            f'<Notes>The totals are mock elections performed in preparation for November 3.</Notes><GpUnitCollection>{units}</GpUnitCollection>'
            f'<Election><Contest Name="Governor"><BallotSelection><VoteCountsCollection>{selection}</VoteCountsCollection></BallotSelection></Contest></Election></ElectionReport>').encode()


def test_ohio_xml_summary_counts_unique_counties_votes_and_the_test_flag():
    facts = src.summarize_1622_xml(_ohio_xml(is_test=True, votes=7))
    assert facts["is_test"] is True and facts["counties"] == 88 and facts["contests"] == 1 and facts["total_votes"] == 7 and "mock" in facts["notes"]
    assert src.summarize_1622_xml(_ohio_xml(is_test=False))["is_test"] is False
    with pytest.raises(ValueError, match="DTD"):
        src.summarize_1622_xml(_ohio_xml(doctype=True))
    with pytest.raises(ValueError, match="larger"):
        src.summarize_1622_xml(b"x" * (src.OHIO_MAX_BYTES + 1))


def test_ohio_test_feed_is_recognised_but_never_promoted_and_only_a_clean_production_feed_is(monkeypatch):
    monkeypatch.setattr(src,'counting_has_started',lambda:False)
    def fresh():
        reg = copy.deepcopy(src.load_registry())
        oh = next(e for e in reg["jurisdictions"] if e["abbr"] == "OH")
        oh.update(readiness="DISCOVERY", evidence=[])
        oh["election"].update(environment="unverified", source_election_id=None)
        return reg, oh

    reg, oh = fresh()
    assert "TEST feed" in src.discover_ohio_general(reg, fetch=lambda url: _ohio_xml(is_test=True))[0]
    assert oh["readiness"] == "TEST_FIXTURE_VERIFIED" and oh["election"]["environment"] == "test" and src.check(reg) == []
    for payload in (_ohio_xml(is_test=False, votes=500), _ohio_xml(is_test=False, counties=40)):                 # votes already present / not all 88 counties: not accepted
        reg, oh = fresh()
        assert "not accepted" in src.discover_ohio_general(reg, fetch=lambda url, p=payload: p)[0] and oh["readiness"] == "DISCOVERY"
    reg, oh = fresh()
    assert "verified" in src.discover_ohio_general(reg, fetch=lambda url: _ohio_xml(is_test=False))[0] and oh["readiness"] == "GENERAL_ENDPOINT_VERIFIED" and src.check(reg) == []


def test_portal_probe_records_reachability_and_platform_hints_without_promoting_anything():
    pages = {
        "https://results.sos.nd.gov/": (200, "https://results.sos.nd.gov/", "<title>North Dakota Secretary of State</title> powered by Hart InterCivic"),
        "https://results.elections.ny.gov/": (200, "https://results.elections.ny.gov/", "<title>Elections Database</title> ElectionStats ... 2026 General Election"),
    }

    def fetch(url):
        if url in pages:
            return pages[url]
        raise TimeoutError("no answer")

    reg = copy.deepcopy(src.load_registry())
    before = {e["abbr"]: e["readiness"] for e in reg["jurisdictions"]}
    log = src.discover_portals(reg, fetch=fetch)
    by = {e["abbr"]: e for e in reg["jurisdictions"]}
    assert any("platform hints ['hart']" in x["summary"] for x in by["ND"]["evidence"] if x["kind"] == "portal_probe")
    assert any("electionstats" in x["summary"] and "mentions a 2026 general: True" in x["summary"] for x in by["NY"]["evidence"] if x["kind"] == "portal_probe")
    assert any("not readable" in x["summary"] for x in by["PA"]["evidence"] if x["kind"] == "portal_probe")
    assert {e["abbr"]: e["readiness"] for e in reg["jurisdictions"]} == before and len(log) == sum(len(v) for v in src.PORTALS.values())          # evidence only
