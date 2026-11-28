
from app.services.russia_duma_client import parse_constituencies, parse_nomination_summary
from tests.fixtures.russia_duma import REAL_RUSSIA_DUMA_DISPUTED_SAMPLE, REAL_RUSSIA_DUMA_SAMPLE


# ---------- parse_nomination_summary ----------

def test_parse_nomination_summary_all_parties_present():
    summary = parse_nomination_summary(REAL_RUSSIA_DUMA_SAMPLE)
    parties = {p.party for p in summary}
    assert parties == {
        "Единая Россия", "Зелёные", "Коммунисты России", "КПРФ", "ЛДПР",
        "Новые люди", "Партия пенсионеров", "Партия прямой демократии",
        "Родина", "Самовыдвиженцы", "Справедливая Россия", "Яблоко",
    }


def test_parse_nomination_summary_real_counts():
    summary = parse_nomination_summary(REAL_RUSSIA_DUMA_SAMPLE)
    by_party = {p.party: p for p in summary}
    er = by_party["Единая Россия"]
    assert er.nominated == 224
    assert er.lost_nominee_status == 2
    assert er.registration_refused == 0
    assert er.withdrew_after_registration == 2
    assert er.registered == 220

    independents = by_party["Самовыдвиженцы"]
    assert independents.nominated == 83
    assert independents.lost_nominee_status == 71
    assert independents.registered == 4


def test_parse_nomination_summary_excludes_total_row():
    summary = parse_nomination_summary(REAL_RUSSIA_DUMA_SAMPLE)
    assert not any(p.party == "Итого" for p in summary)


# ---------- parse_constituencies (pre-election) ----------

def test_parse_constituencies_finds_both_real_districts():
    constituencies = parse_constituencies(REAL_RUSSIA_DUMA_SAMPLE)
    numbers = [c.number for c in constituencies]
    assert numbers == [1, 2]


def test_parse_constituencies_real_names_and_regions():
    constituencies = parse_constituencies(REAL_RUSSIA_DUMA_SAMPLE)
    c1, c2 = constituencies
    assert c1.name == "Адыгейский"
    assert c1.region == "Республика Адыгея"
    assert c1.is_disputed_territory is False
    assert c2.name == "Алтайский"
    assert c2.region == "Республика Алтай"


def test_parse_constituencies_candidates_have_no_votes_yet():
    c1 = parse_constituencies(REAL_RUSSIA_DUMA_SAMPLE)[0]
    assert len(c1.candidates) == 7
    names = {c.name for c in c1.candidates}
    assert "Резник Владислав Матусович" in names
    for cand in c1.candidates:
        assert cand.votes is None
        assert cand.pct is None
        assert cand.withdrawn is False


def test_parse_constituencies_real_party_names_kept_verbatim():
    c1 = parse_constituencies(REAL_RUSSIA_DUMA_SAMPLE)[0]
    by_name = {c.name: c for c in c1.candidates}
    assert by_name["Резник Владислав Матусович"].party == "Единая Россия"
    assert by_name["Непсо Тимур Хазретович"].party == "Родина"


def test_parse_constituencies_smart_voting_endorsement_detected():
    c1 = parse_constituencies(REAL_RUSSIA_DUMA_SAMPLE)[0]
    by_name = {c.name: c for c in c1.candidates}
    assert by_name["Цахаев Рашид Юрьевич"].smart_voting_endorsed is True
    assert by_name["Резник Владислав Матусович"].smart_voting_endorsed is False


def test_parse_constituencies_second_district_real_candidates():
    c2 = parse_constituencies(REAL_RUSSIA_DUMA_SAMPLE)[1]
    names = {c.name for c in c2.candidates}
    assert names == {
        "Суразов Александр Германович", "Пастухов Павел Николаевич",
        "Бакрасов Аржан Иванович", "Рехтин Роман Александрович",
        "Бакрасов Айрат Алексеевич", "Груздев Александр Анатольевич",
        "Кухтуеков Сергей Владимирович",
    }


# ---------- parse_constituencies (disputed territory) ----------

def test_parse_constituencies_disputed_territory_flagged():
    constituencies = parse_constituencies(REAL_RUSSIA_DUMA_DISPUTED_SAMPLE)
    assert len(constituencies) == 1
    c13 = constituencies[0]
    assert c13.number == 13
    assert c13.name == "Макеевский"
    assert c13.region == "ДНР"
    assert c13.is_disputed_territory is True


def test_parse_constituencies_disputed_territory_withdrawn_candidate_detected():
    # Real, terser status code ("УСВК", not the usual "выбывший (после
    # регистрации) кандидат" text) on a real <s>struck-through</s> row --
    # confirmed only detected via the raw name_cell's own <s> tag, not the
    # cleaned status text alone (see russia_duma_client's own comment).
    c13 = parse_constituencies(REAL_RUSSIA_DUMA_DISPUTED_SAMPLE)[0]
    by_name = {c.name: c for c in c13.candidates}
    withdrawn_cand = by_name["Киселёв Юрий Анатольевич"]
    assert withdrawn_cand.withdrawn is True
    assert withdrawn_cand.status == "УСВК"
    # Every other real candidate in this district is still active.
    active = [c for c in c13.candidates if not c.withdrawn]
    assert len(active) == 6


def test_a_five_cell_results_row_without_a_status_column_is_read_as_party_candidate_votes():
    """Districts that publish votes use [swatch, party, candidate, votes, pct]; reading that as the six-cell shape once turned the party into the candidate's name."""
    from app.services import russia_duma_client as client

    section = """=== Округ № 1 ===
{| class="wikitable"
|+ [[Республика Адыгея]] — Округ № 1 (Адыгейский)
! colspan="2" | Партия
! Кандидат
! Голосов
! %
|-
| bgcolor="#2E4EA4" |
| [[Единая Россия]]
| [[Резник, Владислав Матусович|Резник Владислав Матусович]]
| 179 768
| 67,09
|-
| bgcolor="#CC1111" |
| [[КПРФ]]
| Ситникова Марина Сергеевна
| 22 350
| 8,34
|-
| colspan="3" align="right" | Недействительных бюллетеней
| 4394
| 1,64
|-
| colspan="3" align="right" | Явка по округу
| 267 938
| 79,29
|}
"""
    c = client._parse_constituency_table(1, section)
    assert [(k.party, k.name, k.votes) for k in c.candidates] == [("Единая Россия", "Резник Владислав Матусович", 179768), ("КПРФ", "Ситникова Марина Сергеевна", 22350)]
