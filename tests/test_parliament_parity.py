"""International legislative parity audit (improvements.txt): the shared parliamentary summary helpers, their data flags and lifecycle headings."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
DATA = ROOT / "app" / "static" / "data"


def helper_block() -> str:
    a = JS.index("function parliamentLargestParty(")
    status_start = JS.index("function parliamentStatusLineHtml(", a)
    b = JS.index("\n}\n", status_start) + 3
    return JS[a:b]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_helper_rules_run_in_node():
    script = (
        "const reportingBarHtml = (f) => `<bar ${f}>`; const contrastTextColor = () => '#fff';\n" + helper_block() + """
const out = {
  largest: (parliamentLargestParty([{seats: 5}, {seats: 9}, {seats: 2}]) || {}).seats,
  tie: parliamentLargestParty([{seats: 9}, {seats: 9}]),
  zero: parliamentLargestParty([{seats: 0}]),
  nullSeats: parliamentLargestParty([{seats: null}, {seats: 3}]).seats,
  unknown: parliamentSeatChangeHtml({seatChange: null}, 'line'),
  newParty: parliamentSeatChangeHtml({seatChange: null, newParty: true}, 'line'),
  zeroChange: parliamentSeatChangeHtml({seatChange: 0}, 'inline'),
  up: parliamentSeatChangeHtml({seatChange: 3}, 'line'),
  bare: parliamentSeatChangeHtml({seatChange: -2}, 'bare'),
  sourcedNew: parliamentSeatChangeHtml({seatChange: 'new'}, 'bare'),
  noMeta: parliamentStatusLineHtml({}),
  final: parliamentStatusLineHtml({status: 'FINAL'}),
  partial: parliamentStatusLineHtml({pctReporting: 62.5}),
};
console.log(JSON.stringify(out));
""")
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    out = json.loads(result.stdout)
    assert out["largest"] == 9 and out["tie"] is None and out["zero"] is None and out["nullSeats"] == 3
    assert out["unknown"] == "" and "New party" in out["newParty"]           # unknown is not "new"; only the explicit flag says so
    assert "&#177;0" in out["zeroChange"] and "+3 seats" in out["up"]       # a real zero is shown
    assert "2 seats" in out["bare"] and "+" not in out["bare"] and "New to parliament" in out["sourcedNew"]
    assert out["noMeta"] == "" and "FINAL" in out["final"] and "62.5% reporting" in out["partial"] and "FINAL" not in out["partial"]


def test_reference_summaries_no_longer_assume_winner_or_final():
    assert "New party in 2026" not in JS
    for fn in ("renderJapanNationalSummary", "renderDenmarkNationalSummary", "renderFaroeNationalSummary", "renderThailandNationalSummary",
               "renderNepalNationalSummary", "renderMaltaNationalSummary"):
        seg = JS[JS.index(f"function {fn}()"): JS.index("\nfunction ", JS.index(f"function {fn}()") + 10)]
        assert "parliamentStatusLineHtml(" in seg and "100% reporting" not in seg, fn
    assert "i === 0" not in JS[JS.index("function renderDenmarkNationalSummary()"): JS.index("function renderDenmarkSilhouette()")]


@pytest.mark.parametrize("name", ["japan", "denmark", "faroe", "thailand", "nepal", "malta"])
def test_final_status_lives_in_the_data(name):
    d = json.loads((DATA / f"{name}_national_results.json").read_text(encoding="utf-8"))
    assert d["status"] == "FINAL" and d["pctReporting"] == 100


def test_denmark_new_party_is_an_explicit_flag():
    d = json.loads((DATA / "denmark_national_results.json").read_text(encoding="utf-8"))
    nulls = [p for p in d["parties"] if p["seatChange"] is None]
    assert nulls and all(p.get("newParty") is True and p["lastElectionSeats"] is None for p in nulls)


def test_metadata_only_lists_are_not_called_national_results():
    for country in ("Poland", "Slovakia", "Andorra", "Estonia", "Switzerland"):
        seg = JS[JS.index(f"function render{country}CandidateList()"): JS.index("\nfunction ", JS.index(f"function render{country}CandidateList()") + 10)]
        assert "<h3>Party Leaders</h3>" in seg and "National Results" not in seg, country
    seg = JS[JS.index("function renderSpainNationalSummary()"): JS.index("\nfunction ", JS.index("function renderSpainNationalSummary()") + 10)]
    assert "<h3>Party Leaders</h3>" in seg and "Outgoing Parliament" not in seg           # a pre-election list names who is on the ballot, not the outgoing parliament (see stripOutgoingContextFromLists)


def test_israel_turnout_is_labelled_as_turnout():
    assert "Turnout so far:" in JS and "votes cast so far (" not in JS


def test_scotland_senedd_and_japan_use_the_shared_rules():
    for fn in ("scotlandPartyRowHtml(party, isWinner)", "seneddPartyRowHtmlNational(party, isWinner)", "hungaryPartyRowHtml(key)"):
        seg = JS[JS.index(f"function {fn}"): JS.index("\nfunction ", JS.index(f"function {fn}") + 10)]
        assert "parliamentSeatChangeHtml(" in seg and 'seatChange === "new"' not in seg, fn
    assert "parliamentLargestParty(totals.parties" in JS
    seg = JS[JS.index("function japanPartyRowHtml(party)"): JS.index("function renderJapanNationalSummary()")]
    assert "partyLeaderPhotosHtml(party" in seg
