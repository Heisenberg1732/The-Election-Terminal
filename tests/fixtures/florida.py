"""Florida is a split-timezone state that WITHHOLDS all results, statewide,
until every region's polls have closed — the opposite real-world case from
Kentucky's fixture (tests/fixtures/kentucky.py). Confirmed via the official
Florida Division of Elections site (floridaelectionwatch.gov/Timeline):
"preliminary election night returns will not be released statewide until
8:00 PM Eastern Time," i.e. the Panhandle's Central-time close governs.

Shares Kentucky's fixture ELECTION_DATE (2026-11-03, post-DST) so tests can
mix both fixtures without juggling two different dates.
"""
from datetime import time

from app.models.election import PollClose

from tests.fixtures.kentucky import ELECTION_DATE

FL_POLL_CLOSES = [
    PollClose(
        state_fips="12",
        election_date=ELECTION_DATE,
        local_close_time=time(19, 0),
        timezone="America/New_York",
        region_label="Most of Florida (Eastern)",
        reports_progressively=False,
    ),
    PollClose(
        state_fips="12",
        election_date=ELECTION_DATE,
        local_close_time=time(19, 0),
        timezone="America/Chicago",
        region_label="Panhandle (Central)",
        reports_progressively=False,
    ),
]
