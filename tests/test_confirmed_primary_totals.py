"""The 16 contest-wide primary totals that official sources confirm (improvements.txt, "2026 U.S. PRIMARY VOTE COUNT GAPS"): they are loaded from ingestion/primary_results.csv with the official page they come from,
and nothing else is filled in for the other races without positive counts."""
import csv
from pathlib import Path

CSV = Path(__file__).resolve().parent.parent / "ingestion" / "primary_results.csv"

CONFIRMED = {
    ("MN", "SECRETARY_OF_STATE", "Steve Simon"): 615129, ("MN", "ATTORNEY_GENERAL", "Ron Schutz"): 369353, ("MN", "HOUSE", "Kelly Morrison"): 86217,
    ("MN", "HOUSE", "Doug Chapin"): 48394, ("MN", "HOUSE", "Michelle Fischbach"): 69436, ("HI", "HOUSE", "Adriel Lam"): 18530, ("HI", "HOUSE", "Brenton Awa"): 26290,
    ("NJ", "HOUSE", "Donald Norcross"): 66059, ("NJ", "HOUSE", "Damon Galdo"): 16265, ("MD", "ATTORNEY_GENERAL", "Anthony Brown"): 568685,
    ("MD", "HOUSE", "George McDermott"): 1923, ("MD", "HOUSE", "Scott Collier"): 5749, ("NE", "ATTORNEY_GENERAL", "Mike Hilgers"): 161220,
    ("NE", "ATTORNEY_GENERAL", "Jocelyn Brasher"): 111939, ("RI", "LIEUTENANT_GOVERNOR", "John Loughlin"): 21161, ("RI", "STATE_LEG_LOWER", "Christopher Blazejewski"): 2343,
}


def _rows():
    with open(CSV, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_each_confirmed_total_is_in_the_results_csv_with_its_official_source():
    rows = {(r["state_abbr"], r["office_type"], r["candidate_name"]): r for r in _rows() if r["votes"]}
    for key, votes in CONFIRMED.items():
        row = rows.get(key)
        assert row is not None, key
        assert int(row["votes"]) == votes
        assert row["source_url"].startswith("https://") and row["is_final"] == "true"
        assert not row["vote_pct"]                                   # no share is invented: the source's percentages include undervotes


def test_the_snapshots_carry_the_voting_day_not_the_day_the_totals_were_found():
    for row in _rows():
        if (row["state_abbr"], row["office_type"], row["candidate_name"]) in CONFIRMED and row["votes"]:
            assert row["timestamp"].startswith(row["election_date"])
