"""Poland's next parliamentary election: poll parsing, party metadata, the 41 Sejm constituencies, and the app wiring."""
import json
from pathlib import Path

from shapely.geometry import shape

from app.services import poland_polling_client as client

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
CONSTITUENCIES = json.loads((DATA / "poland_constituencies.geojson").read_text(encoding="utf-8"))
PARTIES = json.loads((DATA / "poland_parties.json").read_text(encoding="utf-8"))
POLLS = json.loads((DATA / "poland_polls.json").read_text(encoding="utf-8"))

SAMPLE = """=== 2026 ===
{| class="wikitable"
|- background-color:#E9E9E9"
! rowspan="2" | Polling firm/Link
! rowspan="2" | Fieldwork<br />date
! rowspan="2" | Sample<br />size
! class="unsortable" | [[Law and Justice|PiS]]
! class="unsortable" | [[Civic Coalition (Poland)|KO]]
! rowspan="2" | Others
! rowspan="2" | Lead
|-
! data-sort-type="number" style="background:{{party color|Law and Justice}};" |
! data-sort-type="number" style="background:{{party color|Civic Coalition (party)}};" |
|-
| [https://example.org/poll OGB]
| data-sort-value="2026-10-13" | 1–13 Oct
| 2,000
| 25.03
| style="background:#FDDCB8;" | '''35.91'''
|
| '''10.88'''
|-
| [https://example.org/other CBOS]
| data-sort-value="2026-09-08" | 30 Aug – 8 Sep
| 1,000
| 18.2
| '''28.6'''
| 4.0
| '''10.4'''
|}
=== 2025 ===
"""


def test_poll_rows_and_dates():
    polls = client.parse_polls(SAMPLE)
    assert len(polls) == 2
    assert polls[0].pollster == "OGB" and polls[0].field_date.isoformat() == "2026-10-13" and polls[0].sample_size == 2000
    assert polls[0].party_pct == {"PiS": 25.03, "KO": 35.91} and polls[0].source_url == "https://example.org/poll"
    assert polls[1].field_date.isoformat() == "2026-09-08"                           # "30 Aug – 8 Sep": the last day
    assert client.party_targets(SAMPLE) == {"PiS": "Law and Justice", "KO": "Civic Coalition (Poland)"}


def test_constituencies_cover_poland():
    feats = CONSTITUENCIES["features"]
    assert len(feats) == 41 and sum(f["properties"]["seats"] for f in feats) == 460
    assert {f["properties"]["number"] for f in feats} == set(range(1, 42))
    assert next(f for f in feats if f["id"] == "19")["properties"]["seat"] == "Warszawa"
    for f in feats:
        geom = shape(f["geometry"])
        assert geom.is_valid and not geom.is_empty
        assert all(p.exterior.is_ccw is False for p in geom.geoms), f["id"]          # clockwise for d3
    assert 30 < sum(shape(f["geometry"]).area for f in feats) < 42                    # ~313,000 km2 = ~35 sq. degrees at 52N


def test_parties_have_leaders_and_polling_uses_them():
    by_abbr = {p["abbr"]: p for p in PARTIES["parties"]}
    assert by_abbr["KO"]["leader"] == "Donald Tusk" and by_abbr["PiS"]["leader"] == "Jarosław Kaczyński"
    assert all(p["leader"] for p in PARTIES["parties"])
    assert POLLS["polls"] and POLLS["averaged"][0]["party"] in by_abbr


def test_poland_is_wired_into_the_app():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert 'registerWorldYearCountry(2027, "POL"' in js and "POL: enterPolandFromWorld" in js
    for f in ("poland_constituencies.geojson", "poland_parties.json", "poland_polls.json"):
        assert f'"{f}": "{{{{ static_version(\'data/{f}\') }}}}"' in html, f
    assert (ROOT / "app" / "static" / "images" / "flags" / "poland.svg").exists()
