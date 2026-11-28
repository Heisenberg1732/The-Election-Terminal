"""Italy's next general election: poll parsing, party metadata, regions, cities, APIs and 2027-only wiring."""
import json
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services import italy_polling_client as ip
from ingestion import build_italy_parties as parties
from ingestion import build_italy_polls as bp

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
client = TestClient(app)

PAGE = """
== Party vote ==
=== 2026 ===
{| class="wikitable"
! colspan="3" |Polling
! colspan="3" |Parties
|- style="height:30px"
! rowspan="2" |Fieldwork date
! rowspan="2" |Polling firm
! rowspan="2" |Sample size
! style="width:35px;" |[[Brothers of Italy|FdI]]
! style="width:35px;" |[[Democratic Party (Italy)|PD]]
! style="width:35px;" |[[Italia Viva|IV]]{{efn|Some polls say Reformist House.}}
! rowspan="2" |Others
! rowspan="2" |Lead
! {{Tooltip|CSX|PD, IV}}
|-
! style="background:{{party color|Brothers of Italy}};" |
! style="background:{{party color|Democratic Party (Italy)}};" |
! style="background:{{party color|Italia Viva}};" |
|-
|{{Opdrts|14|15|October|2026}}
|Only Numbers
|800
| {{Party shading/Brothers of Italy}} | '''27.8'''
|20.0
|2.3
|{{Hidden|5.4|x}}
|style="background:red;" | 7.8
|43.4
|-
|{{Opdrts|13|15|October|2026}}
|[https://example.org/tp Termometro Politico]
|2,400
| {{Party shading/Brothers of Italy}} | '''27.5'''
|21.1
|
|4.2
|6.4
|44.1
|-
|{{Opdrts||10|October|2026}}
| colspan="9" | [[South calls North]] joins the centre-right coalition
|-
|}

{| class="wikitable"
! colspan="3" |Polling
! colspan="2" |Parties
|-
! rowspan="2" |Fieldwork date
! rowspan="2" |Polling firm
! rowspan="2" |Sample size
! style="width:35px;" |[[Brothers of Italy|FdI]]
! style="width:35px;" |[[Five Star Movement|M5S]]
! rowspan="2" |Lead
|-
! style="background:red;" |
! style="background:blue;" |
|-
|{{Opdrts|2|4|September|2026}}
|SWG
|1,200
|28.0
|12.0
|16.0
|}
=== 2025 ===
{| class="wikitable"
! rowspan="2" |Fieldwork date
! rowspan="2" |Polling firm
! rowspan="2" |Sample size
! [[Brothers of Italy|FdI]]
|-
|{{Opdrts|1|2|March|2025}}
|Old Poll
|900
|30.0
|}
"""


def test_each_table_reads_its_own_party_columns_and_untested_is_absent():
    polls = ip.parse_polls(PAGE)
    assert sorted(p.pollster for p in polls) == ["Only Numbers", "SWG", "Termometro Politico"]
    on = next(p for p in polls if p.pollster == "Only Numbers")
    assert on.party_pct == {"FdI": 27.8, "PD": 20.0, "IV": 2.3} and on.field_date == date(2026, 10, 15)
    assert on.sample_size == 800
    tp = next(p for p in polls if p.pollster == "Termometro Politico")
    assert tp.party_pct == {"FdI": 27.5, "PD": 21.1} and tp.sample_size == 2400   # blank IV cell: not polled, never 0
    assert tp.source_url == "https://example.org/tp"
    swg = next(p for p in polls if p.pollster == "SWG")
    assert swg.party_pct == {"FdI": 28.0, "M5S": 12.0}                                # a different table, different columns


def test_note_rows_and_other_years_are_skipped():
    polls = ip.parse_polls(PAGE)
    assert not any("South calls North" in p.pollster for p in polls)
    assert "Old Poll" not in {p.pollster for p in polls}                              # only the 2026 section
    assert ip.party_targets(PAGE) == {"FdI": "Brothers of Italy", "PD": "Democratic Party (Italy)",
                                      "IV": "Italia Viva", "M5S": "Five Star Movement"}


def test_averages_use_a_30_day_window_and_party_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(bp, "STATIC_DATA_DIR", tmp_path)
    (tmp_path / "italy_parties.json").write_text(json.dumps({"parties": [
        {"abbr": "FdI", "name": "Brothers of Italy", "color": "#03386A", "leader": "Giorgia Meloni", "photo": "/p.jpg"}]}))
    out = bp.build(ip.parse_polls(PAGE))
    # newest poll 2026-10-15: the 4 September poll is outside the 30-day window
    assert out["averageWindow"] == {"days": 30, "nPolls": 2}
    fdi = next(a for a in out["averaged"] if a["party"] == "FdI")
    assert fdi["avgPct"] == 27.65 and fdi["pollCount"] == 2 and fdi["leader"] == "Giorgia Meloni" and fdi["color"] == "#03386A"
    pd = next(a for a in out["averaged"] if a["party"] == "PD")
    assert pd["color"] == "#8a8f98"                                                    # no metadata: neutral grey
    assert "M5S" not in {a["party"] for a in out["averaged"]}
    assert len(out["polls"]) == 3


def test_empty_parse_never_overwrites_the_last_good_polls(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setattr(bp, "STATIC_DATA_DIR", tmp_path)
    (tmp_path / "italy_polls.json").write_text('{"polls": [1]}', encoding="utf-8")
    monkeypatch.setattr(bp.client, "fetch_and_parse", lambda: [])
    with pytest.raises(RuntimeError):
        bp.main()
    assert (tmp_path / "italy_polls.json").read_text(encoding="utf-8") == '{"polls": [1]}'


def test_infobox_leader_formats():
    assert parties.infobox_leaders("| leader           = \n| leader1_name     = [[Elly Schlein]]\n") == [("Elly Schlein", "Elly Schlein")]
    got = parties.infobox_leaders("| leader1_name = [[Angelo Bonelli]]<br />[[Nicola Fratoianni]]")
    assert [n for _t, n in got] == ["Angelo Bonelli", "Nicola Fratoianni"]
    assert parties.infobox_leaders("| secretary        = [[Antonio Tajani]]") == [("Antonio Tajani", "Antonio Tajani")]
    assert parties.infobox_leaders("| leader1_name     = Francesco Toscano") == [(None, "Francesco Toscano")]   # bare name: no photo page
    assert parties.infobox_leaders("| name = X") == []


def test_italy_constituencies_cities_and_data_files():
    fc = json.loads((DATA / "italy_constituencies.geojson").read_text(encoding="utf-8"))
    feats = fc["features"]
    assert len(feats) == 147 and len({f["id"] for f in feats}) == 147                       # Chamber single-member seats
    assert {"Lombardy", "Sicily", "Sardinia", "Aosta Valley"} <= {f["properties"]["region"] for f in feats}
    assert all(f["geometry"]["type"] == "MultiPolygon" for f in feats)
    from ingestion.build_italy_constituencies import display
    assert display("Piemonte 1 - U01") == ("Piedmont 1 — District 1", "Piedmont")
    assert display("Valle d'Aosta/Vallée d'Aoste - U01")[0] == "Aosta Valley — District 1"


def test_polling_api_pages_and_listing():
    r = client.get("/api/italy/polling").json()
    assert r["available"] and r["is_blanket_primary"] is True and r["election_date"] is None
    top = r["candidates"][0]
    assert 0 < top["avg_pct"] < 1 and {"name", "photo_url", "color"} <= set(top)
    assert client.get("/polls/italy").status_code == 200
    assert "General Election" in client.get("/polls?country=ITA").text


def test_italy_belongs_to_2027_only():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert 'registerWorldYearCountry(2027, "ITA"' in js and "worldCountryEntryAllowed(\"ITA\")" in js
    ids = {f.get("id") for f in json.loads((DATA / "world_countries.geojson").read_text(encoding="utf-8"))["features"]}
    assert "ITA" in ids   # the world geometry's own id for Italy: no featureIds override needed
    assert "enterItalyConstituencyDetail" in js and "backToItalyTopMap" in js   # click-into-constituency, like Japan
    assert "label: p.leader ? `${p.leader} (${p.abbr})`" in js   # parliamentary parties: leader (abbreviation), as in the UK
