import pytest

from ingestion import load_dc_ward_results as lw


def table(n_wards=8):
    rows = []
    for w in range(1, n_wards + 1):
        rows.append(f"|- style=\"text-align:center;\"\n|{{{{party shading/Democratic}}}}|Ward {w}\n|{{{{party shading/Democratic}}}}|{w}0,000\n|{{{{party shading/Democratic}}}}|80.00%\n"
                    f"|{{{{party shading/Republican}}}}|{w}00\n|{{{{party shading/Republican}}}}|5.00%\n|{{{{party shading/Others}}}}|{w}0\n|{{{{party shading/Others}}}}|1.00%")
    return "=== Results by ward ===\n{| class=\"wikitable\"\n! Ward\n" + "\n".join(rows) + "\n|}\n"


def test_parses_votes_for_democrat_republican_and_others_per_ward():
    out = lw.parse_ward_table(table())
    assert out[1] == (10000, 100, 10) and out[8] == (80000, 800, 80) and sorted(out) == list(range(1, 9))


def test_a_missing_ward_stops_the_build():
    with pytest.raises(ValueError):
        lw.parse_ward_table(table(7))
