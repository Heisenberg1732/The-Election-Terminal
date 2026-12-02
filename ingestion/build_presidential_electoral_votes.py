"""The electoral-vote map's data (2028 presidential general election): each state's and the District's electors, and the outlines of the five congressional districts that cast
electoral votes of their own (Maine's two and Nebraska's three).

Electors: the 2020 Census apportionment (Congress apportions the House on it; each state's electors are its House seats plus two senators; the District has three under the
Twenty-third Amendment), which governs the 2024 AND 2028 elections -- the National Archives' Electoral College "Allocation of Electoral Votes" table. Maine and Nebraska
choose two electors by statewide vote ("AL") and one by each congressional district (3 U.S.C. as the two states' own laws provide). The totals are checked: 538.

Outlines: the same Census cartographic congressional-district file the House maps use (cd119: neither state has redrawn its districts), clipped to land and simplified for the web.

Run: python -m ingestion.build_presidential_electoral_votes
"""
from __future__ import annotations

from pathlib import Path

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"

# (FIPS, abbreviation, name, electoral votes)
STATES = [
    ("01", "AL", "Alabama", 9), ("02", "AK", "Alaska", 3), ("04", "AZ", "Arizona", 11), ("05", "AR", "Arkansas", 6), ("06", "CA", "California", 54),
    ("08", "CO", "Colorado", 10), ("09", "CT", "Connecticut", 7), ("10", "DE", "Delaware", 3), ("11", "DC", "District of Columbia", 3), ("12", "FL", "Florida", 30),
    ("13", "GA", "Georgia", 16), ("15", "HI", "Hawaii", 4), ("16", "ID", "Idaho", 4), ("17", "IL", "Illinois", 19), ("18", "IN", "Indiana", 11),
    ("19", "IA", "Iowa", 6), ("20", "KS", "Kansas", 6), ("21", "KY", "Kentucky", 8), ("22", "LA", "Louisiana", 8), ("23", "ME", "Maine", 4),
    ("24", "MD", "Maryland", 10), ("25", "MA", "Massachusetts", 11), ("26", "MI", "Michigan", 15), ("27", "MN", "Minnesota", 10), ("28", "MS", "Mississippi", 6),
    ("29", "MO", "Missouri", 10), ("30", "MT", "Montana", 4), ("31", "NE", "Nebraska", 5), ("32", "NV", "Nevada", 6), ("33", "NH", "New Hampshire", 4),
    ("34", "NJ", "New Jersey", 14), ("35", "NM", "New Mexico", 5), ("36", "NY", "New York", 28), ("37", "NC", "North Carolina", 16), ("38", "ND", "North Dakota", 3),
    ("39", "OH", "Ohio", 17), ("40", "OK", "Oklahoma", 7), ("41", "OR", "Oregon", 8), ("42", "PA", "Pennsylvania", 19), ("44", "RI", "Rhode Island", 4),
    ("45", "SC", "South Carolina", 9), ("46", "SD", "South Dakota", 3), ("47", "TN", "Tennessee", 11), ("48", "TX", "Texas", 40), ("49", "UT", "Utah", 6),
    ("50", "VT", "Vermont", 3), ("51", "VA", "Virginia", 13), ("53", "WA", "Washington", 12), ("54", "WV", "West Virginia", 4), ("55", "WI", "Wisconsin", 10),
    ("56", "WY", "Wyoming", 3),
]
SPLIT_STATES = {"23": "ME", "31": "NE"}
SOURCE = "National Archives, U.S. Electoral College: Allocation of Electoral Votes (2020 Census apportionment, used for the 2024 and 2028 elections)"


def build_votes() -> dict:
    states = {fips: {"abbr": abbr, "name": name, "votes": votes} for fips, abbr, name, votes in STATES}
    assert sum(s["votes"] for s in states.values()) == 538 and len(states) == 51
    units = []
    for fips, abbr in SPLIT_STATES.items():
        districts = {"23": 2, "31": 3}[fips]
        units.append({"id": f"{abbr}-AL", "state": fips, "label": f"{abbr}-AL", "name": f"{states[fips]['name']} (statewide)", "votes": 2})
        for number in range(1, districts + 1):
            units.append({"id": f"{abbr}-{number:02d}", "state": fips, "label": f"{abbr}-{number:02d}", "name": f"{states[fips]['name']}'s {number}{'st' if number == 1 else 'nd' if number == 2 else 'rd'} District", "votes": 1})
        assert sum(u["votes"] for u in units if u["state"] == fips) == states[fips]["votes"]
    return {"source": SOURCE, "total": 538, "states": states, "split": units}


def build_districts() -> dict:
    from app.geo.load_boundaries import load_districts            # imported here: geopandas is only needed to rebuild the outlines
    features = []
    for fips, abbr in SPLIT_STATES.items():
        gdf = load_districts(fips)
        column = next(c for c in ("CD119FP", "district", "DISTRICT", "CD118FP") if c in gdf.columns)
        for _, row in gdf.iterrows():
            number = int(str(row[column]).lstrip("0") or "0")
            if number == 0:
                continue
            geometry = row.geometry.simplify(0.004, preserve_topology=True)
            features.append({"type": "Feature", "id": f"{abbr}-{number:02d}", "properties": {"id": f"{abbr}-{number:02d}", "state": fips}, "geometry": geometry.__geo_interface__})
    features.sort(key=lambda f: f["id"])
    assert [f["id"] for f in features] == ["ME-01", "ME-02", "NE-01", "NE-02", "NE-03"], [f["id"] for f in features]
    return {"type": "FeatureCollection", "features": features}


if __name__ == "__main__":
    atomic_write_json(DATA / "electoral_votes_2028.json", build_votes())
    atomic_write_json(DATA / "pres_split_districts.geojson", build_districts())
    print("written")
