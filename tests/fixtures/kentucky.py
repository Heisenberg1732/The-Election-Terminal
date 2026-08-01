"""Kentucky is a split-timezone state: most of the state is Eastern, but
western counties (around Paducah) are Central — a good regression fixture for
poll-close logic since "all polls closed" must wait for the *later* (Eastern)
close, not the earlier (Central) one relative to UTC... actually Eastern
closes *before* Central in UTC terms since Central is behind Eastern, so the
Central region closes later in absolute time despite both closing at "6pm
local". This is exactly the kind of off-by-one-timezone bug the spec calls
out.
"""
from datetime import date, time

from app.models.election import PollClose

ELECTION_DATE = date(2026, 11, 3)

KY_POLL_CLOSES = [
    PollClose(
        state_fips="21",
        election_date=ELECTION_DATE,
        local_close_time=time(18, 0),
        timezone="America/New_York",
        region_label="Eastern KY",
    ),
    PollClose(
        state_fips="21",
        election_date=ELECTION_DATE,
        local_close_time=time(18, 0),
        timezone="America/Chicago",
        region_label="Western KY",
    ),
]
