"""The New Jersey Division of Elections municipal PDFs: how a printed place name finds its map unit (offline; the map's own boundary file)."""
from ingestion import load_new_jersey_municipal as nj

INDEX = nj.municipalities()


def geoid(county, label):
    return nj.resolve(county, label, INDEX)


def test_type_words_in_every_spelling_find_the_same_place():
    assert geoid("Camden", "Cherry Hill Township") == geoid("Camden", "Cherry Hill Twp")
    assert geoid("Camden", "Gloucester Townshp") == geoid("Camden", "Gloucester Twp")


def test_a_city_named_in_full_is_not_the_township_of_the_same_stem():
    assert geoid("Atlantic", "Egg Harbor City") != geoid("Atlantic", "Egg Harbor Twp")
    assert geoid("Atlantic", "Atlantic City") == "3400102080"


def test_spelling_slips_and_short_forms():
    assert geoid("Warren", "Phillpsburg Town") == geoid("Warren", "Phillipsburg Town")
    assert geoid("Essex", "South Orange") and geoid("Mercer", "City of Trenton")


def test_clinton_town_and_township_are_told_apart():
    assert geoid("Hunterdon", "Clinton") != geoid("Hunterdon", "Clinton Twp")


def test_unallocated_rows_are_recognised():
    assert nj.UNALLOCATED.fullmatch("Federal Overseas") and nj.UNALLOCATED.fullmatch("Federal Oversees") and nj.UNALLOCATED.fullmatch("Emergency")
