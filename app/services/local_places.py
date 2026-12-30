"""Cities with a local election of their own on the U.S. map.

Each is held the way the District of Columbia is: a `State` row under an unused two-digit code, with its council districts, precincts or county parts as its `County` rows, so the ordinary state
view draws it. It has no
shape on the national map (a pin marks it) and is not a state, so lists of states and their election dates leave it out.
"""

import json
from functools import lru_cache
from pathlib import Path

# Each city's own code (two digits no state or territory uses, or a letter and a digit) and two-character abbreviation (no state begins with X or holds a digit). The codes are what the database
# and the addresses (/state/87, /state/A1) hold.
CITY_CODES = {
    "91": "XL",  # Los Angeles
    "92": "XS",  # St. Petersburg (Florida)
    "93": "XO",  # Oklahoma City
    "87": "XB",  # Long Beach
    "86": "XJ",  # Lexington
    "96": "XT",  # Port St. Lucie
    "76": "XC",  # Cape Coral
    "81": "XF",  # Frisco
    "85": "XD",  # Laredo
    "79": "XP",  # Corpus Christi
    "88": "XU",  # Louisville
    "82": "XN",  # Henderson
    "94": "XM",  # North Las Vegas
    "95": "XQ",  # Oakland
    "80": "XV",  # Chula Vista
    "98": "XZ",  # Reno
    "97": "XE",  # Raleigh
    "73": "XA",  # Anaheim
    "83": "XI",  # Irvine
    "99": "XY",  # Santa Ana
    "75": "XR",  # Arlington (Texas)
    "84": "XG",  # Irving
    "89": "XK",  # Lubbock
    "90": "XW",  # Newark
    "77": "XH",  # Chandler
    # Cities whose mayors are elected in 2027 (ingestion/build_upcoming_cities.py). The two-digit codes ran out: a letter and a digit, which no state, territory or abbreviation uses, serves as both.
    "A1": "A1",  # Chicago
    "A2": "A2",  # Madison
    "A3": "A3",  # Tampa
    "A4": "A4",  # Jacksonville
    "A5": "A5",  # Anchorage
    "A6": "A6",  # Colorado Springs
    "A7": "A7",  # Denver
    "A8": "A8",  # Kansas City
    "A9": "A9",  # Lincoln
    "B1": "B1",  # Fort Worth
    "B2": "B2",  # Garland
    "B3": "B3",  # Columbus
    "B4": "B4",  # Indianapolis
    "B5": "B5",  # Fort Wayne
    "B6": "B6",  # Nashville
    "B7": "B7",  # Wichita
    "B8": "B8",  # Tucson
    "B9": "B9",  # Charlotte
    "C1": "C1",  # Durham
    "C2": "C2",  # Memphis
    "C3": "C3",  # Aurora (Colorado)
    "C4": "C4",  # Boise
    "C5": "C5",  # Dallas
    "C6": "C6",  # Houston
    "C7": "C7",  # Orlando
    "C8": "C8",  # Philadelphia
    # Cities whose mayors are elected in 2028 (the four that also voted in 2026 keep their codes above).
    "D1": "D1",  # Phoenix
    "D2": "D2",  # San Diego
    "D3": "D3",  # Austin
    "D4": "D4",  # San Jose
    "D5": "D5",  # San Francisco
    "D6": "D6",  # El Paso
    "D7": "D7",  # Las Vegas
    "D8": "D8",  # Portland (Oregon)
    "D9": "D9",  # Baltimore
    "E1": "E1",  # Milwaukee
    "E2": "E2",  # Fresno
    "E3": "E3",  # Sacramento
    "E4": "E4",  # Mesa
    "E5": "E5",  # Virginia Beach
    "E6": "E6",  # Bakersfield
    "E7": "E7",  # Tulsa
    "E8": "E8",  # Honolulu
    "E9": "E9",  # Stockton
    "F1": "F1",  # Riverside
    "F2": "F2",  # St. Paul
    "F3": "F3",  # Gilbert
    "F4": "F4",  # Glendale (Arizona)
    "F5": "F5",  # Winston-Salem
    "F6": "F6",  # Chesapeake
    "F7": "F7",  # Scottsdale
    "F8": "F8",  # Richmond (Virginia)
    "F9": "F9",  # Huntsville
}
LOCAL_PLACE_FIPS = frozenset(CITY_CODES)
# What a state or city code looks like anywhere one is read from an address or a request.
PLACE_CODE = r"(?:[0-9]{2}|[A-Z][0-9])"

# Where each city's election file is (ingestion/load_local_election.py reads them into the database).
DATA_DIR = Path(__file__).resolve().parents[2] / "ingestion" / "local_elections"

# Where the chief executive filed under the GOVERNOR office type is a Mayor: the cities above, and the District of Columbia.
MAYOR_FIPS = LOCAL_PLACE_FIPS | {"11"}


@lru_cache(maxsize=1)
def area_populations() -> dict[str, int]:
    """{area fips: 2020 Census residents} for the areas whose file counts them: the 3D Population Map's heights where an area has no registration figure."""
    out: dict[str, int] = {}
    for path in DATA_DIR.glob("*.json"):
        for area in json.loads(path.read_text(encoding="utf-8"))["districts"]:
            if area.get("population") is not None:
                out[area["fips"]] = area["population"]
    return out
