from datetime import date

from app.services import spain_polling_client as spain
from ingestion.build_spain_polls import build_from_polls
from ingestion.israel_party_names import shorten as shorten_israel
from ingestion.nz_party_names import clean_leader, finish, photo_for

TABLE = """{|
|-
! rowspan="2"| Polling firm
! rowspan="2"| Fieldwork date
! rowspan="2"| Sample size
! rowspan="2"| Turnout
! [[File:x.svg|link=People's Party (Spain)|PP]]
! [[File:x.svg|link=Spanish Socialist Workers' Party|PSOE]]
! [[File:x.svg|link=Vox (political party)|Vox]]
! rowspan="2"| Lead
|-
! style="background:red;"|
! style="background:red;"|
! style="background:red;"|
|-
| Pollster A<ref>x</ref>
| 6–9 Oct
| 1,000
| 67.6
| '''32.0'''<br/>{{font|text=135}}
| 25.9<br/>{{font|text=103}}
| ?<br/>{{font|text=60}}
| 6.1
|-
| CIS
| ?
| 23.0
| 31.7
| 17.7
| 7.2
|}"""


def test_spain_header_targets_skip_rowspan_columns():
    assert spain._header_targets(TABLE) == [
        "People's Party (Spain)", "Spanish Socialist Workers' Party", "Vox (political party)",
    ]


def test_spain_end_date_and_pct():
    assert spain._parse_end_date("6–9 Oct") == date(2026, 10, 9)
    assert spain._parse_end_date("27 Dec–3 Jan") == date(2026, 1, 3)
    assert spain._parse_pct("'''32.6'''<br/>141") == 32.6
    assert spain._parse_pct("?<br/>8") is None


def test_spain_parse_skips_unknown_cells_and_misaligned_rows():
    polls = spain.parse_2026_polls("=====2026=====\n" + TABLE)
    assert len(polls) == 1  # the narrower CIS-style row is skipped, never force-aligned
    assert polls[0].party_pct == {"PP": 32.0, "PSOE": 25.9}  # Vox's "?" is not invented
    assert polls[0].field_date == date(2026, 10, 9)


def test_spain_build_averages_and_attaches_leaders():
    polls = spain.parse_2026_polls("=====2026=====\n" + TABLE)
    out = build_from_polls(polls)
    pp = out["averaged"][0]
    assert pp["party"] == "PP" and pp["avgPct"] == 32.0
    assert pp["leader"] == "Alberto Núñez Feijóo" and pp["photo"] == "/static/images/portraits/Q2457783.png"      # the manifest-approved cutout (Wikidata Q2457783) wins over the legacy opaque spain_candidates photo


def test_israel_short_names_apply_to_keys_and_values():
    assert shorten_israel({"United Torah Judaism": 5.9, "x": ["Otzma Yehudit"]}) == {"UTJ": 5.9, "x": ["Otzma"]}


def test_nz_leaders_photos_and_short_names():
    assert clean_leader("Marama Davidson<br/>Chlöe Swarbrick") == "Marama Davidson & Chlöe Swarbrick"
    assert photo_for("Marama Davidson<br/>Chlöe Swarbrick").endswith("marama_davidson.jpg")
    assert photo_for(None) is None
    results = {"partyVote": {"parties": [{"name": "New Zealand National Party", "leader": "Christopher Luxon"}]},
               "electorates": [{"candidates": [{"party": "New Zealand National Party"}]}]}
    out = finish(results)
    assert out["partyVote"]["parties"][0]["name"] == "National"
    assert out["electorates"][0]["candidates"][0]["party"] == "National"
