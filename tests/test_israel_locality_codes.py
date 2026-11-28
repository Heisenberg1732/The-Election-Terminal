"""The CBS-register crosswalk: locality code -> official district -> the existing shape id, with every non-mapping explained."""
from ingestion import israel_locality_codes as codes


def rec(code, name, district_code, district_name):
    return {"סמל יישוב": code, "שם יישוב": name, "שם יישוב באנגלית": name, "סמל מחוז": district_code, "שם מחוז": district_name}


def test_official_district_codes_map_to_the_existing_shapes():
    table = codes.build_table([rec(5000, "תל אביב - יפו", 5, "תל אביב"), rec(3000, "ירושלים", 1, "ירושלים"), rec(9000, "באר שבע", 6, "הדרום"), rec(4000, "חיפה", 3, "חיפה"), rec(7000, "נצרת", 2, "הצפון"), rec(8700, "רעננה", 4, "המרכז")], "2023", "u")
    assert {c: v["shapeId"] for c, v in table["localities"].items()} == {"5000": "ISR-3057", "3000": "ISR-3058", "9000": "ISR-3053", "4000": "ISR-3054", "7000": "ISR-3056", "8700": "ISR-3055"}


def test_judea_and_samaria_is_its_own_district_shape_not_the_nearest_district():
    entry = codes.build_table([rec(3616, "אריאל", 7, "אזור יהודה ושומרון")], "2023", "u")["localities"]["3616"]
    assert entry["shapeId"] == "ISR-JS" and entry["reason"] is None


def test_a_district_code_whose_name_does_not_match_is_not_mapped():
    entry = codes.build_table([rec(1, "מקום", 5, "משהו אחר")], "2023", "u")["localities"]["1"]
    assert entry["shapeId"] is None and "not mapped" in entry["reason"]


def test_codes_are_identifiers_kept_as_text_without_leading_zeros_or_float_tails():
    assert codes.canonical_code("0070") == "70" and codes.canonical_code(70.0) == "70" and codes.canonical_code(" 5000 ") == "5000"


def test_coverage_counts_each_vote_once_in_disjoint_categories():
    table = codes.build_table([rec(1, "א", 5, "תל אביב"), rec(2, "ב", 8, "מחוז לא מוכר")], "2023", "u")
    roster = [{"סמל ישוב": 1, "שם ישוב": "א", "כשרים": 100}, {"סמל ישוב": 2, "שם ישוב": "ב", "כשרים": 30}, {"סמל ישוב": 99, "שם ישוב": "לא ידוע", "כשרים": 5}, {"סמל ישוב": 0, "שם ישוב": "מעטפות חיצוניות", "כשרים": 50}]
    report = codes.coverage(table, roster)
    assert report["validVotes"] == {"mapped": 100, "outside_footprint": 30, "not_in_register": 5, "special_or_no_code": 50}
    assert report["mappedShareOfValidVotes"] == 100 / 185
