"""The New South Wales state election of 2027 -- the facts the builder, the polling reader, the polling pages and the tests share.

New South Wales is the only Australian state or territory with a general election in 2027. Date and seats as the election's article gives them
(https://en.wikipedia.org/wiki/2027_New_South_Wales_state_election, read 2026-12-08); polls close at 6 pm Sydney time.
"""
from __future__ import annotations

KEY = "australia_nsw"
DATE = "2027-03-13"
SEATS = 93
MAJORITY = 47
ARTICLE = "2027 New South Wales state election"
POLLS_ARTICLE = "Opinion polling for the 2027 New South Wales state election"


def polling_events() -> list[dict]:
    """In the shape of a legislative-manifest event, for the shared polling page and APIs. Reached by its key only (parent "AUS")."""
    return [{"key": KEY, "iso3": "AUS", "parent": "AUS", "country": "New South Wales, Australia", "title": "2027 State Election",
             "chamber": "Legislative Assembly", "worldYear": 2027, "polls": True}]
