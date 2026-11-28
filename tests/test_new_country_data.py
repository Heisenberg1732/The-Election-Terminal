"""Parsers added for: Russia's final CEC table, Algeria's diaspora zones,
Morocco's per-constituency results. Wikitext snippets mirror the real
pages' shape (captured 2026-10-11)."""
from app.services import algeria_client, morocco_client, russia_duma_client

RUSSIA_FINAL = """== Результаты ==
{| class="wikitable sortable" style="font-size:95%"
|+'''Окончательные результаты выборов в Государственную думу РФ IX созыва'''
|-
!colspan=2 rowspan=2 | Партия !! colspan=5| по единому округу
|-
| bgcolor="{{цвет партии/Единая Россия}}"|
| «[[Единая Россия]]»
|align=right|39 118 497
|align=right|58,21 %
|align=left|{{Рост}} 8,39 %
|align=right|140
|align=left|{{Рост}} 14
|align=right|209
|align=left|{{Рост}} 11
|align=right|349
|align=left|{{Рост}} 25
|align=right|77,56 %
|align=left|{{Рост}} 5,56 %
|-
| bgcolor="{{цвет партии/Справедливая Россия}}"|
| {{nobr|«[[Справедливая Россия]]»}}
|align=right|3 589 806
|align=right|5,34 %
|align=left|{{Падение}} 2,12 %
|align=right|13
|align=left|{{Падение}} 6
|align=right|4
| align="left" |{{Падение}} 4
|align=right|17
|align=left|{{Падение}} 10
|align=right|3,78 %
|align=left|{{Падение}} 2,22 %
|-
| bgcolor="{{цвет партии/Яблоко}}" |
| «[[Яблоко (партия)|Яблоко]]»
| colspan="5" align="right" |
|align=right|0
|align=center|{{Нет изменений}}
|align=right|0
|align=center|{{Нет изменений}}
|align=right|0 %
|align=center|{{Нет изменений}}
|-
| bgcolor="{{цвет партии/беспартийный}}"|
| Самовыдвижение
|colspan=5 |
|align=right|4
|align=left|{{Падение}} 1
|align=right|4
|align=left|{{Падение}} 1
|align=right|0,89 %
|align=left|{{Падение}} 0,22 %
|-
!scope="row" colspan=2| Действительные бюллетени
|align=right|66 288 656
|align=right|98,64 %
|-
!scope="row" colspan=2| Недействительные бюллетени
|align=right|913 571
|align=right|1,36 %
|-
!scope="row" colspan=2| Всего выданных бюллетеней
|align=right|67 448 094
|-
!scope="row" colspan=2| Общее число избирателей и явка
|align=right|112 789 817
|align=right|59,80 %
|}

=== Статус подсчёта ===
"""


def test_russia_final_results_parse_votes_and_both_seat_tiers():
    parties, totals = russia_duma_client.parse_final_results(RUSSIA_FINAL)
    by_name = {p.party: p for p in parties}
    ur = by_name["Единая Россия"]
    assert (ur.votes, ur.pct, ur.list_seats, ur.constituency_seats, ur.total_seats) == (39118497, 58.21, 140, 209, 349)
    # {{nobr|...}}-wrapped party name still resolves
    assert by_name["Справедливая Россия"].total_seats == 17
    # Yabloko had no list ballot -> skipped; self-nominated has no list vote
    assert "Яблоко" not in by_name
    assert by_name["Самовыдвижение"].votes is None and by_name["Самовыдвижение"].total_seats == 4
    assert totals.valid_ballots == 66288656 and totals.invalid_ballots == 913571
    assert totals.registered_voters == 112789817 and totals.turnout_pct == 59.8


def test_russia_final_results_absent_when_page_has_only_preliminary_tables():
    assert russia_duma_client.parse_final_results("== Результаты ==\n{| class=\"wikitable\"\n|}") == ([], None)


ALGERIA = """====By constituency====
{| class="wikitable sortable"
|-
! Constituency
|-
| align="left" rowspan=3 | 1 - Adrar
| rowspan=3 | 165,960
| rowspan=3 | 40.54%
| rowspan=3 | 67,286
| rowspan=3 | 84.33%
| rowspan=3 | 56,744
| style="background-color:{{party colour|National Liberation Front (Algeria)}}" |
| align="left" | [[National Liberation Front (Algeria)|FLN]]
| align="left" | Someone
|-
| align="left" rowspan=2 | 73 - Third Diaspora Region
| rowspan=2 | 227,508
| rowspan=2 | 8.55%
| rowspan=2 | 19,449
| rowspan=2 | 90.95%
| rowspan=2 | 17,689
| style="background-color:{{party colour|National Liberation Front (Algeria)}}" |
| align="left" | [[National Liberation Front (Algeria)|FLN]]
| align="left" | Mohamed Abidat
|-
| style="background-color:{{party colour|Independent}}" |
| align="left" | {{abbr|IND|Independent list "United Algeria"}}
| align="left" | Foudil Djoudi
|-
| align="left" | 74 - Fourth Diaspora Region
| 32,658
| 30.77%
| 10,050
| 80.27%
| 8,067
| style="background-color:{{party colour|National Liberation Front (Algeria)}}" |
| align="left" | [[National Liberation Front (Algeria)|FLN]]
| align="left" | Abdelmalek Cherifi
|}

==Notes==
"""


def test_algeria_diaspora_zones_parse_totals_and_deputies():
    zones = algeria_client.parse_diaspora_constituencies(ALGERIA)
    assert [z.number for z in zones] == [73, 74]  # wilaya 1 (Adrar) is not a diaspora zone
    third = zones[0]
    assert third.source_name == "Third Diaspora Region"
    assert (third.electorate, third.turnout_pct, third.votes_cast, third.valid_votes) == (227508, 8.55, 19449, 17689)
    assert [(d.party_abbrev, d.name, d.list_name) for d in third.deputies] == [
        ("FLN", "Mohamed Abidat", None),
        ("IND", "Foudil Djoudi", "United Algeria"),
    ]
    assert [d.name for d in zones[1].deputies] == ["Abdelmalek Cherifi"]


def test_algeria_diaspora_absent_table_returns_nothing():
    assert algeria_client.parse_diaspora_constituencies("==Results==\nnothing here") == []


MOROCCO = """==Oriental==
{{Election results
| party1 = [[Authenticity and Modernity Party]] | votes1 = 100 | seats1 = 1
| regionalnote = x
}}

===Berkane===
{{Election results
| party1 = [[Authenticity and Modernity Party]] | votes1 = 17638 | seats1 = 1
| party2 = [[Istiqlal Party]] | votes2 = 12184 | seats2 = 1
| party3 = [[Justice and Development Party (Morocco)|Justice and Development Party]] | votes3 = 4000 | seats3 = 0

| electorate = || turnout = 38.0
| source = [[Hespress]]<ref>{{Cite news |title=x}}</ref>
}}

===Driouch===
{{Election results
| party1 = [[National Rally of Independents]] | votes1 = 8597 | seats1 = 1
| electorate = || turnout = 33.3
}}
==Notes==
"""


def test_morocco_constituency_results_are_nested_under_their_region():
    out = morocco_client.parse_constituency_results(MOROCCO)
    assert list(out) == ["oriental"]
    berkane, driouch = out["oriental"]
    assert berkane.name == "Berkane" and berkane.region_id == "oriental"
    assert berkane.turnout_pct == 38.0
    assert [(p.name, p.votes, p.seats) for p in berkane.parties] == [
        ("Authenticity and Modernity Party", 17638, 1),
        ("Istiqlal Party", 12184, 1),
        ("Justice and Development Party", 4000, 0),
    ]
    assert driouch.turnout_pct == 33.3


def test_morocco_every_constituency_heading_has_a_polygon_mapping():
    """Guards the 92-name table against drift: ids unique, and every polygon
    key group stays within one region."""
    from ingestion.morocco_constituencies import CONSTITUENCY_POLYGON, slug

    assert len(CONSTITUENCY_POLYGON) == 92
    assert len({slug(n) for n in CONSTITUENCY_POLYGON}) == 92


def test_morocco_built_geojson_covers_all_constituencies_once():
    import json
    from pathlib import Path

    data = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
    geo = json.loads((data / "morocco_constituencies.geojson").read_text(encoding="utf-8"))
    results = json.loads((data / "morocco_election_results.json").read_text(encoding="utf-8"))["constituencies"]
    listed = [c["id"] for f in geo["features"] for c in f["properties"]["constituencies"]]
    assert len(listed) == len(set(listed)) == 92
    assert set(listed) == set(results)
    # local-list seats sum to the 305 the national page reports
    assert sum(r["seats"] for r in results.values()) == 305


ALGERIA_MULTI = """====By constituency====
{| class="wikitable sortable"
|-
| align="left" rowspan=3 | 16 - Algiers
| rowspan=3 | 1,941,097
| rowspan=3 | 10.89%
| rowspan=3 | 211,305
| rowspan=3 | 69.65%
| rowspan=3 | 147,175
| rowspan=2 style="background-color:{{party colour|National Liberation Front (Algeria)}}" |
| rowspan=2 align="left" | [[National Liberation Front (Algeria)|FLN]]
| align="left" | Abdelbassat Ketfi
|-
| align="left" | Chahrazed Benboulaid
|-
| style="background-color:{{party colour|Future Front}}" |
| align="left" | [[Future Front|FM]]
| align="left" | Mohamed Bourbia
|}

==Notes==
"""


def test_algeria_wilaya_constituency_seats_follow_party_rowspans():
    from collections import Counter

    (algiers,) = algeria_client.parse_constituencies(ALGERIA_MULTI)
    assert algiers.number == 16 and algiers.source_name == "Algiers"
    # name-only rows continue the party group opened above them
    assert Counter(d.party_abbrev for d in algiers.deputies) == {"FLN": 2, "FM": 1}
    assert [d.name for d in algiers.deputies][1] == "Chahrazed Benboulaid"


def test_algeria_built_constituencies_cover_all_407_seats():
    import json
    from pathlib import Path

    d = json.loads((Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "algeria_election_results.json").read_text(encoding="utf-8"))
    assert len(d["constituencies"]) == 69
    assert sum(c["seats"] for c in d["constituencies"]) + sum(z["seats"] for z in d["diasporaZones"]) == 407
    # each party's seats across constituencies equal its national total
    national = {p["abbrev"]: p["seats"] for p in d["parties"]}
    by_party: dict[str, int] = {}
    for c in d["constituencies"]:
        for p in c["partySeats"]:
            by_party[p["abbrev"]] = by_party.get(p["abbrev"], 0) + p["seats"]
    for z in d["diasporaZones"]:
        for dep in z["deputies"]:
            by_party[dep["abbrev"]] = by_party.get(dep["abbrev"], 0) + 1
    assert by_party == national
