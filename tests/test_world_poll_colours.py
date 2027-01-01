"""The world map is coloured by poll closing alone (owner, 2027-01-01): orange, then stripes while more polls are to close, then green."""
import re
from pathlib import Path

from app.services import election_calendar_service as svc

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js"


def _event(iso3, day, *closes):
    return {"iso3": iso3, "date": day, "closes": [{"utc": a, "utcEnd": b} for a, b in closes]}


def _undated(iso3, title, link):
    return {"iso3": iso3, "title": title, "link": link}


def test_first_and_last_closing_of_the_year():
    rows = svc.world_poll_closes({"undated": [], "events": [
        _event("USA", "2027-04-06", ("2027-04-07T00:00:00Z", None), ("2027-04-07T04:00:00Z", None)),
        _event("USA", "2027-11-20", ("2027-11-21T01:00:00Z", "2027-11-21T02:00:00Z")),
        _event("USA", "2028-03-07", ("2028-03-08T00:30:00Z", None))]})
    assert rows["2027"]["USA"] == {"first": "2027-04-07T00:00:00Z", "last": "2027-11-21T02:00:00Z", "open": False}
    assert rows["2028"]["USA"]["first"] == rows["2028"]["USA"]["last"] == "2028-03-08T00:30:00Z"


def test_city_elections_count_for_the_united_states():
    rows = svc.world_poll_closes({"undated": [], "events": [_event("USA", "2027-04-06", ("2027-04-07T00:00:00Z", None))],
                                  "localCloses": [{"date": "2027-02-16", "utc": "2027-02-17T01:00:00Z"}]})
    assert rows["2027"]["USA"]["first"] == "2027-02-17T01:00:00Z" and rows["2027"]["USA"]["last"] == "2027-04-07T00:00:00Z"


def test_without_a_published_hour_the_polls_are_open_until_election_day_ends():
    events = [_event("MEX", "2027-06-06"), _event("ZZZ", "2027-06-06")]
    rows = svc.world_poll_closes({"events": events, "undated": []})["2027"]
    assert rows["MEX"]["last"] == "2027-06-07T07:00:00Z"          # midnight in Tijuana
    assert rows["ZZZ"]["last"] == "2027-06-07T12:00:00Z"          # unlisted: midnight at the last place on earth
    assert all(e["closes"] == [] for e in events)                 # the calendar is never given an hour nobody published


def test_an_undated_election_keeps_the_year_open_but_an_undated_runoff_does_not():
    events = [_event("AAA", "2027-01-27", ("2027-01-27T14:00:00Z", None)), _event("BBB", "2027-01-27", ("2027-01-27T14:00:00Z", None))]
    rows = svc.world_poll_closes({"events": events, "undated": [
        _undated("AAA", "Parliamentary Election", "/?country=AAA&year=2027"),
        _undated("BBB", "Presidential Election, Runoff", "/?country=BBB&year=2027"),
        _undated("BBB", "Assembly Election", "/?country=BBB"),                   # no year on file
        _undated("CCC", "Parliamentary Election", "/?country=CCC&year=2027")]})["2027"]
    assert rows["AAA"]["open"] and not rows["BBB"]["open"]
    assert "CCC" not in rows                                      # nothing dated: the map keeps its upcoming colour


def test_every_paint_of_a_world_country_goes_through_the_poll_rule():
    year_script = (JS / "world_year.js").read_text(encoding="utf-8")
    map_script = (JS / "map_app.js").read_text(encoding="utf-8")
    assert '.attr("fill", (d) => worldPollFill(' in map_script
    for name in ("worldRecolor", "worldYearNeutralize", "worldRepaintPolls"):
        body = year_script.split(f"function {name}(", 1)[1].split("\n}", 1)[0]
        assert "worldPollFill(" in body, name
    # A script that repaints a country itself must ask worldPollFill; results refreshes call worldRecolor instead.
    for script in JS.glob("*.js"):
        if script.name == "world_year.js":
            continue
        for match in re.finditer(r"path\.country-path['\"]\)(?:[^;]*?)\.attr\(\s*['\"]fill['\"]\s*,([^;]*);", script.read_text(encoding="utf-8")):
            assert "worldPollFill(" in match.group(1), f"{script.name}: {match.group(0)[:120]}"
