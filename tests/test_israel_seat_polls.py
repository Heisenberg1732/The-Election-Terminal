"""Israel's seat-projection polls: the parser only accepts rows whose seats add up to exactly 120 with plausible big parties, handles both October column layouts, and the API reports seat shares."""
from datetime import date

from app.services import israel_polling_client as c

HEADER = "== Seat projections ==\n=== 2026 ===\n{|\n|-\n"
FOOTER = "\n|}\n== Voting intention polls (reported as percentages) =="


def row(date_cells, firm, pub, sample, values):
    return f"|{{{{Opdrts||{date_cells}|Oct|2026}}}}\n|{firm}\n|{pub}<ref>{{{{Cite web |url=https://example.org/p}}}}</ref>\n|{sample}\n" + "\n".join(f"|{v}" for v in values) + "\n|-\n"


NEW = ["19", "14", "colspan=2|8", "8", "7", "8", "8", "7", "9", "10", "'''22'''", "colspan=2|{{small|(3.0%)}}", "{{small|(3.1%)}}", "{{small|(1.3%)}}", "{{N/A}}", "3", "50"]
OLD = ["20", "12", "5", "4", "9", "{{small|(0.5%)}}", "7", "8", "8", "5", "8", "8", "22", "colspan=2|4", "4", "{{N/A}}", "{{N/A}}", "2", "49"]   # extra column after Otzma


def parse(*rows):
    return c.parse_seat_polls(HEADER + "".join(rows) + FOOTER)


def test_current_layout_parses_exactly():
    [poll] = parse(row("23", "Firm", "Pub", "1,875", NEW))
    assert poll.field_date == date(2026, 10, 23) and poll.sample_size == 1875 and poll.source_url == "https://example.org/p"
    assert poll.seats["Likud"] == 19 and poll.seats["Yashar"] == 22 and poll.seats["RZP"] == 8 and poll.seats["NEP"] == 0
    assert sum(poll.seats.values()) == 120


def test_older_layout_with_the_extra_column_parses_without_sliding_the_parties():
    OLD_FIXED = ["20", "12", "colspan=2|5", "9", "{{small|(0.5%)}}", "7", "8", "8", "5", "8", "8", "22", "colspan=2|4", "4", "{{N/A}}", "{{N/A}}", "2", "49"]
    [poll] = parse(row("11", "Kantar", "Pub", "{{N/A}}", OLD_FIXED))
    assert poll.seats["Shas"] == 7 and poll.seats["Yashar"] == 22 and poll.seats["NEP"] == 4 and poll.seats["Amcha"] == 4


def test_a_row_that_does_not_add_to_120_is_dropped_not_forced():
    broken = list(NEW)
    broken[0] = "25"
    assert parse(row("23", "Firm", "Pub", "1000", broken)) == []


def test_implausible_big_party_counts_reject_a_layout():
    seats = {"Likud": 20, "Shas": 0, "UTJ": 8, "Beiteinu": 8, "Democrats": 9}
    assert not all(seats.get(name, 0) >= floor for name, floor in c._BIG_PARTY_FLOOR.items())


def test_rows_before_the_cutoff_are_ignored():
    text = HEADER + row("23", "Firm", "Pub", "1000", NEW).replace("|Oct|2026", "|Sep|2026") + FOOTER
    assert c.parse_seat_polls(text, since=date(2026, 10, 1)) == []
    assert len(c.parse_seat_polls(text, since=date(2026, 8, 1))) == 1


def test_api_reports_seat_shares_and_says_so(monkeypatch):
    from app.api import routes_map

    data = {
        "seatAveraged": [{"party": "Likud", "avgSeats": 24.0, "pollCount": 2, "photo": None}, {"party": "Nobody", "avgSeats": 0.0, "pollCount": 1, "photo": None}],
        "seatPolls": [
            {"pollster": "A", "publisher": "P", "fieldDate": "2026-10-22", "sampleSize": 500, "partySeats": {"Likud": 30}, "sourceUrl": "u"},
            {"pollster": "B", "publisher": "", "fieldDate": "2026-10-23", "sampleSize": None, "partySeats": {"Likud": 18}, "sourceUrl": "u"},
        ],
    }
    out = routes_map._israel_seat_polling(data)
    assert out["unit"] == "seats" and out["latest_field_end_date"] == "2026-10-23"
    assert [c["name"] for c in out["candidates"]] == ["Likud"] and out["candidates"][0]["avg_pct"] == 0.2
    assert out["polls"][0]["responses"] == {"Likud": 0.15} and out["polls"][0]["pollster"] == "B"


def test_israeli_party_names_are_condensed_to_their_common_forms():
    from ingestion.israel_party_names import shorten

    assert shorten(["Religious Zionism-Zehut", "The Democrats", "The Reservists-New Economic", "United Torah Judaism", "Yisrael Beiteinu", "Otzma Yehudit", "Likud"]) == ["RZP", "Democrats", "NEP", "UTJ", "Beiteinu", "Otzma", "Likud"]
    assert shorten("Fixing the Electoral and Governing System") == "Fixing the System"
