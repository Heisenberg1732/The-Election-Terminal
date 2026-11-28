"""Stage 4 of CODEBASE_AUDIT.md (A05): the foreign-key triage is read-only and classifies each violation; nothing is deleted or invented. Uses a synthetic database."""
import sqlite3
from pathlib import Path

import pytest

from ingestion import db_integrity_report as report

SCHEMA = """
create table counties (fips varchar(12) primary key);
create table alaska_house_districts (district_number integer primary key);
create table races (id integer primary key);
create table candidates (id integer primary key);
create table polls (id integer primary key);
create table offices (id integer primary key);
create table result_snapshots (id integer primary key, race_id integer, county_fips varchar(12) references counties(fips), candidate_id integer references candidates(id));
create table margin_scenario_county_detail (office_id integer references offices(id), county_fips varchar(12) references counties(fips), primary key (office_id, county_fips));
create table poll_responses (id integer primary key, poll_id integer references polls(id), candidate_id integer references candidates(id), pct float);
create table fec_candidate_mappings (candidate_id integer primary key references candidates(id), fec_candidate_id text);
"""


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "t.db"
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.executescript("""
        insert into counties values ('24001');
        insert into alaska_house_districts values (1), (2), (40);
        insert into candidates values (1), (2);
        insert into polls values (1);
        insert into offices values (1);
        -- fine rows
        insert into result_snapshots values (1, 1, '24001', 1);
        -- Alaska district keys (by design) and the federal-only carve-out key
        insert into result_snapshots values (2, 1, '01', 1), (3, 1, '40', 1), (4, 1, '99', 1);
        insert into margin_scenario_county_detail values (1, '02');
        -- a county key that exists nowhere: must stay unclassified
        insert into result_snapshots values (5, 1, '99999', 1);
        -- polls / candidates that were deleted
        insert into poll_responses values (1, 1, 1, 0.5), (2, 7, 1, 0.4), (3, 1, 8, 0.3), (4, 7, 8, 0.2);
        insert into fec_candidate_mappings values (9, 'X');
    """)
    db.commit()
    db.close()
    return path


def test_violations_are_classified_by_cause(database):
    db = report.connect_read_only(database)
    result = report.classify(db)
    assert result["total"] == 10
    assert result["by_class"]["alaska_district_key"] == 4          # '01', '40', '99' in snapshots + '02' in the margin table
    assert result["by_class"]["unclassified"] == 1                 # '99999' is never assumed benign
    assert result["by_class"]["orphan_poll_response"] == 4          # one per missing parent: rows 2 and 3 miss one, row 4 misses both
    assert result["by_class"]["orphan_fec_mapping"] == 1
    summary = report.orphan_poll_summary(db)
    assert summary["missing_poll_ids"] == [7] and summary["missing_candidate_ids"] == [8]
    db.close()


def test_report_is_strictly_read_only(database):
    before = Path(database).read_bytes()
    db = report.connect_read_only(database)
    report.classify(db)
    with pytest.raises(sqlite3.OperationalError):
        db.execute("delete from poll_responses")                   # the connection itself refuses writes
    db.close()
    assert Path(database).read_bytes() == before


def test_cli_prints_a_summary(database, capsys):
    report.main(database)
    out = capsys.readouterr().out
    assert "foreign-key violations: 10" in out and "alaska_district_key: 4" in out and "orphan_poll_response: 4" in out
