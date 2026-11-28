"""A hand-saved CEC per-locality / per-station CSV stands in for the unreachable live feed: list letters are named from the Wikipedia symbols table, stations are summed per locality, bad rows are
rejected, and the localities then place by geography into district standings."""
import pytest

from app.services import israel_cec_client as cec
from ingestion import israel_cec_import as imp
from ingestion import israel_locality_districts as geo

WIKI = """=== Submitted parties ===
{| class="wikitable"
|-
| style="background:#00f;"|
| [[Likud]]
| style="text-align:center;"|{{Script/Hebrew|מחל}}
|-
| style="background:#c00;"|
| [[Yashar (political party)|Yashar]]
| style="text-align:center;"|{{Script/Hebrew|דרך}}
|}
=== Next section ===
"""

HEADER = "שם ישוב,סמל ישוב,קלפי,בזב,מצביעים,פסולים,כשרים,מחל,דרך\n"


def write(tmp_path, body, header=HEADER):
    (tmp_path / "results.csv").write_text(header + body, encoding="utf-8")
    return tmp_path


def test_symbols_are_read_from_the_wikipedia_table():
    assert imp.parse_list_symbols(WIKI) == {"מחל": "Likud", "דרך": "Yashar"}


def test_stations_are_summed_per_locality_and_lists_are_named(tmp_path):
    folder = write(tmp_path, "עיר א,1,1,500,300,10,290,200,90\nעיר א,1,2,400,250,5,245,100,145\nעיר ב,2,1,300,200,0,200,50,150\n")
    summary = imp.load_manual_summary(WIKI, folder)
    assert summary.localities_reporting == 2 and summary.valid_votes == 735 and summary.eligible_voters == 1200
    assert summary.votes_by_party_name == {"Likud": 350, "Yashar": 385}
    first = next(loc for loc in summary.localities if loc.code == 1)
    assert first.votes_by_letters == {"מחל": 300, "דרך": 235}


def test_a_locality_file_without_stations_passes_through(tmp_path):
    folder = write(tmp_path, "עיר א,1,500,300,10,290,200,90\n", header="שם ישוב,סמל ישוב,בזב,מצביעים,פסולים,כשרים,מחל,דרך\n")
    assert imp.load_manual_summary(WIKI, folder).votes_by_party_name == {"Likud": 200, "Yashar": 90}


def test_a_row_that_does_not_add_up_is_rejected_not_published(tmp_path):
    folder = write(tmp_path, "עיר א,1,1,500,300,50,290,200,90\n")                      # valid 290 + invalid 50 > 300 cast
    with pytest.raises(cec.CecSchemaError):
        imp.load_manual_summary(WIKI, folder)


def test_no_file_means_no_summary(tmp_path):
    assert imp.load_manual_summary(WIKI, tmp_path) is None


def test_the_imported_localities_become_district_standings_by_geography(tmp_path):
    folder = write(tmp_path, "עיר א,1,1,500,300,10,290,200,90\nעיר ב,2,1,300,200,0,200,50,150\n")
    summary = imp.load_manual_summary(WIKI, folder)
    table = {geo.normalise("עיר א"): "ISR-A", geo.normalise("עיר ב"): "ISR-B"}
    placed = geo.aggregate_by_district(summary.localities, dict(summary.party_letters), None, table)
    assert placed["districts"] == {"ISR-A": {"Likud": 200, "Yashar": 90}, "ISR-B": {"Likud": 50, "Yashar": 150}}


# ---- hardening (improvements.txt Stage C) ------------------------------------------------------------------------------------------------------------------------
def test_a_repeated_station_rejects_the_file(tmp_path):
    folder = write(tmp_path, "עיר א,1,41.1,500,300,10,290,200,90\nעיר א,1,41.1,500,300,10,290,200,90\n")
    with pytest.raises(cec.CecSchemaError, match="appears twice"):
        imp.load_manual_summary(WIKI, folder)


def test_decimal_station_labels_are_distinct_identifiers(tmp_path):
    folder = write(tmp_path, "עיר א,1,41.1,500,300,10,290,200,90\nעיר א,1,41.10,400,250,5,245,100,145\n")
    assert imp.load_manual_summary(WIKI, folder).valid_votes == 535                     # "41.1" and "41.10" are two stations, not one number


def test_a_locality_total_mixed_in_with_its_stations_is_rejected(tmp_path):
    folder = write(tmp_path, "עיר א,1,1,500,300,10,290,200,90\nעיר א,1,,900,550,15,535,300,235\n")
    with pytest.raises(cec.CecSchemaError, match="no station id"):
        imp.load_manual_summary(WIKI, folder)


def test_a_fractional_count_is_an_error_not_truncated(tmp_path):
    folder = write(tmp_path, "עיר א,1,1,500,300,10,290,200.7,89\n")
    with pytest.raises(cec.CecSchemaError, match="whole number"):
        imp.load_manual_summary(WIKI, folder)


def test_a_saved_web_page_is_not_mistaken_for_the_csv(tmp_path):
    (tmp_path / "results.csv").write_text("<!DOCTYPE html><html><body>Access denied</body></html>", encoding="utf-8")
    with pytest.raises(cec.CecSchemaError, match="not a CSV"):
        imp.load_manual_summary(WIKI, tmp_path)


def manifest(tmp_path, files):
    import json

    (tmp_path / "manifest.json").write_text(json.dumps({"files": files}), encoding="utf-8")


def test_the_manifest_picks_the_snapshot_by_its_as_of_time_not_by_file_time(tmp_path):
    import os

    older = "עיר א,1,1,500,300,10,290,200,90\n"
    newer = "עיר א,1,1,500,400,10,390,250,140\n"
    (tmp_path / "later_count.csv").write_text(HEADER + newer, encoding="utf-8")
    (tmp_path / "earlier_count.csv").write_text(HEADER + older, encoding="utf-8")
    os.utime(tmp_path / "later_count.csv", (1, 1))                                      # the newer COUNT has the OLDER file time
    manifest(tmp_path, {"later_count.csv": {"election": 26, "asOf": "2026-10-28T01:00:00Z"}, "earlier_count.csv": {"election": 26, "asOf": "2026-10-28T00:00:00Z"}})
    summary = imp.load_manual_summary(WIKI, tmp_path)
    assert summary.valid_votes == 390 and summary.source_info["file"] == "later_count.csv" and summary.source_info["manifest"] is True


def test_a_file_for_another_election_or_with_a_wrong_hash_is_rejected(tmp_path):
    write(tmp_path, "עיר א,1,1,500,300,10,290,200,90\n")
    manifest(tmp_path, {"results.csv": {"election": 25, "asOf": "2022-11-02T00:00:00Z"}})
    with pytest.raises(cec.CecSchemaError, match="election 25"):
        imp.load_manual_summary(WIKI, tmp_path)
    manifest(tmp_path, {"results.csv": {"election": 26, "asOf": "2026-10-28T00:00:00Z", "sha256": "0" * 64}})
    with pytest.raises(cec.CecSchemaError, match="hash"):
        imp.load_manual_summary(WIKI, tmp_path)


def test_without_a_manifest_the_snapshot_is_marked_unverified(tmp_path):
    folder = write(tmp_path, "עיר א,1,1,500,300,10,290,200,90\n")
    assert imp.load_manual_summary(WIKI, folder).source_info["manifest"] is False


def test_last_good_geographic_returns_survive_a_source_outage_and_are_marked_stale():
    from ingestion.build_israel_election_results import carry_last_good_districts

    previous = {"districts": [{"id": "ISR-A", "votesByParty": {"Likud": 5}, "totalVotes": 5}], "districtCoverage": {"asOf": "2026-10-28T01:00:00Z", "assignedShare": 0.8}}
    kept = carry_last_good_districts({"districts": []}, previous)
    assert kept["districts"] == previous["districts"] and kept["districtCoverage"]["stale"] is True and kept["districtCoverage"]["staleSince"] == "2026-10-28T01:00:00Z"
    fresh = carry_last_good_districts({"districts": [{"id": "ISR-B", "votesByParty": {"Likud": 9}}]}, previous)
    assert fresh["districts"][0]["id"] == "ISR-B" and "stale" not in (fresh.get("districtCoverage") or {})       # a current snapshot is never replaced
    assert carry_last_good_districts({"districts": []}, {"districts": [{"id": "x", "votesByBloc": {"right_wing": 1}}]})["districts"] == []   # a legacy bloc snapshot is not carried as party returns
