"""Builds ingestion/local_elections/los_angeles_2026.json: the 2026 Los Angeles mayoral primary (2 June) and general election (3 November), by council district.

Three official files, downloaded by hand into one folder (WORK):
  4338_city_council_v3.pdf   https://content.lavote.gov/docs/rrcc/svc/4338_city_council_v3.pdf    (primary: the county's "votes cast by council district" bulletin)
  4348_city_councilsv2.pdf   https://content.lavote.gov/docs/rrcc/svc/4348_city_councilsv2.pdf    (general)
  council_districts.geojson  City of Los Angeles GeoHub, Boundaries/MapServer layer 13 "Council Districts", as GeoJSON (outSR=4326)

    python -m ingestion.build_los_angeles_mayor WORK

Nothing is written unless the fifteen districts add up, candidate by candidate, to the totals the City Clerk certified (CERTIFIED below). The county's per-precinct spreadsheets are NOT used: their
general-election rows are a few dozen votes short of the certified count.
"""

import json
import re
import sys
from pathlib import Path

import pdfplumber
import shapely
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient

OUT = Path(__file__).resolve().parent / "local_elections" / "los_angeles_2026.json"
FIPS = "91"
SIMPLIFY_DEGREES = 0.0004          # about 40 m

# City Clerk certifications: https://cityclerk.lacity.org/onlinedocs/2026/26-1100_misc_clk_certification_6-29-26.pdf and https://cityclerk.lacity.org/election/EXE-066-26(with_attachments).pdf
CERTIFIED = {
    "primary": {"Karen Bass": 292593, "Nithya Raman": 247781, "Spencer Pratt": 217977, "Adam Miller": 30008, "Rae Chen Huang": 25220, "Juanita Lopez": 13033, "Andrew K. Kim": 6988,
                "Suzy Kim": 6051, "Asaad Alnajjar": 4063, "Bryant Acosta": 3471, "John Logsdon": 3029, "Tish Hyman": 1640, "Andrej A. Selivra": 1159, "Nelson Cheng": 881},
    "general": {"Nithya Raman": 617168, "Karen Bass": 506099},
}
BULLETINS = {"primary": "4338_city_council_v3.pdf", "general": "4348_city_councilsv2.pdf"}
PRINTED_NAMES = {"Karen Bass": "KAREN RUTH BASS", "Andrew K. Kim": "ANDREW K KIM", "Andrej A. Selivra": "ANDREJ A SELIVRA"}       # the others are printed as they are named here, in capitals

# The office is officially nonpartisan. A party is recorded only where a source states the candidate's registration (Wikipedia, "2026 Los Angeles mayoral election"); "NP" otherwise.
PARTIES = {"Karen Bass": "DEM", "Nithya Raman": "DEM", "Spencer Pratt": "REP"}


def read_bulletin(path: Path, names: list[str]) -> dict[int, dict]:
    districts: dict[int, dict] = {}
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            head = re.search(r"CITY OF LOS ANGELES\s+(\d+)(?:ST|ND|RD|TH) COUNCIL\s+NUMBER OF PRECINCTS:", text)
            if not head:
                continue
            district = districts.setdefault(int(head.group(1)), {"votes": {}})
            registration = re.search(r"\nREGISTRATION\s+([\d,]+)", text)
            if registration:
                district["registration"] = int(registration.group(1).replace(",", ""))
            for name in names:
                printed = PRINTED_NAMES.get(name, name.upper())
                for found in re.finditer(re.escape(printed).replace(r"\ ", r"\s+") + r"\s+([\d,]+)", text):
                    votes = int(found.group(1).replace(",", ""))
                    if district["votes"].setdefault(name, votes) != votes:
                        raise SystemExit(f"district {head.group(1)}: two different figures for {name}")
    return districts


def district_shapes(path: Path) -> dict[int, dict]:
    features = json.loads(path.read_text(encoding="utf-8"))["features"]
    numbers = [int(f["properties"]["District"]) for f in features]
    geometries = [shapely.make_valid(shape(f["geometry"])) for f in features]
    simplified = shapely.coverage_simplify(geometries, SIMPLIFY_DEGREES)          # neighbours keep one shared border: no gaps, no overlaps
    out = {}
    for number, geometry in zip(numbers, simplified):
        parts = [p for p in shapely.get_parts(shapely.set_precision(shapely.make_valid(geometry), 1e-5)) if isinstance(p, Polygon) and p.area > 1e-7]
        wound = [orient(p, sign=-1.0) for p in parts]                              # d3 wants exterior rings clockwise
        out[number] = mapping(wound[0] if len(wound) == 1 else MultiPolygon(wound))
    return out


def main(work: Path) -> None:
    rounds = {key: read_bulletin(work / BULLETINS[key], list(CERTIFIED[key])) for key in CERTIFIED}
    shapes = district_shapes(work / "council_districts.geojson")
    wanted = set(range(1, 16))
    if set(shapes) != wanted:
        raise SystemExit(f"expected 15 district outlines, found {sorted(shapes)}")
    for key, districts in rounds.items():
        if set(districts) != wanted:
            raise SystemExit(f"{key}: expected 15 districts in the bulletin, found {sorted(districts)}")
        for name, certified in CERTIFIED[key].items():
            total = sum(d["votes"][name] for d in districts.values())
            if total != certified:
                raise SystemExit(f"{key}: {name} adds up to {total:,}, the City Clerk certified {certified:,}")
    data = {
        "fips": FIPS, "name": "Los Angeles", "abbr": "XL", "timezone": "America/Los_Angeles", "office": "GOVERNOR", "incumbents": ["Karen Bass"], "parties": PARTIES,
        "sources": {
            "results": "Los Angeles City Clerk, certified citywide totals; Los Angeles County Registrar-Recorder, votes cast by council district",
            "primary": "https://cityclerk.lacity.org/onlinedocs/2026/26-1100_misc_clk_certification_6-29-26.pdf",
            "general": "https://cityclerk.lacity.org/election/EXE-066-26(with_attachments).pdf",
            "boundaries": "City of Los Angeles GeoHub, Council Districts",
        },
        "districts": [{"number": n, "fips": f"{FIPS}{n:03d}", "name": f"District {n}", "registered_voters": rounds["general"][n]["registration"], "geometry": shapes[n]} for n in sorted(wanted)],
        "races": [
            {"type": "PRIMARY", "date": "2026-06-02", "certified": "2026-06-29", "advanced": ["Karen Bass", "Nithya Raman"], "winner": None,
             "totals": CERTIFIED["primary"], "districts": {f"{FIPS}{n:03d}": rounds["primary"][n]["votes"] for n in sorted(wanted)}},
            {"type": "GENERAL", "date": "2026-11-03", "certified": "2026-12-02", "advanced": [], "winner": "Nithya Raman",
             "totals": CERTIFIED["general"], "districts": {f"{FIPS}{n:03d}": rounds["general"][n]["votes"] for n in sorted(wanted)}},
        ],
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
