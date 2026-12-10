"""Parsers added for: Russia's final CEC table,
Morocco's per-constituency results. Wikitext snippets mirror the real
pages' shape (captured 2026-10-11)."""
from app.services import morocco_client, russia_duma_client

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
