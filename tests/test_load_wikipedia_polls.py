from types import SimpleNamespace

from app.models.election import ElectionType, OfficeType
from ingestion.load_wikipedia_polls import _ordinal, extract_polling_wikitext, section_path_for_race


def _race(election_type, party=None, is_runoff=False, district=None, office_type=OfficeType.SENATE):
    office = SimpleNamespace(district=district, type=office_type, races=[])
    race = SimpleNamespace(election_type=election_type, party=party, is_runoff=is_runoff, office=office)
    office.races.append(race)
    return race


def _house_special_district(primary_parties, district="14"):
    """Builds a small set of sibling races sharing one Office -- primary
    race(s) per entry in `primary_parties` (None = one blanket primary,
    e.g. [None]; ["DEM", "REP"] = two partisan primaries) plus one GENERAL
    race, all wired to the same office.races so
    _is_blanket_house_special's sibling lookup has something real to find.
    """
    office = SimpleNamespace(district=district, type=OfficeType.HOUSE_SPECIAL, races=[])
    for party in primary_parties:
        office.races.append(SimpleNamespace(election_type=ElectionType.PRIMARY, party=party, is_runoff=False, office=office))
    general = SimpleNamespace(election_type=ElectionType.GENERAL, party=None, is_runoff=False, office=office)
    office.races.append(general)
    return office


# ---------- section_path_for_race ----------

def test_general_election_path():
    race = _race(ElectionType.GENERAL)
    assert section_path_for_race(race, is_flat=True) == ["General election"]


def test_party_primary_path():
    race = _race(ElectionType.PRIMARY, party="DEM")
    assert section_path_for_race(race, is_flat=True) == ["Democratic primary"]


def test_blanket_primary_returns_none():
    race = _race(ElectionType.PRIMARY, party=None)
    assert section_path_for_race(race, is_flat=True) is None


def test_primary_runoff_nests_under_first_round_section():
    race = _race(ElectionType.PRIMARY, party="REP", is_runoff=True)
    assert section_path_for_race(race, is_flat=True) == ["Republican primary", "Runoff"]


def test_general_runoff_nests_under_general_election():
    race = _race(ElectionType.GENERAL, is_runoff=True)
    assert section_path_for_race(race, is_flat=True) == ["General election", "Runoff"]


def test_non_runoff_primary_unaffected():
    race = _race(ElectionType.PRIMARY, party="DEM", is_runoff=False)
    assert section_path_for_race(race, is_flat=True) == ["Democratic primary"]


def test_house_district_runoff_path_ordering():
    race = _race(ElectionType.PRIMARY, party="REP", is_runoff=True, district="06")
    assert section_path_for_race(race, is_flat=False) == ["District 6", "Republican primary", "Runoff"]


def test_house_district_general_path_ordering():
    race = _race(ElectionType.GENERAL, district="06")
    assert section_path_for_race(race, is_flat=False) == ["District 6", "General election"]


# ---------- extract_polling_wikitext against a real-shaped runoff page ----------

GA_SENATE_REPUBLICAN_PRIMARY_WIKITEXT = """
== Democratic primary ==
=== Polling ===
dem primary polling table here

== Republican primary ==
=== Polling ===
first-round REP primary polling table here

=== Runoff ===
==== Polling ====
runoff polling table here
==== Results ====
runoff results here

== General election ==
=== Polling ===
general polling table here
"""


def test_extract_polling_wikitext_first_round_gets_first_round_section_not_runoff():
    text = extract_polling_wikitext(GA_SENATE_REPUBLICAN_PRIMARY_WIKITEXT, ["Republican primary"])
    assert "first-round REP primary polling table here" in text
    assert "runoff polling table here" not in text


def test_extract_polling_wikitext_runoff_gets_nested_runoff_section():
    text = extract_polling_wikitext(GA_SENATE_REPUBLICAN_PRIMARY_WIKITEXT, ["Republican primary", "Runoff"])
    assert "runoff polling table here" in text
    assert "first-round REP primary polling table here" not in text


def test_extract_polling_wikitext_general_unaffected_by_runoff_nesting_elsewhere():
    text = extract_polling_wikitext(GA_SENATE_REPUBLICAN_PRIMARY_WIKITEXT, ["General election"])
    assert "general polling table here" in text


# ---------- HOUSE_SPECIAL section paths ----------

def test_house_special_blanket_primary_uses_first_round_heading():
    office = _house_special_district([None])
    primary = next(r for r in office.races if r.election_type == ElectionType.PRIMARY)
    assert section_path_for_race(primary, is_flat=True) == ["First round"]


def test_house_special_blanket_general_uses_runoff_heading():
    # The GENERAL race's own party is always None regardless of blanket vs.
    # partisan -- this must be resolved from the sibling blanket PRIMARY
    # (party=None), not the GENERAL race's own (uninformative) party field.
    office = _house_special_district([None])
    general = next(r for r in office.races if r.election_type == ElectionType.GENERAL)
    assert section_path_for_race(general, is_flat=True) == ["Runoff"]


def test_house_special_partisan_primary_uses_ordinary_party_heading():
    office = _house_special_district(["DEM", "REP"], district="20")
    rep_primary = next(r for r in office.races if r.election_type == ElectionType.PRIMARY and r.party == "REP")
    assert section_path_for_race(rep_primary, is_flat=True) == ["Republican primary"]


def test_house_special_partisan_general_uses_ordinary_general_heading():
    # Regression guard: a partisan district's GENERAL race also has
    # party=None (a general is always one combined race), so this must NOT
    # be misread as a blanket district just because party is None here too
    # -- it's only blanket if the sibling PRIMARY races were also party=None.
    office = _house_special_district(["DEM", "REP"], district="20")
    general = next(r for r in office.races if r.election_type == ElectionType.GENERAL)
    assert section_path_for_race(general, is_flat=True) == ["General election"]


CA14_SPECIAL_WIKITEXT = """
== Background ==
== Candidates ==
=== Advanced to runoff ===

== First round ==
=== Endorsements ===
=== Results ===

== Runoff ==
=== Endorsements ===
=== Fundraising ===
=== Results ===
"""


def test_extract_polling_wikitext_returns_none_when_page_has_no_polling_section():
    # Confirmed live: California's 14th district special election page has
    # First round/Runoff headings but no Polling subsection under either --
    # must report "no usable polling section," not crash or grab something else.
    assert extract_polling_wikitext(CA14_SPECIAL_WIKITEXT, ["First round"]) is None
    assert extract_polling_wikitext(CA14_SPECIAL_WIKITEXT, ["Runoff"]) is None


# ---------- _ordinal ----------

def test_ordinal_common_cases():
    assert _ordinal(1) == "1st"
    assert _ordinal(2) == "2nd"
    assert _ordinal(3) == "3rd"
    assert _ordinal(4) == "4th"
    assert _ordinal(14) == "14th"
    assert _ordinal(20) == "20th"


def test_ordinal_teens_are_all_th_even_when_last_digit_looks_like_1_2_3():
    assert _ordinal(11) == "11th"
    assert _ordinal(12) == "12th"
    assert _ordinal(13) == "13th"


def test_ordinal_twenty_first_and_beyond():
    assert _ordinal(21) == "21st"
    assert _ordinal(22) == "22nd"
    assert _ordinal(23) == "23rd"
