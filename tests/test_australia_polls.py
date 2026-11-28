"""Victorian state election polling: parser (wikitext layout) and API shape."""
import json
from pathlib import Path

from app.services import australia_polling_client as c
from ingestion import build_australia_polls as build

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data" / "australia_polls.json"

WIKI = """==Voting intention==
===Legislative Assembly===
====2026====
{| class="wikitable"
! Date
|-
| style="text-align: centre;" |6-10 Oct
| style="text-align: left;" |[[Resolve (poll)|Resolve]]<ref name="r1">{{Cite web |date=12 October 2026 |url=https://example.org/resolve |title=T}}</ref>
| [https://example.org/resolve ''The Age'']
|1,000
|25%
|style="background:#B6CDFB;"|'''28%'''
|15%
|23%
|4%
|5%| 5%
| {{n/a}}
|-
| rowspan="2" |2–8 Oct
| rowspan="2" align="left" |RedBridge/Accent
| rowspan="2" |''[https://example.org/afr AFR]''
| rowspan="2" |1,008
| rowspan="2" |24%
| rowspan="2" |30%
| rowspan="2" |16%
| rowspan="2" |24%
| colspan="2" rowspan="2" |6%
|44%
|-
! style="background:#FFB6B6" |55%
|{{n/a}}
|-
| {{nowrap|1–14 Sep}}
| Freshwater
| x
| 900
| 24%
| 29%
| 14%
| –
| 5%
| 5%
|}
====2025====
"""


def test_cells_keep_pipes_inside_links_and_templates():
    cells = c.split_cells("|[[Resolve (poll)|Resolve]]<ref>{{Cite web |date=1 |url=u}}</ref>\n|1,000")
    assert cells[0].startswith("[[Resolve (poll)|Resolve]]") and cells[1] == "1,000"


def test_two_cell_line_without_attributes():
    assert c.split_cells("|4%\n|5%| 5%") == ["4%", "5%", "5%"]


def test_parse_2026_rows():
    polls = c.parse_year_table(WIKI, 2026)
    assert [p.pollster for p in polls] == ["Resolve", "RedBridge/Accent", "Freshwater"]
    assert polls[0].party_pct == {"ALP": 25.0, "COAL": 28.0, "GRN": 15.0, "ONP": 23.0}
    assert polls[0].sample_size == 1000 and polls[0].field_date.isoformat() == "2026-10-10"
    assert polls[0].source_url == "https://example.org/resolve"
    # the second row of a split poll is not a poll; a "-" cell is skipped, never filled in
    assert polls[2].party_pct == {"ALP": 24.0, "COAL": 29.0, "GRN": 14.0}
    assert polls[2].field_date_raw == "1–14 Sep"


def test_average_is_over_the_last_60_days_of_the_newest_poll():
    polls = c.parse_year_table(WIKI, 2026)
    out = build.build_from_polls(polls)
    assert out["averageWindow"]["nPolls"] == 3
    labour = next(a for a in out["averaged"] if a["party"] == "Labor")
    assert labour["avgPct"] == round((25 + 24 + 24) / 3, 2)
    assert out["averaged"][0]["party"] == "Coalition"


def test_committed_poll_data_and_endpoint_shape():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    assert data["electionDate"] == "2026-11-28" and data["polls"]
    assert {a["party"] for a in data["averaged"]} <= {"Labor", "Coalition", "Greens", "One Nation"}
    for p in data["polls"]:
        assert 0 < sum(p["partyPct"].values()) <= 100
