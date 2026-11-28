from ingestion.load_census_demographics import (
    _age_bracket_sums,
    _int_or_none,
    _line,
    _sum_or_none,
    _sum_required,
    _voting_age_population,
)


def test_int_or_none_parses_real_value():
    assert _int_or_none("59947") == 59947


def test_int_or_none_treats_suppression_sentinel_as_none():
    # -666666666 is the real Census Bureau data-quality suppression marker
    # (too small a sample to publish reliably) -- never a real count.
    assert _int_or_none("-666666666") is None


def test_int_or_none_treats_blank_and_dot_as_none():
    assert _int_or_none("") is None
    assert _int_or_none(".") is None


def test_int_or_none_strips_whitespace():
    assert _int_or_none(" 42 ") == 42


def test_line_reads_1_indexed_line_matching_census_table_shell():
    values = [100, 200, 300]
    assert _line(values, 1) == 100
    assert _line(values, 3) == 300


def test_line_out_of_range_returns_none_rather_than_raising():
    assert _line([100], 5) is None


def test_line_none_values_list_returns_none():
    assert _line(None, 1) is None


def test_sum_or_none_sums_present_values():
    assert _sum_or_none(10, 20, None) == 30


def test_sum_or_none_all_none_returns_none_not_zero():
    # A county whose bachelor's-degree-or-higher components are ALL
    # suppressed shouldn't read as a real, sourced "0" -- that would be
    # indistinguishable from an actual real count of zero.
    assert _sum_or_none(None, None) is None


def test_sum_required_sums_present_values():
    assert _sum_required(10, 20, 30) == 60


def test_sum_required_any_none_returns_none():
    # Unlike _sum_or_none (for combining independent optional buckets),
    # this is for a subtraction step where a missing component must NOT
    # be silently treated as zero -- that would understate the age band
    # being subtracted and so overstate the voting-age population coming
    # out the other end.
    assert _sum_required(10, None, 30) is None


def _synthetic_sex_by_age_row():
    """A real-shaped 49-line B01001 row (line 1 = total, line 2 = Male
    subtotal, lines 3-25 = Male's 23 real age bins, line 26 = Female
    subtotal, lines 27-49 = Female's 23 real age bins) -- built from named
    age-band lists so the test's own expected sums are computed the same
    way _voting_age_population/_age_bracket_sums compute theirs, rather
    than a hand-typed number that could silently drift from the real line
    layout.
    """
    male_under18 = [30, 30, 30, 20]  # lines 3-6
    male_18_29 = [15, 10, 10, 25, 40]  # lines 7-11
    male_30_44 = [40, 40, 40]  # lines 12-14
    male_45_64 = [30, 30, 30, 10, 15]  # lines 15-19
    male_65_plus = [10, 15, 20, 15, 10, 5]  # lines 20-25
    male_total = sum(male_under18 + male_18_29 + male_30_44 + male_45_64 + male_65_plus)

    female_under18 = [25, 25, 25, 15]  # lines 27-30
    female_18_29 = [12, 8, 8, 20, 35]  # lines 31-35
    female_30_44 = [35, 35, 35]  # lines 36-38
    female_45_64 = [25, 25, 25, 8, 12]  # lines 39-43
    female_65_plus = [8, 12, 18, 12, 8, 4]  # lines 44-49
    female_total = sum(female_under18 + female_18_29 + female_30_44 + female_45_64 + female_65_plus)

    total = male_total + female_total
    values = (
        [total, male_total] + male_under18 + male_18_29 + male_30_44 + male_45_64 + male_65_plus
        + [female_total] + female_under18 + female_18_29 + female_30_44 + female_45_64 + female_65_plus
    )
    assert len(values) == 49  # sanity check on the fixture itself
    return values, {
        "total": total,
        "under_18": sum(male_under18) + sum(female_under18),
        "age_18_29": sum(male_18_29) + sum(female_18_29),
        "age_30_44": sum(male_30_44) + sum(female_30_44),
        "age_45_64": sum(male_45_64) + sum(female_45_64),
        "age_65_plus": sum(male_65_plus) + sum(female_65_plus),
    }


def test_voting_age_population_matches_total_minus_under_18():
    values, expected = _synthetic_sex_by_age_row()
    assert _voting_age_population(values, 27) == expected["total"] - expected["under_18"]


def test_voting_age_population_none_row_returns_none():
    assert _voting_age_population(None, 27) is None


def test_age_bracket_sums_match_expected():
    values, expected = _synthetic_sex_by_age_row()
    brackets = _age_bracket_sums(values)
    assert "under_18" not in brackets
    assert brackets["age_18_29"] == expected["age_18_29"]
    assert brackets["age_30_44"] == expected["age_30_44"]
    assert brackets["age_45_64"] == expected["age_45_64"]
    assert brackets["age_65_plus"] == expected["age_65_plus"]
    # The four brackets plus the real under-18 population (kept out of
    # CountyAgeDistribution -- see its own docstring) still accounts for
    # the whole real total, confirming no line got double-counted or
    # dropped when under_18 was removed as its own bracket.
    assert sum(brackets.values()) + expected["under_18"] == expected["total"]


def test_age_bracket_sums_none_row_returns_none():
    assert _age_bracket_sums(None) is None
