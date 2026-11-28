"""Live CSV delivery, wakeups and actual tooltip/bridge JavaScript behaviour."""
import asyncio
import base64
import json
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import routes_live
from app.services import israel_cec_sources as sources
from app.services import israel_updater as updater
from ingestion import israel_cec_import as imp
from ingestion import israel_cec_relay as relay

ROOT = Path(__file__).resolve().parents[1]
CSV = "שם ישוב,סמל ישוב,בזב,מצביעים,פסולים,כשרים,מחל,דרך\nעיר,1,100,80,2,78,50,28\n"
ORIGIN = "https://votes26.bechirot.gov.il"


def test_verified_live_csv_delivery_is_readable_and_wakes_the_updater(monkeypatch, tmp_path):
    app = FastAPI()
    app.include_router(routes_live.router)
    client = TestClient(app, client=("127.0.0.1", 50000))
    original = relay.store
    monkeypatch.setattr(relay, "store", lambda e: original(e, tmp_path))
    wakes = []
    monkeypatch.setattr(updater, "request_refresh", lambda digest: wakes.append(digest))
    entry = {"url": "https://media26.bechirot.gov.il/files/expc.csv?", "status": 200, "contentType": "text/csv", "body": CSV}
    accepted = client.post("/api/israel/relay", content=json.dumps(entry), headers={"Origin": ORIGIN, "Content-Type": "text/plain"})
    assert accepted.status_code == 204
    assert accepted.headers["access-control-allow-origin"] == ORIGIN and wakes
    assert sources.load_relay_summary(26, tmp_path).valid_votes == 78
    rejected = client.post("/api/israel/relay", content=json.dumps({**entry, "body": CSV.replace("50,28", "-50,128")}), headers={"Origin": ORIGIN})
    assert rejected.status_code == 422 and len(wakes) == 1
    assert len(list(tmp_path.glob("*.json"))) == 1
    assert client.post("/api/israel/relay", content=json.dumps(entry), headers={"Origin": "https://evil.example"}).status_code == 403


def test_private_network_preflight_is_narrowly_scoped():
    app = FastAPI()
    app.include_router(routes_live.router)
    client = TestClient(app, client=("127.0.0.1", 50000))
    headers = {"Origin": ORIGIN, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type", "Access-Control-Request-Private-Network": "true"}
    response = client.options("/api/israel/relay", headers=headers)
    assert response.status_code == 204 and response.headers["access-control-allow-private-network"] == "true"
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert client.options("/api/israel/relay", headers={**headers, "Origin": "https://evil.example"}).status_code == 403
    assert client.options("/api/israel/relay", headers={**headers, "Access-Control-Request-Method": "GET"}).status_code == 403
    assert client.options("/api/israel/relay", headers={**headers, "Access-Control-Request-Headers": "authorization"}).status_code == 403


def test_new_snapshot_wakes_a_sleeping_updater_and_duplicates_are_coalesced(monkeypatch):
    monkeypatch.setattr(updater, "_wake_event", None)
    monkeypatch.setattr(updater, "_last_snapshot", None)
    async def run():
        started, refreshed = asyncio.Event(), asyncio.Event()
        calls = []
        async def refresh(failures):
            calls.append(1)
            (started if len(calls) == 1 else refreshed).set()
            return timedelta(hours=6), 0
        monkeypatch.setattr(updater, "refresh_once", refresh)
        task = asyncio.create_task(updater.run_forever())
        try:
            await asyncio.wait_for(started.wait(), 1)
            assert updater.request_refresh("new-csv")
            assert not updater.request_refresh("new-csv")
            await asyncio.wait_for(refreshed.wait(), 1)
            assert len(calls) == 2
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert updater._wake_event is None
    asyncio.run(run())


def test_capture_arriving_during_a_refresh_is_not_lost(monkeypatch):
    monkeypatch.setattr(updater, "_wake_event", None)
    monkeypatch.setattr(updater, "_last_snapshot", None)
    async def run():
        started, finish_first, refreshed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        calls = []
        async def refresh(failures):
            calls.append(1)
            if len(calls) == 1:
                started.set()
                await finish_first.wait()
            else:
                refreshed.set()
            return timedelta(hours=6), 0
        monkeypatch.setattr(updater, "refresh_once", refresh)
        task = asyncio.create_task(updater.run_forever())
        try:
            await asyncio.wait_for(started.wait(), 1)
            updater.request_refresh("arrived-during-build")
            finish_first.set()
            await asyncio.wait_for(refreshed.wait(), 1)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    asyncio.run(run())


def test_known_browser_export_url_is_learned_without_guessing(monkeypatch, tmp_path):
    monkeypatch.setattr(sources, "CONFIG", tmp_path / "absent.json")
    monkeypatch.delenv("ISRAEL_CEC_EXPORT_URLS", raising=False)
    monkeypatch.setattr(imp, "MANUAL_DIR", tmp_path)
    (tmp_path / "manifest.json").write_text(json.dumps({"files": {"current.csv": {
        "election": 26, "electionVerified": True, "sourceUrl": "https://media26.bechirot.gov.il/files/expc.csv?"}}}))
    assert sources.configured_exports(26) == ["https://media26.bechirot.gov.il/files/expc.csv?"]


def test_new_browser_snapshot_beats_an_older_manual_snapshot_without_source_times(monkeypatch):
    older = sources._summary(imp.read_export_bytes(CSV.encode()), 26,
        {"method": "manual", "manifest": True, "electionVerified": True, "sourceUrl": "https://media26.bechirot.gov.il/files/expc.csv", "retrievedAt": "2026-10-28T01:00:00Z"})
    newer = sources._summary(imp.read_export_bytes(CSV.replace("80,2,78,50,28", "90,2,88,60,28").encode()), 26,
        {"method": "browser_capture", "retrievedAt": "2026-10-28T02:00:00Z"})
    async def absent(*args):
        return None
    monkeypatch.setattr(sources.cec, "fetch_live_national_summary", absent)
    monkeypatch.setattr(sources, "fetch_website_summary", absent)
    monkeypatch.setattr(sources.civic, "fetch_summary", absent)
    monkeypatch.setattr(imp, "load_manual_summary", lambda *args: older)
    monkeypatch.setattr(sources, "load_relay_summary", lambda *args: newer)
    result, _ = asyncio.run(sources.collect(26, ""))
    assert result.valid_votes == 88 and result.source_info["method"] == "browser_capture"


@pytest.mark.parametrize("cached", [True, False])
def test_roster_http_outage_does_not_block_official_csv_results(monkeypatch, tmp_path, cached):
    import requests

    from ingestion import build_israel_election_results as builder
    from ingestion import israel_locality_districts as geo

    summary = sources._summary(imp.read_export_bytes(CSV.encode()), 26, {"method": "manual"})
    async def collect(*args):
        return summary, []
    def unavailable():
        raise requests.HTTPError("503 Service Unavailable")
    monkeypatch.setattr(sources, "collect", collect)
    monkeypatch.setattr(builder.client, "fetch", unavailable)
    monkeypatch.setattr(builder, "STATIC_DATA_DIR", tmp_path)
    monkeypatch.setattr(builder, "CEC_ROSTER_CACHE", tmp_path / "roster.json")
    if cached:
        (tmp_path / "roster.json").write_text(json.dumps({"election": 26, "partyLetters": {"מחל": "Likud", "דרך": "Yashar"}}))
    previous = {"electionDate": "2026-10-27", "electorate": 1000, "parties": [{"name": "Likud", "votes": 50}, {"name": "Yashar", "votes": 28}], "sources": {},
        "districts": [{"id": "ISR-3055", "votesByParty": {"Likud": 50, "Yashar": 28}, "totalVotes": 78, "localitiesReporting": 1}]}
    (tmp_path / "israel_election_results.json").write_text(json.dumps(previous))
    codes = tmp_path / "codes.json"
    codes.write_text(json.dumps({"localities": {"1": {"shapeId": "ISR-3055"}}}))
    monkeypatch.setattr(geo, "CODES_PATH", codes)
    monkeypatch.setattr(geo, "OUT", tmp_path / "names.json")
    monkeypatch.setattr(builder, "photo_for", lambda name: None)
    monkeypatch.setattr(builder, "with_call_characterization", lambda data, previous: data)
    for name in ("israel_regions.geojson", "israel_country.geojson"):
        (tmp_path / name).write_text('{"features": []}')
    result = asyncio.run(builder.build_and_write_all())
    assert result["districts"][0]["votesByParty"] == {"Likud": 50, "Yashar": 28}
    assert result["districts"][0]["localitiesReporting"] == 1
    assert result["turnout"]["eligibleVoters"] == 1000
    assert result["sources"]["wikipedia"] is False
    assert result["parties"]
    if not cached:
        assert [(p["name"], p["votes"]) for p in result["parties"]] == [(p["name"], p["votes"]) for p in previous["parties"]]
        assert result["sources"]["lastGoodNational"] is True


def node(script):
    if not shutil.which("node"):
        pytest.skip("Node is required for browser-JavaScript logic checks")
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True, timeout=20)
    return json.loads(result.stdout)


def test_district_tooltip_uses_reported_party_votes_and_updates_without_navigation():
    path = ROOT / "app/static/js/map_app.js"
    script = r"""
const fs = require('fs'), vm = require('vm');
const source = fs.readFileSync(PATH, 'utf8').replace(/\r\n/g,'\n');
const names = ['israelDistrictByShapeId','israelDistrictStandings','israelDistrictTooltipHtml','israelCoalitionViewOn','israelCoalitionRows','israelCoalitionEntry','israelDisputedNoteHtml','israelDistrictProgressHtml','reportingBarHtml','escapeHtmlAttr','partyColorPhotoHtml'];
const definitions = names.map(name => { const start=source.indexOf('function '+name+'('); return source.slice(start,source.indexOf('\n}\n',start)+3); }).join('\n');
const context = {israelResultsView:'party',NO_RESULT_COLOR:'#999',israelResults:{parties:[{name:'A',leader:'Leader <A>',color:'#00f'},{name:'B',color:'#f00'}],districts:[{id:'test',totalVotes:100,leadingParty:'A',localitiesReporting:2,votesByParty:{D:5,B:30,A:60,C:5}}],districtCoverage:{}}};
vm.createContext(context); vm.runInContext(definitions,context);
const feature={id:'test',properties:{name:'Test district'}};
const first=context.israelDistrictTooltipHtml(feature);
context.israelResults.districts[0]={id:'test',totalVotes:200,leadingParty:'B',localitiesReporting:3,votesByParty:{A:80,B:120}};
const next=context.israelDistrictTooltipHtml(feature);
context.israelResults.districts=[];
const empty=context.israelDistrictTooltipHtml(feature);
console.log(JSON.stringify({first,next,empty}));
""".replace("PATH", json.dumps(str(path)))
    result = node(script)
    assert "60 — 60.0%" in result["first"] and "30 — 30.0%" in result["first"]
    assert "Leader &lt;A>" in result["first"] and "2 reporting municipalities" in result["first"]
    assert "Margin: 30.0 pts" in result["first"] and "+1 more parties" in result["first"]
    assert "120 — 60.0%" in result["next"] and "3 reporting municipalities" in result["next"]
    assert "No local results reported yet" in result["empty"]
    assert "100% reporting" not in result["first"]


@pytest.mark.parametrize("encoding", ["utf-8", "cp1255"])
@pytest.mark.parametrize("links", [
    [],
    ["https://media25.bechirot.gov.il/files/expc.csv"],
    ["https://media25.bechirot.gov.il/files/expc.csv", "https://media26.bechirot.gov.il/files/expc.csv?current=1"],
    ["https://unrelated.example/expc.csv", "https://media26.bechirot.gov.il/files/expc.csv?current=1"],
])
def test_live_bridge_polls_deduplicates_and_waits_for_local_acknowledgement(encoding, links):
    encoded = base64.b64encode(CSV.encode(encoding)).decode()
    script = r"""
const fs=require('fs'),vm=require('vm');
const code=fs.readFileSync(PATH,'utf8'); let gets=0,posts=0; const timers=new Map();let id=0;
const bytes=Buffer.from(BYTES,'base64');
const fetch=async(url,opts)=>{
 if(opts.method==='POST'){posts++;const p=JSON.parse(opts.body);if(!p.body.includes('שם ישוב'))throw Error('bad Hebrew');return{ok:true,status:204};}
 gets++;return{ok:true,status:200,headers:{get:()=>null},arrayBuffer:async()=>bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength)};
};
const window={fetch};const context={window,location:{origin:'https://votes26.bechirot.gov.il',href:'https://votes26.bechirot.gov.il/cityresults?lang=he'},document:{body:{innerText:'Knesset 26'},querySelectorAll:()=>LINKS.map(href=>({href}))},URL,TextDecoder,AbortController,crypto:require('crypto').webcrypto,console:{info(){},warn(){}},setTimeout:(fn,ms)=>{timers.set(++id,{fn,ms});return id;},clearTimeout:(id)=>timers.delete(id)};
vm.createContext(context);vm.runInContext(code,context);
(async()=>{const b=window.ElectionTerminalIsraelLive;await b.ready;await b.pollNow();const accepted=b.lastAcceptedAt;b.stop();await b.pollNow();console.log(JSON.stringify({gets,posts,accepted,exportUrl:b.exportUrl,status:b.status,timers:timers.size}));})().catch(e=>{console.error(e);process.exit(1)});
""".replace("PATH", json.dumps(str(ROOT / "scripts/israel_cec_live_bridge.js"))).replace("BYTES", json.dumps(encoded)).replace("LINKS", json.dumps(links))
    result = node(script)
    assert result["gets"] == 2 and result["posts"] == 1 and result["accepted"]
    assert result["status"] == "stopped" and result["timers"] == 0
    assert result["exportUrl"] == (links[-1] if links and "media26." in links[-1] else "https://media26.bechirot.gov.il/files/expc.csv?")


@pytest.mark.parametrize("mode", ["test_page", "pre_election_file", "forbidden", "invalid_url"])
def test_live_bridge_never_forwards_test_or_blocked_sources(mode):
    script = r"""
const fs=require('fs'),vm=require('vm'); let posts=0,gets=0;
const context={window:{fetch:async(url,opts)=>{if(opts.method==='POST'){posts++;return{ok:true,status:204};} gets++;return{ok:MODE!=='forbidden',status:MODE==='forbidden'?403:200,headers:{get:(key)=>key==='last-modified'?'Wed, 30 Sep 2026 12:00:00 GMT':null}};}},location:{origin:'https://votes26.bechirot.gov.il',href:'https://votes26.bechirot.gov.il/cityresults?lang=he'},document:{body:{innerText:MODE==='test_page'?'סביבת בדיקות':'Knesset 26'},querySelectorAll:()=>[]},URL,TextDecoder,AbortController,crypto:require('crypto').webcrypto,console:{info(){},warn(){}},setTimeout:()=>1,clearTimeout:()=>{}};
if(MODE==='invalid_url')context.window.ElectionTerminalIsraelLiveConfig={exportUrl:'https://media25.bechirot.gov.il/files/expc.csv'};
vm.createContext(context);
(async()=>{let refused=false;try{vm.runInContext(fs.readFileSync(PATH,'utf8'),context);}catch(e){refused=true;}
const bridge=context.window.ElectionTerminalIsraelLive;if(bridge)await bridge.ready;
console.log(JSON.stringify({posts,gets,refused,status:bridge?.status}));})().catch(e=>{console.error(e);process.exit(1)});
""".replace("MODE", json.dumps(mode)).replace("PATH", json.dumps(str(ROOT / "scripts/israel_cec_live_bridge.js")))
    result = node(script)
    assert result["posts"] == 0
    assert result["refused"] if mode in ("test_page", "invalid_url") else result["status"] == "blocked"


def test_district_counted_share_is_an_estimate_from_the_previous_election_baseline():
    from ingestion.build_israel_election_results import add_district_progress

    baseline = {"nationalEligible": 1000, "districts": {"a": {"valid": 500}}}
    results = {"electorate": 1100, "districts": [{"id": "a", "totalVotes": 275}, {"id": "none", "totalVotes": 10}, {"id": "a", "totalVotes": 0}]}
    add_district_progress(results, baseline)
    first, unknown, empty = results["districts"]
    assert first["expectedValidVotes"] == 550 and first["countedShare"] == 0.5 and first["countedShareEstimated"] is True
    assert "countedShare" not in unknown and "countedShare" not in empty
    over = {"electorate": 1000, "districts": [{"id": "a", "totalVotes": 900}]}
    add_district_progress(over, baseline)
    assert over["districts"][0]["countedShare"] <= 0.999


def test_israel_reporting_display_prefers_explicit_feed_progress_and_keeps_fallback():
    script = r"""
const fs=require('fs'),vm=require('vm');
const source=fs.readFileSync(PATH,'utf8').replace(/\r\n/g,'\n');
const definitions=['israelIsDecided','israelNationalShareLeft','israelCountedShare'].map(name=>{
  const start=source.indexOf('function '+name+'(');return source.slice(start,source.indexOf('\n}\n',start)+3);
}).join('\n');
const context={israelResults:{turnout:{validVotes:800,percentReporting:93.16},projection:{remainingEstimate:200}}};
vm.createContext(context);vm.runInContext(definitions,context);
const reported=context.israelCountedShare();
context.israelResults.turnout.percentReporting=null;const fallback=context.israelCountedShare();
context.israelResults.turnout.percentReporting=0;const zero=context.israelCountedShare();
context.israelResults.turnout.percentReporting=100;const liveMax=context.israelCountedShare();
context.israelResults.isFinal=true;context.israelResults.turnout.percentReporting=98.4;const final=context.israelCountedShare();
context.israelResults=null;const empty=context.israelCountedShare();
console.log(JSON.stringify({reported,fallback,zero,liveMax,final,empty}));
""".replace("PATH", json.dumps(str(ROOT / "app/static/js/map_app.js")))
    result = node(script)
    assert result["reported"] == pytest.approx(.9316)
    assert result["fallback"] == .8
    assert result["zero"] == 0 and result["liveMax"] == .999 and result["empty"] is None
    assert result["final"] == 1


def test_projection_and_seat_ranges_run_from_the_feeds_own_percent_reporting_when_it_has_no_ballots_cast():
    from ingestion.build_israel_election_results import with_call_characterization

    def party(name, votes, previous):
        return {"name": name, "votes": votes, "lastElectionSeats": previous}

    results = {"isFinal": False, "electorate": 7000000, "turnout": {"eligibleVoters": 7000000, "votesCast": None, "validVotes": 1000000, "disqualified": None, "percentReporting": 25.0},
               "parties": [party("A", 400000, 30), party("B", 300000, 20), party("C", 200000, 10), party("D", 100000, 5)]}
    import copy

    out = with_call_characterization(copy.deepcopy(results), None)
    assert round(out["projection"]["remainingEstimate"]) == 3000000                 # 1,000,000 counted is 25% of an expected 4,000,000 valid votes
    lists = out["seatProjection"]["lists"]
    assert lists["A"]["previousSeats"] == 30 and lists["A"]["low"] <= lists["A"]["seats"] <= lists["A"]["high"]
    bad = with_call_characterization({**copy.deepcopy(results), "turnout": {**results["turnout"], "percentReporting": 100.0}}, None)
    assert "seatProjection" not in bad                                              # a feed claiming 100% is not treated as a partial count to project from


def test_a_straddling_civicapi_region_is_placed_only_when_the_register_puts_it_wholly_in_one_district():
    from app.services.israel_civicapi import register_district

    codes = {"1": {"subDistrict": 53, "naturalRegion": 513, "shapeId": "ISR-3057"}, "2": {"subDistrict": 53, "naturalRegion": 513, "shapeId": "ISR-3057"},
             "3": {"subDistrict": 62, "naturalRegion": 625, "shapeId": "ISR-3053"}, "4": {"subDistrict": 62, "naturalRegion": 625, "shapeId": "ISR-3055"}}
    assert register_district("holon region", codes) == "ISR-3057"        # every locality of the natural region is in one district
    assert register_district("arava region", codes) is None             # the register splits it: stays held out
    assert register_district("eastern sharon", codes) is None           # no such natural region in the register
    assert register_district("galilee", codes) is None                  # a region that is not on the reviewed list
    assert register_district("holon region", None) is None


def test_coalitions_sum_the_lists_votes_and_shade_districts_by_the_leading_coalition():
    from ingestion.build_israel_election_results import add_coalitions

    results = {"parties": [{"name": "Likud", "votes": 400, "leader": "L"}, {"name": "Shas", "votes": 100, "leader": "S"}, {"name": "Yashar", "votes": 300, "leader": "Y"},
                           {"name": "Joint List", "votes": 150, "leader": "J"}, {"name": "Noam", "votes": 50, "leader": "N"}],
               "districts": [{"id": "d1", "votesByParty": {"Likud": 40, "Yashar": 60, "Noam": 5}, "totalVotes": 105}, {"id": "d2", "votesByParty": {"Likud": 10, "Yashar": 10}, "totalVotes": 20}]}
    add_coalitions(results)
    rows = {r["key"]: r for r in results["coalitions"]["rows"]}
    assert rows["coalition"]["votes"] == 500 and rows["coalition"]["leader"] == "L" and rows["opposition"]["votes"] == 300 and rows["arab"]["votes"] == 150
    assert rows["other"]["votes"] == 50 and "leader" not in rows["other"]                      # a list not clearly on one side stays "other" and has no stand-in leader
    assert round(sum(r["pct"] for r in rows.values())) == 100
    first, second = results["districts"]
    assert first["leadingCoalition"] == "opposition" and first["votesByCoalition"]["other"] == 5
    assert second["leadingCoalition"] is None                                                   # a tie has no leader


def test_coalition_seats_are_totalled_per_simulated_count_and_compared_with_the_last_election():
    from ingestion.build_israel_election_results import add_coalition_seats, add_coalitions

    results = {"parties": [{"name": "Likud", "votes": 600, "leader": "L", "lastElectionSeats": 30}, {"name": "Yashar", "votes": 400, "leader": "Y", "lastElectionSeats": 0}]}
    add_coalitions(results)
    draws = [{"Likud": 600, "Yashar": 400}, {"Likud": 500, "Yashar": 500}, {"Likud": 700, "Yashar": 300}]
    split = lambda votes: {name: round(120 * v / sum(votes.values())) for name, v in votes.items()}          # a stand-in allocator: proportional
    add_coalition_seats(results, draws, split)
    rows = {r["key"]: r for r in results["coalitions"]["rows"]}
    assert rows["coalition"]["seats"]["seats"] == 72 and rows["coalition"]["seats"]["low"] == 60 and rows["coalition"]["seats"]["high"] == 84     # the coalition's own total across the draws
    assert rows["coalition"]["seats"]["previousSeats"] == 30 and rows["opposition"]["seats"]["previousSeats"] == 0
    assert rows["coalition"]["seats"]["chanceMajority"] == round(2 / 3, 3)                                                                     # 72 and 84 reach 61; 60 does not
    official = {"parties": [{"name": "Likud", "votes": 600, "seats": 70, "lastElectionSeats": 30}, {"name": "Yashar", "votes": 400, "seats": 50, "lastElectionSeats": 0}]}
    add_coalitions(official)
    add_coalition_seats(official)
    assert {r["key"]: r["seats"]["seats"] for r in official["coalitions"]["rows"]} == {"coalition": 70, "opposition": 50} and not official["coalitions"]["rows"][0]["seats"]["projected"]


def test_the_bloc_projection_is_called_at_99_5_percent_and_held_until_it_falls_below_95():
    from ingestion.build_israel_election_results import add_coalition_seats, add_coalitions

    def run(win_share, previous=None):
        results = {"parties": [{"name": "Likud", "votes": 60, "leader": "L", "lastElectionSeats": 0}, {"name": "Yashar", "votes": 40, "leader": "Y", "lastElectionSeats": 0}]}
        add_coalitions(results)
        total = 1000
        wins = round(win_share * total)
        draws = [{"Likud": 60, "Yashar": 40}] * wins + [{"Likud": 40, "Yashar": 60}] * (total - wins)
        add_coalition_seats(results, draws, lambda v: {n: round(120 * x / sum(v.values())) for n, x in v.items()}, previous)
        return results

    called = run(0.996)
    assert called["coalitions"]["projection"]["state"] == "PROJECTED" and called["coalitions"]["projection"]["leader"] == "coalition"
    assert run(0.99)["coalitions"]["projection"]["state"] == "UNCALLED"                                        # 99% is not enough to make a call
    assert run(0.97, previous=called)["coalitions"]["projection"]["state"] == "PROJECTED"                       # an existing call holds above 95%
    assert run(0.94, previous=called)["coalitions"]["projection"]["state"] == "UNCALLED"
