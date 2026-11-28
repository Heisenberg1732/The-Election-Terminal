"""Placing Israeli localities in districts by their geography, and building district standings from per-locality votes."""
import shapely.geometry as sg

from app.services.israel_cec_client import LocalityResult
from ingestion import israel_locality_districts as geo

SQUARES = [("ISR-A", sg.box(0, 0, 1, 1)), ("ISR-B", sg.box(1, 0, 2, 1))]


def test_a_point_is_placed_in_the_polygon_that_contains_it():
    assert geo.district_for(0.5, 0.5, SQUARES) == "ISR-A"
    assert geo.district_for(1.5, 0.5, SQUARES) == "ISR-B"


def test_a_point_outside_every_polygon_is_not_moved_into_the_nearest_district():
    assert geo.district_for(2.03, 0.5, SQUARES) is None               # just off the boundary: unassigned, not guessed
    assert geo.district_for(5.0, 5.0, SQUARES) is None
    assert geo.district_for(2.03, 0.5, SQUARES, near=0.1) == "ISR-B"   # a reviewed caller can still opt in explicitly


def test_names_match_without_quotes_hyphens_or_a_parenthetical_and_ambiguous_names_are_dropped():
    assert geo.normalise("באר-שבע") == geo.normalise("באר שבע")
    assert geo.normalise("תל אביב - יפו (עיר)") == geo.normalise("תל אביב יפו")
    rows = [("עין גדי", 0.5, 0.5), ("עין גדי", 1.5, 0.5), ("אילת", 1.2, 0.5)]
    table = geo.build_table(rows, SQUARES)
    assert "עין גדי".replace(" ", "") not in table                    # the same name in two districts: ambiguous, dropped
    assert table[geo.normalise("אילת")] == "ISR-B"


def loc(name, code, votes):
    return LocalityResult(name=name, code=code, eligible_voters=1000, votes_cast=sum(votes.values()), disqualified=0, valid_votes=sum(votes.values()), votes_by_letters=votes)


def test_district_votes_by_name_fallback_are_reported_as_such():
    table = {geo.normalise("עיר א"): "ISR-A", geo.normalise("עיר ב"): "ISR-B"}
    letters = {"מחל": "Likud", "פה": "Yashar"}
    localities = [loc("עיר א", 1, {"מחל": 60, "פה": 40}), loc("עיר ב", 2, {"מחל": 10, "פה": 90}), loc("עיר לא ידועה", 3, {"מחל": 5, "פה": 5}), loc("עיר א", 4, {"מחל": 5, "xyz": 7})]
    placed = geo.aggregate_by_district(localities, letters, None, table)
    assert placed["districts"] == {"ISR-A": {"Likud": 65, "Yashar": 40}, "ISR-B": {"Likud": 10, "Yashar": 90}}
    assert placed["buckets"]["assignedByNameFallback"] == 205 and placed["buckets"]["unmappedLocality"] == 10 and placed["buckets"]["unresolvedParty"] == 7
    assert placed["total"] == 222 == sum(placed["buckets"].values())           # every vote read lands in exactly one bucket


CODES = {"1": {"shapeId": "ISR-A", "reason": None}, "2": {"shapeId": "ISR-B", "reason": None}, "7": {"shapeId": None, "reason": "Judea and Samaria: outside the six displayed districts"}}


def test_the_join_is_by_locality_code_not_by_name():
    letters = {"מחל": "Likud", "פה": "Yashar"}
    # two different places share a name; the code decides, and a name the register never heard of cannot override a code
    localities = [loc("עין גדי", 1, {"מחל": 30, "פה": 10}), loc("עין גדי", 2, {"מחל": 5, "פה": 25})]
    placed = geo.aggregate_by_district(localities, letters, CODES, {geo.normalise("עין גדי"): "ISR-WRONG"})
    assert placed["districts"] == {"ISR-A": {"Likud": 30, "Yashar": 10}, "ISR-B": {"Likud": 5, "Yashar": 25}}
    assert placed["buckets"]["assignedByNameFallback"] == 0
    assert placed["localitiesReporting"] == {"ISR-A": 1, "ISR-B": 1}


def test_outside_footprint_special_and_unresolved_votes_are_separate_buckets_that_add_up():
    letters = {"מחל": "Likud", "פה": "Yashar"}
    localities = [
        loc("עיר א", 1, {"מחל": 10, "פה": 5, "xyz": 3}),                       # 3 votes for an unknown list letter
        loc("התנחלות", 7, {"מחל": 20, "xyz": 4}),                              # outside the six districts; 4 votes also have an unknown letter
        loc("מעטפות חיצוניות", 0, {"מחל": 40, "פה": 60}),                       # the double-envelope ballots
        loc("קוד לא ידוע", 999, {"מחל": 6}),
    ]
    localities[2] = LocalityResult(name="מעטפות חיצוניות", code=0, eligible_voters=0, votes_cast=100, disqualified=0, valid_votes=100, votes_by_letters={"מחל": 40, "פה": 60})
    placed = geo.aggregate_by_district(localities, letters, CODES, {})
    b = placed["buckets"]
    assert placed["districts"] == {"ISR-A": {"Likud": 10, "Yashar": 5}}
    assert b["assigned"] == 15 and b["special"] == 100 and b["outsideFootprint"] == 20 and b["unmappedLocality"] == 6 and b["unresolvedParty"] == 7
    assert placed["total"] == sum(b.values()) == 148                            # every vote read, once
    assert placed["diagnostics"]["partyUnresolvedVotes"] == 7 and placed["diagnostics"]["geographyUnresolvedVotes"] == 130   # separate diagnostics may overlap the buckets
