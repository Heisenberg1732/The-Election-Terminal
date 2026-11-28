"""Stage B of the 2026 all-states results plan: normalized batches, staging validation, authority rules, crosswalks, single-flight/cache and the raw archive.
All fixtures are small SYNTHETIC payloads built here (no real election numbers); they exercise the plan's mandatory safety scenarios."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest

from app.services.results_batch import (
    BatchRow, NormalizedBatch, child_sum, choose_revision, detect_test_markers, match_batch, merge_authorities, validate_batch,
)
from app.services.source_fetch import CycleCache, DisallowedSource, RawArchive, SingleFlight, SourcePolicy
from app.services.unit_crosswalk import Crosswalk, CrosswalkError, MapUnit, SourceUnit

GENERAL = date(2026, 11, 3)
T0 = datetime(2026, 11, 3, 23, 0, tzinfo=timezone.utc)


def batch(rows=None, **overrides):
    base = dict(authority="MN SOS", source_url="https://electionresults.sos.mn.gov/x", source_election_id="999", election_date=GENERAL, stage="general", environment="live",
                retrieved_utc=T0, response_sha256="ab" * 32, parser_version="1", rows=rows if rows is not None else [row()])
    base.update(overrides)
    return NormalizedBatch(**base)


def row(**kw):
    base = dict(contest_id="senate", choice_id="a", unit_type="statewide", unit_id=None, votes=100)
    base.update(kw)
    return BatchRow(**base)


def check(b, **kw):
    return validate_batch(b, expected_date=GENERAL, expected_stage="general", **kw)


# ---- test feeds and wrong elections -------------------------------------------------------------------------------------------------------------------------
def test_a_plausible_looking_test_feed_is_rejected_by_title_flag_or_environment():
    by_title = batch(titles=["2026 General Election - TEST RESULTS"])
    by_flag = batch(flags={"isTest": True})
    by_env = batch(environment="test")
    for b in (by_title, by_flag, by_env):
        result = check(b)
        assert not result.ok and any("test" in e.lower() for e in result.errors), result.errors
    assert detect_test_markers(batch(titles=["Statewide Results"], flags={"isTest": False})) == []        # an explicit false flag and a normal title are fine
    assert check(batch(titles=["Statewide Results"])).ok


def test_an_unverified_environment_cannot_publish_until_confirmed_live():
    assert not check(batch(environment="unverified")).ok
    assert check(batch(environment="live")).ok


def test_wrong_date_stage_or_reused_election_id_is_rejected():
    assert not check(batch(election_date=date(2026, 8, 11))).ok                                         # an August primary payload under a November expectation
    assert not check(batch(stage="primary")).ok
    assert not check(batch(source_election_id="200"), expected_election_id="999").ok
    assert check(batch(), expected_election_id="999").ok


# ---- unknown vs zero, scales, duplicates ----------------------------------------------------------------------------------------------------------------------
def test_unknown_is_not_zero_and_negative_or_non_integer_votes_are_rejected():
    assert check(batch([row(votes=None), row(choice_id="b", votes=0)])).ok                            # None (unknown) and an explicit published 0 are both valid and distinct
    assert not check(batch([row(votes=-1)])).ok
    assert not check(batch([row(votes=3.5)])).ok
    assert not check(batch([row(votes=True)])).ok
    assert batch([row(votes=None)]).rows[0].votes is None


def test_percent_scales_must_be_declared_and_values_must_fit_them():
    assert check(batch([row(pct=55.5, reporting=100.0)], pct_scale="percent")).ok
    assert not check(batch([row(pct=55.5)], pct_scale="fraction")).ok                                  # a percent figure read as a fraction would be 5550%
    assert not check(batch([row(reporting=1.5)], pct_scale="fraction")).ok
    assert not check(batch([row(pct=0.5)], pct_scale="guess")).ok
    assert check(batch([row(reporting=None)])).ok                                                       # unknown reporting stays unknown


def test_duplicate_rows_and_leading_zero_ids():
    assert not check(batch([row(), row()])).ok
    assert not check(batch([row(unit_type="county", unit_id=1)])).ok                                    # an integer id lost its leading zero
    assert check(batch([row(unit_type="county", unit_id="01")])).ok


def test_an_empty_source_is_a_warning_not_a_zero_result():
    result = check(batch([]))
    assert result.ok and any("empty" in w for w in result.warnings)


# ---- overlapping scopes ---------------------------------------------------------------------------------------------------------------------------------
def test_voting_method_subtotals_are_checked_against_their_total_but_never_added_to_it():
    rows = [row(unit_type="county", unit_id="001", votes=100), row(unit_type="county", unit_id="001", votes=60, voting_method="mail", scope="subtotal"),
            row(unit_type="county", unit_id="001", votes=30, voting_method="early", scope="subtotal")]
    result = check(batch(rows))
    assert result.ok and any("subtotals (90)" in w for w in result.warnings)                            # 60 + 30 != 100: reconciliation warning only
    assert child_sum(rows, "senate", "a", "county") == 100                                             # subtotals are excluded from the child sum


def test_a_parent_total_is_never_added_to_its_children():
    rows = [row(votes=300), row(unit_type="county", unit_id="001", votes=100), row(unit_type="county", unit_id="003", votes=200)]
    assert child_sum(rows, "senate", "a", "county") == 300
    rows.append(row(unit_type="county", unit_id="005", votes=None))
    assert child_sum(rows, "senate", "a", "county") is None                                            # a partial sum is not a total
    assert child_sum(rows, "senate", "a", "town") is None


def test_authorities_fill_disjoint_units_and_never_sum_overlaps():
    state = batch([row(votes=500), row(unit_type="county", unit_id="001", votes=100)], authority="State", priority=10)
    county = batch([row(unit_type="county", unit_id="001", votes=105), row(unit_type="county", unit_id="003", votes=200)], authority="County 003 clerk", priority=50)
    report = merge_authorities([county, state])
    chosen = {k: (r.votes, a) for k, (r, a) in report.chosen.items()}
    assert chosen[("senate", "a", "county", "001", "all", None, "total")] == (100, "State")           # higher authority wins; 100 + 105 is never produced
    assert chosen[("senate", "a", "county", "003", "all", None, "total")] == (200, "County 003 clerk")    # a disjoint unit the state feed lacked is filled
    assert chosen[("senate", "a", "statewide", None, "all", None, "total")][0] == 500                 # the statewide total is untouched by county detail
    assert len(report.overlaps) == 1 and report.overlaps[0]["differ"] is True


# ---- revisions and corrections ------------------------------------------------------------------------------------------------------------------------------
def test_revision_policy_accepts_corrections_rejects_stale_and_never_takes_the_maximum():
    early, late = T0, T0 + timedelta(minutes=5)
    assert choose_revision(100, early, 120, late).accept
    down = choose_revision(120, early, 100, late)
    assert down.accept and down.correction                                                              # a validated official downward correction
    stale = choose_revision(120, late, 130, early)
    assert not stale.accept and "older" in stale.reason                                                  # known-older revision cannot overwrite, even with more votes
    assert not choose_revision(120, None, 120, None).accept                                              # identical: no duplicate write
    assert not choose_revision(120, early, None, late).accept                                            # absence of a value never erases the old one
    assert choose_revision(None, None, 5, None).accept
    assert choose_revision(120, None, 100, None).accept                                                  # no timestamps: order unknown, the correction is still taken (not max(120, 100))


def test_identical_polls_have_identical_content_hashes_and_real_changes_do_not():
    a = batch([row(votes=1), row(choice_id="b", votes=2)])
    b = batch([row(choice_id="b", votes=2), row(votes=1)], retrieved_utc=T0 + timedelta(minutes=1), response_sha256="cd" * 32)
    assert a.content_hash() == b.content_hash()                                                         # row order and fetch time do not matter
    assert a.content_hash() != batch([row(votes=1), row(choice_id="b", votes=3)]).content_hash()


# ---- unmatched contests/choices ------------------------------------------------------------------------------------------------------------------------------
def test_unmatched_contests_and_choices_are_reported_not_dropped_or_guessed():
    b = batch([row(), row(choice_id="zz"), row(contest_id="mystery")])
    out = match_batch(b, {"senate": {"a": "cand-1", "b": "cand-2"}})
    assert [r.choice_id for r in out["matched"]] == ["a"]
    assert out["unmatched_contests"] == ["mystery"] and out["unmatched_choices"] == [("senate", "zz")]


# ---- crosswalks ----------------------------------------------------------------------------------------------------------------------------------------
def unit(**kw):
    base = dict(authority="CT SOTS", election_id="1", unit_type="town", parent="09003", source_unit_id="001", boundary_vintage="2020")
    base.update(kw)
    return SourceUnit(**base)


def test_crosswalk_resolves_exactly_and_never_by_name():
    cw = Crosswalk("v1")
    cw.add(unit(), MapUnit("town", "0900301080"), source_label="Avon")
    assert cw.resolve(unit()) == MapUnit("town", "0900301080")
    assert cw.resolve(unit(source_unit_id="1")) is None                                                  # "1" is not "001"
    assert cw.resolve(unit(parent="09005")) is None                                                      # same id under another parent is another unit
    assert cw.resolve(unit(boundary_vintage="2010")) is None
    suggestions = Crosswalk.suggest("Avon Town", {"0900301080": "Avon", "0900301081": "Avondale"})
    assert suggestions[0][0] == "0900301080"                                                              # review aid only
    with pytest.raises(CrosswalkError):
        cw.add(unit(source_unit_id=1), MapUnit("town", "x"))                                              # an integer id
    with pytest.raises(CrosswalkError):
        cw.add(unit(), MapUnit("town", "0900301099"))                                                     # a conflicting second mapping


def test_new_england_namesakes_stay_distinct_by_parent():
    cw = Crosswalk("v1")
    cw.add(unit(parent="50001", source_unit_id="a"), MapUnit("town", "5000100001"), source_label="Newport town")
    cw.add(unit(parent="50019", source_unit_id="a"), MapUnit("town", "5001900001"), source_label="Newport city")
    assert cw.resolve(unit(parent="50001", source_unit_id="a")).key != cw.resolve(unit(parent="50019", source_unit_id="a")).key


def test_dc_citywide_total_cannot_be_mapped_to_ward_1_by_the_shared_11001_string():
    cw = Crosswalk("v1")
    with pytest.raises(CrosswalkError):
        cw.add(unit(authority="DCBOE", unit_type="citywide", parent=None, source_unit_id="DC"), MapUnit("ward", "11001"), source_label="District of Columbia")
    with pytest.raises(CrosswalkError):
        cw.add(unit(authority="DCBOE", unit_type="ward", parent=None, source_unit_id="1"), MapUnit("county", "11001"), source_label="Ward 1")
    with pytest.raises(CrosswalkError):
        cw.add(unit(authority="DCBOE", unit_type="ward", parent=None, source_unit_id="4"), MapUnit("ward", "11001"), source_label="Ward 4")
    cw.add(unit(authority="DCBOE", unit_type="ward", parent=None, source_unit_id="1"), MapUnit("ward", "11001"), source_label="Ward 1")        # the genuine Ward 1
    cw.add(unit(authority="DCBOE", unit_type="citywide", parent=None, source_unit_id="DC"), MapUnit("county", "11001"), source_label="District of Columbia")


def test_alaska_districts_are_retained_without_a_borough_unless_officially_nested():
    cw = Crosswalk("v1")
    with pytest.raises(CrosswalkError):
        cw.add(unit(unit_type="alaska_district", source_unit_id="HD-9"), MapUnit("retained_official_unit", "02090"))                    # no invented allocation
    cw.add(unit(unit_type="alaska_district", source_unit_id="HD-9"), MapUnit("retained_official_unit", None, note="spans two boroughs; district totals only"))
    assert cw.resolve(unit(unit_type="alaska_district", source_unit_id="HD-9")).key is None


def test_crosswalk_coverage_reports_missing_unmapped_and_unexpected_units():
    cw = Crosswalk("v1")
    cw.add(unit(source_unit_id="001"), MapUnit("county", "01001"))
    cw.add(unit(source_unit_id="002"), MapUnit("county", "01003"))
    cw.add(unit(source_unit_id="009"), MapUnit("county", "99999"))
    seen = [unit(source_unit_id=i) for i in ("001", "002", "009", "777")]
    report = cw.coverage("CT SOTS", "1", ["01001", "01003", "01005"], seen)
    assert report == {"missing_map_keys": ["01005"], "unmapped_source_units": ["777"], "unexpected_map_keys": ["99999"]}


# ---- source policy, single flight, cache, archive ---------------------------------------------------------------------------------------------------------------------
def test_only_reviewed_https_hosts_and_redirect_hops_are_allowed():
    policy = SourcePolicy(["electionresults.sos.mn.gov"])
    assert policy.check("https://electionresults.sos.mn.gov/Results/x.csv")
    for bad in ("http://electionresults.sos.mn.gov/x", "https://evil.example.com/x", "https://user:pw@electionresults.sos.mn.gov/x", "ftp://electionresults.sos.mn.gov/x"):
        with pytest.raises(DisallowedSource):
            policy.check(bad)
    with pytest.raises(DisallowedSource):
        policy.check_redirect_chain(["https://electionresults.sos.mn.gov/a", "https://cdn.evil.example.com/b"])


async def test_single_flight_shares_one_download_among_concurrent_callers_and_frees_after_failure():
    flight = SingleFlight()
    started = []

    async def download():
        started.append(1)
        await asyncio.sleep(0.05)
        return "payload"

    results = await asyncio.gather(*[flight.run("mn-general", download) for _ in range(20)])
    assert results == ["payload"] * 20 and flight.calls == 1 and len(started) == 1

    async def fail():
        raise RuntimeError("source down")

    with pytest.raises(RuntimeError):
        await flight.run("bad", fail)
    assert await flight.run("bad", download) == "payload"                                               # the failed slot was freed; a retry works


async def test_cycle_cache_fetches_once_per_generation_and_is_bounded():
    cache = CycleCache(max_entries=3)
    fetched = []

    async def fetch(tag):
        fetched.append(tag)
        return tag

    for _ in range(5):                                                                                   # five House races served from ONE statewide file
        assert await cache.get("mn-statewide", "g1", lambda: fetch("g1")) == "g1"
    assert fetched == ["g1"]
    assert await cache.get("mn-statewide", "g2", lambda: fetch("g2")) == "g2"                           # the source changed: revalidated, not served stale
    assert fetched == ["g1", "g2"]
    for n in range(10):
        await cache.get(f"k{n}", "g", lambda n=n: fetch(n))
    assert len(cache) <= 3


def test_raw_archive_stores_replays_verifies_and_prunes(tmp_path):
    archive = RawArchive(tmp_path, max_files_per_source=3, max_bytes_per_file=1000)
    paths = [archive.save("MN SOS", "999", f"payload-{n}".encode(), source_url="https://electionresults.sos.mn.gov/x", retrieved_utc=T0 + timedelta(seconds=n)) for n in range(5)]
    payload, meta = RawArchive.replay(paths[-1])
    assert payload == b"payload-4" and meta["source_url"].startswith("https://") and len(meta["sha256"]) == 64
    assert len(list(paths[0].parent.glob("*.bin"))) == 3 and not paths[0].exists()                      # bounded retention
    paths[-1].write_bytes(b"tampered")
    with pytest.raises(ValueError, match="no longer matches"):
        RawArchive.replay(paths[-1])
    with pytest.raises(ValueError):
        archive.save("MN SOS", "999", b"x" * 2000, source_url="https://electionresults.sos.mn.gov/x")
