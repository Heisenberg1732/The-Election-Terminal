"""Estonia's next parliamentary election: poll parsing, party metadata, the 12 electoral districts, and the app wiring."""
import json
from pathlib import Path

from app.services import estonia_polling_client as client
from ingestion.build_estonia_constituencies import parse_districts

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
DISTRICTS = json.loads((DATA / "estonia_constituencies.geojson").read_text(encoding="utf-8"))
PARTIES = json.loads((DATA / "estonia_parties.json").read_text(encoding="utf-8"))
POLLS = json.loads((DATA / "estonia_polls.json").read_text(encoding="utf-8"))

SAMPLE = """===2026{{row hover highlight}}===
{| class="wikitable"
! rowspan="2" |Fieldwork date
! rowspan="2" |Polling firm
! rowspan="2" |Sample<br />size
! class="unsortable" |[[Estonian Reform Party|Ref]]
! class="unsortable" |[[Isamaa]]
! rowspan="2" class="unsortable" | Others
! rowspan="2" | Lead
|-
! data-sort-type="number" style="background:{{party color|Estonian Reform Party}};"|
! data-sort-type="number" style="background:{{party color|Pro Patria}};"|
|-
|{{opdrts|22|27|September|2026}}
|[https://example.org/poll Norstat]
|1,000
|12.4
| {{Party shading/Isamaa}} |'''27.6'''
|1.4
|'''15.2'''
|-
|{{opdrts|29|August|2|September|2026}}
|Emor
|1,200
|14.0
|24.0
|2.0
|'''10.0'''
|}
===2025===
"""

DISTRICT_SAMPLE = """{| class="wikitable"
|-
! scope=row | [[Riigikogu electoral district no. 4|4]]
| [[Harju County|Harju]]- (excl. Tallinn) and [[Rapla County|Raplamaa]] || 16
|-class="sortbottom"
! scope=row colspan="2" | Total
| '''101'''
|}"""


def test_poll_rows_dates_and_unlabelled_header():
    polls = client.parse_polls(SAMPLE)
    assert len(polls) == 2
    assert polls[0].pollster == "Norstat" and polls[0].field_date.isoformat() == "2026-09-27" and polls[0].sample_size == 1000
    assert polls[0].party_pct == {"Ref": 12.4, "Isamaa": 27.6}                          # "[[Isamaa]]" header has no label: the title is the abbreviation
    assert polls[1].field_date.isoformat() == "2026-09-02"                              # "29 August – 2 September": the last day
    assert client.party_targets(SAMPLE) == {"Ref": "Estonian Reform Party", "Isamaa": "Isamaa"}


def test_district_row_parsing():
    rows = parse_districts(DISTRICT_SAMPLE)
    assert rows == [{"number": 4, "area": "Harju- (excl. Tallinn) and Raplamaa", "links": ["Harju County", "Rapla County"], "excl": ["Tallinn"], "seats": 16}]


def test_twelve_districts_with_101_seats_and_a_tallinn_inset():
    feats = DISTRICTS["features"]
    assert [f["properties"]["number"] for f in feats] == list(range(1, 13))
    assert sum(f["properties"]["seats"] for f in feats) == 101
    assert sorted(f["properties"]["number"] for f in feats if f["properties"]["tallinn"]) == [1, 2, 3]


def test_parties_and_polls_files_agree():
    abbrs = {p["abbr"] for p in PARTIES["parties"]}
    assert {"Ref", "EKRE", "Kesk", "SDE", "Isamaa"} <= abbrs
    assert all(p["color"] and p["name"] for p in PARTIES["parties"])
    assert POLLS["polls"] and {a["party"] for a in POLLS["averaged"]} <= abbrs


def test_estonia_is_wired_into_the_app():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "EST: enterEstoniaFromWorld" in js and 'registerWorldYearCountry(2027, "EST"' in js
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    for f in ("estonia_constituencies.geojson", "estonia_parties.json", "estonia_polls.json"):
        assert f in html
    assert (ROOT / "app" / "static" / "images" / "flags" / "estonia.svg").exists()
