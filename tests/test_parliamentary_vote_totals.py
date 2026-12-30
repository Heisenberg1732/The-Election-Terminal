"""Parliamentary shares use all valid ballots and preserve missing data."""
from io import BytesIO
from pathlib import Path
import json
import subprocess

from openpyxl import Workbook
import pytest

from ingestion.enrich_parliamentary_vote_totals import scotland_valid_votes, wales_valid_votes

ROOT = Path(__file__).resolve().parents[1]


def test_vote_aggregation_includes_nonwinning_votes_and_preserves_unknown_counts():
    js = (ROOT / "app/static/js/map_app.js").read_text(encoding="utf-8")
    start = js.index("function parliamentaryVoteTotals(")
    end = js.index("\n}\n", start) + 3
    shares = js.index("function voteShares(")
    script = js[shares:js.index("\n}\n", shares) + 3] + js[start:end] + '''
    const units=[{totalValidVotes:100,parties:[{code:'A',votes:40},{code:'B',votes:50},{code:'C',votes:0}]},
                 {totalValidVotes:200,parties:[{code:'A',votes:50},{code:'B',votes:100},{code:'C',votes:0}]}];
    const known=Object.fromEntries(parliamentaryVoteTotals(units));
    units[1].totalValidVotes=null;
    const missingTotal=Object.fromEntries(parliamentaryVoteTotals(units));
    units[1].parties[0].votes=null;
    const missingVotes=Object.fromEntries(parliamentaryVoteTotals(units));
    console.log(JSON.stringify({known,missingTotal,missingVotes}));
    '''
    result = json.loads(subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True).stdout)
    assert result["known"]["A"] == {"votes": 90, "votePct": 30}
    assert result["known"]["C"] == {"votes": 0, "votePct": 0}
    assert result["missingTotal"]["A"] == {"votes": 90, "votePct": None}
    assert result["missingVotes"]["A"] == {"votes": None, "votePct": None}


def test_scottish_denominators_count_each_constituency_once():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Tool 4 Regional data"
    sheet.append(["Election", "Constituency", "Region", "Party", "Votes", "Valid votes", "Share of vote"])
    for index in range(73):
        for party in ["A", "B"]:
            sheet.append([2026, f"Seat {index}", f"Region {index % 8}", party, 40, 100, .4])
    content = BytesIO()
    workbook.save(content)
    totals = scotland_valid_votes(content.getvalue())
    assert sum(totals.values()) == 7300
    sheet.append([2026, "Seat 0", "Region 0", "C", 40, 200, .2])
    content = BytesIO()
    workbook.save(content)
    with pytest.raises(ValueError, match="Conflicting"):
        scotland_valid_votes(content.getvalue())


def test_welsh_denominator_requires_an_exact_count():
    assert wales_valid_votes('<div><h2>Total valid votes cast</h2><p class="results__meta-content">66,449</p></div>') == 66449
    with pytest.raises(ValueError, match="Exact"):
        wales_valid_votes('<div><h2>Total valid votes cast</h2><p class="results__meta-content">1.26 million</p></div>')
