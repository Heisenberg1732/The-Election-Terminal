"""A reporting percentage built from COUNTIES that have any votes ("counties_reporting") must never drive a math-clinch call: most counties report something early while a small
share of the vote is in. Other bases behave as before."""
from datetime import datetime, timezone
from types import SimpleNamespace

from app.services import race_calling_service as rcs

NOW = datetime(2026, 11, 4, tzinfo=timezone.utc)


def rec(name, votes, pct, basis, county=None):
    return SimpleNamespace(candidate_external_id=name, county_fips=county, votes=votes, pct_reporting=pct, reporting_basis=basis)


def snap(name, votes, pct, basis, county=None):
    return SimpleNamespace(candidate=SimpleNamespace(name=name), votes=votes, pct_reporting=pct, reporting_basis=basis, county_fips=county)


LEAD = [("A", 700), ("B", 300)]


def test_a_lead_that_clinches_on_precincts_does_not_clinch_on_counties():
    for basis, expected in (("precincts", True), ("expected_vote", True), ("unknown", True), (None, True), ("counties_reporting", False)):
        assert rcs.clinched_from_records([rec(n, v, 0.9, basis) for n, v in LEAD]) is expected, basis
        assert rcs.clinched_from_snapshots([snap(n, v, 0.9, basis) for n, v in LEAD]) is expected, basis


def test_the_leader_and_top_n_helpers_ignore_a_counties_basis_even_when_a_corrected_figure_is_passed():
    rows = [snap(n, v, 0.9, "counties_reporting") for n, v in LEAD]
    assert rcs.clinched_leader_from_snapshots(rows, require_majority=False, pct_reporting=0.99) is None
    assert rcs.clinched_advancers_from_snapshots(rows, 1, pct_reporting=0.99) == []
    assert rcs.is_top_n_clinched_from_snapshots(rows, 1, pct_reporting=0.99) is False
    good = [snap(n, v, 0.9, "precincts") for n, v in LEAD]
    assert rcs.clinched_leader_from_snapshots(good, require_majority=False, pct_reporting=0.99).name == "A"             # unchanged for a precinct basis, including the override


def test_county_rows_on_that_basis_do_not_block_a_precinct_based_statewide_row():
    mixed = [rec("A", 700, 0.9, "precincts"), rec("B", 300, 0.9, "precincts"), rec("A", 5, 1.0, "counties_reporting", county="37001")]
    assert rcs.clinched_from_records(mixed) is True                                                                   # only STATEWIDE rows decide the basis
