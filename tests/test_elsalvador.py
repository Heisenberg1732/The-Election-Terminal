"""El Salvador's 28 February 2027 elections: poll parsing, builders, data files, APIs and 2027-only wiring."""
import json
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services import elsalvador_polling_client as sp
from ingestion import build_elsalvador_candidates as cands
from ingestion import build_elsalvador_departments as depts
from ingestion import build_elsalvador_polls as bp

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
client = TestClient(app)

PAGE = """
== Presidential election ==
=== Candidate preference ===
{| class="wikitable"
! rowspan="3" | Polling firm
|-
| [[2027 Salvadoran presidential election|2027 election]]
| 28 Feb 2027
| N/A
| colspan="5" | To be determined
|}

=== Pre-primary political party preference ===
{| class="wikitable"
! colspan="17" | Presidential election polls
|-
! rowspan="2" | Polling firm
! rowspan="2" | Fieldwork date
! rowspan="2" | Sample<br />size
! style="width:43px;" | [[Nuevas Ideas|NI]]
! style="width:43px;" | [[Nationalist Republican Alliance|ARENA]]
! style="width:43px;" | [[Vamos (El Salvador)|V]]
! rowspan="2" | Other
! rowspan="2" | Unsure
! rowspan="2" | Lead
|-
! style="background:blue;" |
! style="background:red;" |
! style="background:green;" |
|-
| colspan="9" | 29 July 2026: Primary election deadline
|-
| Data Poll
| 8–12 Jul 2026
| 1,780
| style="background:#CCF1FF;" | '''88.0'''
| 3.0
| –
| –
| –
| {{font|color=white|85.0}}
|-
| [[Central American University, San Salvador|IUDOP]]
| Jun 2026
| –
| '''63.3'''
| 1.4
| 1.2
| –
| 9.3{{efn-lg|An additional 6.9% said their vote is secret.<ref name="x">{{cite web|url=https://e.org|title=t}}</ref>}}
| 61.9
|-
| [[2024 Salvadoran presidential election|2024 election]]
| 4 Feb 2024
| N/A
| '''84.65'''
| 5.57
| –
| –
| –
| 78.25
|}

== Legislative election ==
=== Nationwide polling ===
{| class="wikitable"
! colspan="9" | Nationwide legislative election polls (60 seats)
|-
! rowspan="2" | Polling firm
! rowspan="2" | Fieldwork date
! rowspan="2" | Sample<br />size
! style="width:43px;" | [[Nuevas Ideas|NI]]
! style="width:43px;" | [[Nationalist Republican Alliance|ARENA]]
! rowspan="2" | Lead
|-
! style="background:blue;" |
! style="background:red;" |
|-
| Data Poll
| 8–12 Jul 2026
| 1,780
| '''–'''<br />{{font|size=75%|text=55 or 56}}
| –<br />{{font|size=75%|text=0}}
| –
|-
| LPG Datos
| 19–25 Jan 2026
| 1,200
| '''46.3'''<br />{{font|size=75%|text=40}}
| 2.3<br />{{font|size=75%|text=2}}
| 44.0
|}

=== Department-level polling ===
==== Ahuachapán ====
{| class="wikitable"
! colspan="9" | Ahuachapán legislative election polls (3 seats)
|}
==== San Salvador ====
{| class="wikitable"
! colspan="9" | San Salvador legislative election polls (11 seats)
|}
==== Exterior vote ====
{| class="wikitable"
! colspan="9" | Exterior vote legislative election polls (6 seats)
|}
"""


def test_presidential_party_preference_is_parsed_as_reported():
    polls = sp.parse_polls(PAGE, "PRESIDENT")
    assert [p.pollster for p in polls] == ["Data Poll", "IUDOP"]                 # the 2024 election row is not a poll
    dp = polls[0]
    assert dp.field_date == date(2026, 7, 12) and dp.sample_size == 1780
    assert dp.party_pct == {"NI": 88.0, "ARENA": 3.0}                             # "–" is not polled, never zero
    iu = polls[1]
    assert iu.party_pct == {"NI": 63.3, "ARENA": 1.4, "V": 1.2} and iu.sample_size is None
    assert iu.field_date == date(2026, 6, 30)                                     # month-only: the month's last day


def test_legislative_reads_the_percentage_not_the_projected_seats():
    polls = sp.parse_polls(PAGE, "LEGISLATIVE")
    assert len(polls) == 1                                                        # the seats-only row yields no poll
    assert polls[0].party_pct == {"NI": 46.3, "ARENA": 2.3}


def test_field_dates_seats_and_party_targets():
    assert sp.parse_field_date("29 Dec 2025 – 2 Jan 2026") == date(2026, 1, 2)
    assert sp.parse_field_date("Sept 2025") == date(2025, 9, 30)
    assert sp.parse_field_date("not a date") is None
    assert sp.department_seats(PAGE) == {"Ahuachapán": 3, "San Salvador": 11, "Exterior vote": 6}
    assert sp.party_targets(PAGE) == {"NI": "Nuevas Ideas", "ARENA": "Nationalist Republican Alliance", "V": "Vamos (El Salvador)"}


def test_average_uses_a_30_day_window(tmp_path, monkeypatch):
    monkeypatch.setattr(bp, "STATIC_DATA_DIR", tmp_path)
    (tmp_path / "elsalvador_parties.json").write_text(json.dumps({"parties": [
        {"abbr": "NI", "name": "New Ideas", "color": "#00ADEF", "leader": "Nayib Bukele", "photo": "/p.jpg"}]}))
    out = bp.build({"PRESIDENT": sp.parse_polls(PAGE, "PRESIDENT"), "LEGISLATIVE": sp.parse_polls(PAGE, "LEGISLATIVE")})
    pres = out["president"]
    assert pres["averageWindow"] == {"days": 30, "nPolls": 2}
    ni = next(a for a in pres["averaged"] if a["party"] == "NI")
    assert ni["avgPct"] == 75.65 and ni["leader"] == "Nayib Bukele" and ni["color"] == "#00ADEF"
    assert next(a for a in pres["averaged"] if a["party"] == "ARENA")["color"] == "#8a8f98"   # no metadata: neutral grey
    assert out["legislative"]["averageWindow"]["nPolls"] == 1


def test_empty_parse_never_overwrites_the_last_good_polls(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setattr(bp, "STATIC_DATA_DIR", tmp_path)
    (tmp_path / "elsalvador_polls.json").write_text('{"president": {"polls": [1]}}', encoding="utf-8")
    monkeypatch.setattr(bp.client, "fetch_and_parse", lambda: {"PRESIDENT": [], "LEGISLATIVE": []})
    with pytest.raises(RuntimeError):
        bp.main()
    assert (tmp_path / "elsalvador_polls.json").read_text(encoding="utf-8") == '{"president": {"polls": [1]}}'


def test_infobox_candidates_use_the_party_article_for_colour():
    wt = """
| candidate1        = [[Nayib Bukele]]
| party1            = Nuevas Ideas
| running_mate1     = [[Félix Ulloa]]
| candidate2        = [[Alirio García Flamenco]]
| party2            = [[National Coalition Party (El Salvador)|National Coalition Party]]
| running_mate2     = {{ill|Mauricio Vilanova|es}}
| candidate3        = Orlando del Cid
| party3            = Salvadoran Patriotic Fraternity
| running_mate3     = Josué Bryan Muñoz
| image4            =
"""
    got = cands.parse_infobox(wt)
    assert [c["name"] for c in got] == ["Nayib Bukele", "Alirio García Flamenco", "Orlando del Cid"]
    assert got[1]["partyTitle"] == "National Coalition Party (El Salvador)" and got[1]["party"] == "National Coalition Party"
    assert got[1]["runningMate"] == "Mauricio Vilanova" and got[2]["wikiTitle"] is None


def test_departments_and_seats_data_files():
    fc = json.loads((DATA / "elsalvador_departments.geojson").read_text(encoding="utf-8"))
    feats = fc["features"]
    assert len(feats) == 14 and {f["id"] for f in feats} >= {"SV-SS", "SV-LI", "SV-SM"}
    assert sum(f["properties"]["seats"] for f in feats) + fc["overseas"]["seats"] == 60   # the Assembly's 60 seats
    assert all(f["geometry"]["type"] == "MultiPolygon" for f in feats)
    assert next(f for f in feats if f["id"] == "SV-SS")["properties"]["seats"] == 11
    assert depts.norm("Departamento de Cuscatlán") == "Cuscatlan"
    cs = json.loads((DATA / "elsalvador_candidates.json").read_text(encoding="utf-8"))["candidates"]
    assert "Nayib Bukele" in {c["name"] for c in cs} and all(c["party"] and c["color"] for c in cs)


def test_polling_api_pages_and_listing():
    for office in ("president", "legislative"):
        r = client.get(f"/api/elsalvador/polling/{office}").json()
        assert r["available"] and r["election_date"] == "2027-02-28"
        top = r["candidates"][0]
        assert 0 < top["avg_pct"] < 1 and {"name", "photo_url", "color"} <= set(top)
        assert client.get(f"/polls/elsalvador/{office}").status_code == 200
    assert client.get("/api/elsalvador/polling/senate").status_code == 404
    text = client.get("/polls?country=SLV").text
    assert "Legislative Assembly" in text and "/polls/elsalvador/president" in text


def test_elsalvador_belongs_to_2027_only():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert 'registerWorldYearCountry(2027, "SLV"' in js and 'worldCountryEntryAllowed("SLV")' in js
    ids = {f.get("id") for f in json.loads((DATA / "world_countries.geojson").read_text(encoding="utf-8"))["features"]}
    assert "SLV" in ids
    assert "label: p.leader ? `${p.leader} (${p.abbr})`" in js   # parliamentary parties: leader (abbreviation), as in the UK
