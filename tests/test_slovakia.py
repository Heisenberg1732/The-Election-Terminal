"""Slovakia's next parliamentary election: poll parsing (the multi-row header), party metadata, the 8 regions, and the app wiring."""
import json
from pathlib import Path

from shapely.geometry import shape

from app.services import slovakia_polling_client as client

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
REGIONS = json.loads((DATA / "slovakia_regions.geojson").read_text(encoding="utf-8"))
PARTIES = json.loads((DATA / "slovakia_parties.json").read_text(encoding="utf-8"))
POLLS = json.loads((DATA / "slovakia_polls.json").read_text(encoding="utf-8"))

SAMPLE = """=== Voting intention estimates ===
{|class="wikitable"
|-
!rowspan="3"|Polling firm
!rowspan="3"|Date
!rowspan="3"|Sample<br/>size
!rowspan="2"|[[Direction – Social Democracy|Smer]]
!rowspan="2"|[[Progressive Slovakia|PS]]
!colspan="2"|[[OĽaNO and Friends]]
!rowspan="2"|[[Slovak National Party|SNS]]
!rowspan="3"|Others
!rowspan="3"|Lead
|-
!|[[Slovakia (political party)|Slovakia]]
!|[[For the People (Slovakia)|ZĽ]]
|-
!style="background:{{party color|Direction – Social Democracy}};"|
!style="background:{{party color|Progressive Slovakia (2021)}};"|
!style="background:{{party color|Slovakia (political movement)}};"|
!style="background:{{party color|For the People (Slovakia)}};"|
!style="background:{{party color|Slovak National Party}};"|
|-
|[https://example.org/nms NMS]
|1–5 Oct 2026
|1,005
|17.8
|'''19.5'''
|9.0
|1.9
|
|2.8
|1.7
|-
|2023 election
|30 Sep 2023
|2,967,896
|22.95
|17.96
|8.9
|8.9
|5.63
|3.0
|5.0
|}
==== Scenario Polls ====
"""


def test_header_sub_columns_and_poll_rows():
    assert client.party_targets(SAMPLE) == {
        "Smer": "Direction – Social Democracy", "PS": "Progressive Slovakia", "Slovakia": "Slovakia (political party)",
        "ZĽ": "For the People (Slovakia)", "SNS": "Slovak National Party"}
    polls = client.parse_polls(SAMPLE)
    assert len(polls) == 1                                               # the quoted 2023 election row has no poll link: skipped
    p = polls[0]
    assert p.pollster == "NMS" and p.field_date.isoformat() == "2026-10-05" and p.sample_size == 1005
    assert p.party_pct == {"Smer": 17.8, "PS": 19.5, "Slovakia": 9.0, "ZĽ": 1.9}   # blank SNS cell = not polled


def test_regions():
    feats = REGIONS["features"]
    assert len(feats) == 8 and {f["id"] for f in feats} >= {"SK-BL", "SK-KI"}
    for f in feats:
        geom = shape(f["geometry"])
        assert geom.is_valid and all(p.exterior.is_ccw is False for p in geom.geoms), f["id"]
    assert 5.5 < sum(shape(f["geometry"]).area for f in feats) < 6.5       # ~49,000 km2 = ~6.0 sq. degrees at 48.7N


def test_parties_and_polling():
    by_abbr = {p["abbr"]: p for p in PARTIES["parties"]}
    assert by_abbr["Smer"]["leader"] == "Robert Fico" and by_abbr["PS"]["leader"] == "Michal Šimečka"
    assert all(p["leader"] for p in PARTIES["parties"])
    assert POLLS["polls"] and POLLS["averaged"][0]["party"] in by_abbr


def test_slovakia_is_wired_into_the_app():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert 'registerWorldYearCountry(2027, "SVK"' in js and "SVK: enterSlovakiaFromWorld" in js
    for f in ("slovakia_regions.geojson", "slovakia_parties.json", "slovakia_polls.json"):
        assert f'"{f}": "{{{{ static_version(\'data/{f}\') }}}}"' in html, f
        assert f in js or f.startswith("slovakia_parties") or f.startswith("slovakia_polls")
    assert (ROOT / "app" / "static" / "images" / "flags" / "slovakia.svg").exists()
