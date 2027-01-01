"""The election calendar catalogue: civil dates stay civil, closing instants convert with the event date's own DST rules, assumed times are marked, bad ranges are refused."""
from datetime import date, time

import pytest

from app.services import election_calendar_service as svc


def test_civil_dates_are_parsed_without_any_timezone():
    assert svc._civil("2026-11-03") == "2026-11-03"
    assert svc._civil("March 15, 2026") == "2026-03-15"
    assert svc._civil("29 August 2026") == "2026-08-29"
    assert svc._civil("2026-13-40") is None and svc._civil("sometime in 2027") is None and svc._civil(None) is None


def test_poll_close_instants_use_the_event_dates_own_dst_rules():
    # Nov 3 2026: Eastern is on standard time (UTC-5); Oct 27 2026: still on daylight time (UTC-4).
    assert svc._instant(date(2026, 11, 3), time(19, 0), "America/New_York") == "2026-11-04T00:00:00Z"
    assert svc._instant(date(2026, 10, 27), time(19, 0), "America/New_York") == "2026-10-27T23:00:00Z"
    assert svc._instant(date(2026, 11, 3), time(18, 0), "America/Adak") == "2026-11-04T04:00:00Z"     # Alaska's Aleutians close on the next UTC day


def test_nonexistent_local_times_and_unknown_zones_are_exceptions_not_guesses():
    assert svc._instant(date(2026, 3, 8), time(2, 30), "America/New_York") is None                    # spring-forward gap
    assert svc._instant(date(2026, 3, 8), time(19, 0), "Mars/Olympus") is None


def test_month_view_refuses_out_of_range_input():
    with pytest.raises(ValueError):
        svc.month_view(None, 1999, 5)
    with pytest.raises(ValueError):
        svc.month_view(None, 2026, 13)


def test_duplicate_appearances_of_one_election_are_kept_once_and_the_sourced_close_wins():
    a = {"country": "Brazil", "date": "2026-10-04", "id": "a", "title": "Presidential Election, First Round", "closes": []}
    b = {"country": "Brazil", "date": "2026-10-04", "id": "b", "title": "Presidential Election, First Round", "closes": [{"utc": "2026-10-04T22:00:00Z"}]}
    other = {"country": "Brazil", "date": "2026-10-25", "id": "c", "title": "Runoff", "closes": []}
    out = svc._dedupe([a, b, other])
    assert len(out) == 2 and next(e for e in out if e["date"] == "2026-10-04")["closes"]


def test_catalogue_places_the_us_general_election_on_its_civil_date_with_split_closes():
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        view = svc.month_view(db, 2026, 11)
    finally:
        db.close()
    us = [e for e in view["events"] if e["country"] == "United States" and e["date"] == "2026-11-03"]
    assert us and len(us[0]["closes"]) > 50 and all(c["utc"].endswith("Z") for c in us[0]["closes"] if c["utc"])
    assert all(e["date"] for e in view["events"])                                                      # nothing undated is placed on a day


def test_verified_world_hours_include_regional_closes_and_victoria():
    events = [{"country": country, "date": day, "closes": []}
              for country, day in [("Bulgaria", "2026-11-01"),
                                   ("New Zealand", "2026-11-07"), ("Spain", "2026-11-29")]]
    by_country = {e["country"]: e for e in svc._apply_polling_verification(events, []) if e["date"].startswith("2026-11")}  # a country can have several elections
    assert by_country["Bulgaria"]["closes"][0]["utc"] == "2026-11-01T18:00:00Z"
    assert by_country["New Zealand"]["closes"][0]["utc"] == "2026-11-07T06:00:00Z"
    assert [c["utc"] for c in by_country["Spain"]["closes"]] == ["2026-11-29T19:00:00Z", "2026-11-29T20:00:00Z"]
    victoria = by_country["Victoria, Australia"]
    assert victoria["date"] == "2026-11-28" and victoria["iso3"] == "AUS"
    assert victoria["closes"][0]["utc"] == "2026-11-28T07:00:00Z"


def test_review_never_invents_unpublished_hours_or_confirms_a_placeholder_date():
    undated = []
    events = svc._apply_polling_verification([
        {"id": "ss", "country": "South Sudan", "date": "2026-12-22", "closes": []},
        {"id": "rs", "country": "Serbia", "date": "2026-12-25", "closes": []}], undated)
    assert next(e for e in events if e["country"] == "South Sudan")["closes"] == []
    assert not any(e["country"] == "Serbia" for e in events)
    assert len(undated) == 1 and undated[0]["date"] is None
    assert undated[0]["status"] == "date unconfirmed"


def test_us_confirmation_requires_matching_reviewed_clock_and_zone():
    event = {"country": "United States", "title": "U.S. General Election (51 states)",
             "date": "2026-11-03", "closes": [
                 {"stateAbbr": "AK", "sourceLocal": "20:00 America/Anchorage", "basis": "assumed", "note": "Results-release policy assumed, not the closing hour."},
                 {"stateAbbr": "AK", "sourceLocal": "19:00 America/Anchorage", "basis": "sourced"}]}
    out = svc._apply_polling_verification([event], [])[0]
    assert out["closes"][0]["basis"] == "confirmed"
    assert out["closes"][0]["utc"] == "2026-11-04T05:00:00Z"
    assert out["closes"][1]["basis"] == "unconfirmed"
    assert "50 states and D.C." in out["title"]


def test_review_covers_all_states_and_dc_and_does_not_hide_local_uncertainty():
    review = svc._read_json(svc.DATA / "election_calendar_verified_2026.json")
    from tests.test_election_calendar_general_2026 import ALL_JURISDICTIONS, _general_rows

    rows = review["us"]["rows"]
    assert {r["stateAbbr"] for r in rows} == ALL_JURISDICTIONS
    assert {(r["stateAbbr"], r["expectedLocal"]) for r in rows} == {
        (r["state_abbr"], f"{r['local_close_time']} {r['timezone']}") for r in _general_rows()}
    assert all(r["sources"] and r["note"] for r in rows)
    assert all(r["basis"] == "statutory-range" and r["closeEnd"] == "21:00"
               for r in rows if r["stateAbbr"] == "ND")
    nh = [r for r in rows if r["stateAbbr"] == "NH"]
    assert all(r["basis"] == "local-examples" and "13" not in r["region"] for r in nh)
    ks = svc._verified_closes("2026-11-03", [r for r in rows if r["stateAbbr"] == "KS"], review["checkedOn"])
    assert all(c["utc"] == "2026-11-04T01:00:00Z" and c["utcEnd"] == "2026-11-04T02:00:00Z" for c in ks)


def test_added_elections_carry_a_source_and_invent_no_hours():
    added = {(e["country"], e["date"]): e for e in svc._apply_polling_verification([], [])}
    assert added[("Mongolia", "2027-02-25")]["status"] == "scheduled"
    assert added[("Slovakia", "2027-09-25")]["status"] == "announced"
    for key in [("Taiwan", "2026-11-28"), ("Switzerland", "2027-10-24")]:
        assert added[key]["sourceUrls"] and added[key]["closes"] == [] and added[key]["flag"]


def test_review_does_not_change_2027_events():
    event = {"country": "United States", "date": "2027-11-02", "closes": [], "title": "Elections"}
    out = svc._apply_polling_verification([event.copy()], [])
    assert out[0] == event


def test_a_country_with_several_time_zones_lists_each_one_and_a_row_may_vote_on_another_day():
    review = svc._read_json(svc.DATA / "election_calendar_verified_2026.json")
    entries = {(e["country"], e["date"]): e for e in review["events"]}
    france = svc._verified_closes("2027-04-11", entries[("France", "2027-04-11")]["closes"], "2027-01-01")
    utc = {c["sourceLocal"].split()[-1]: c["utc"] for c in france if c["sourceLocal"].startswith("19:00")}
    assert utc["Europe/Paris"] == "2027-04-11T17:00:00Z"
    assert utc["America/Guadeloupe"] == "2027-04-10T23:00:00Z"        # Saturday there
    assert utc["Pacific/Tahiti"] == "2027-04-11T05:00:00Z"            # Saturday 19:00 in Tahiti
    assert utc["Pacific/Noumea"] == "2027-04-11T08:00:00Z"            # Sunday there
    assert min(c["utc"] for c in france) == "2027-04-10T21:00:00Z"    # Saint Pierre and Miquelon
    assert max(c["utc"] for c in france) == "2027-04-11T18:00:00Z"    # the latest mainland commune
    # a row's own date is only ever the day before: a typing slip would move a close by weeks
    for entry in review["events"] + review["additionalEvents"]:
        for row in entry.get("closes", []):
            if "date" in row:
                assert abs((date.fromisoformat(row["date"]) - date.fromisoformat(entry["date"])).days) <= 1, (entry["country"], row["region"])
