from ingestion import load_census_demographics as lc


def _b15003(**over):
    # 25 real lines; line 1 is the 25+ population
    values = [1000] + [10] * 24
    for line, v in over.items():
        values[int(line[1:]) - 1] = v
    return values


def test_levels_group_the_b15003_lines():
    out = lc._education_levels(_b15003())
    assert out["population_25_plus"] == 1000
    assert out["no_schooling"] == 10
    assert out["grade_school"] == 100  # lines 3-12: nursery through 8th grade
    assert out["some_high_school"] == 40  # lines 13-16
    assert out["high_school_diploma"] == 20  # diploma + GED
    assert out["some_college"] == 20
    assert out["associate"] == out["bachelors"] == out["masters"] == out["professional"] == out["doctorate"] == 10


def test_a_suppressed_line_makes_its_group_none_not_a_partial_sum():
    out = lc._education_levels(_b15003(L5=None))
    assert out["grade_school"] is None and out["some_high_school"] == 40
