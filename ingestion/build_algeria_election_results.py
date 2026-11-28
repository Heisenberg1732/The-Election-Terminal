"""Builds the 2026 Algerian parliamentary election's static data files,
the same "static/data/*.json + *.geojson, fetched directly by the
frontend" convention Morocco/Denmark/Sweden/Russia/etc. already use (see
ingestion/build_morocco_election_results.py's own module docstring for
the full convention this mirrors).

Real source for the national party roster/results: English Wikipedia's
own "2026 Algerian parliamentary election" page -- see
app/services/algeria_client.py's own module docstring for the real
template structure parsed. Unlike Morocco's own still-upcoming election,
this one is already complete and certified (held 2 July 2026, results
published in the Official Journal of the Algerian Republic 25 July
2026) -- so, like Denmark/Sweden/Hungary, this is a one-time static
build, not a live-polling updater.

Scope (see conversation/decision this was built from, mirroring
Morocco's own precedent exactly): a real national party summary (all 23
real parties/blocs that won at least one seat, real leader/votes/seats/
seat-change vs. 2021) PLUS real wilaya-level boundaries for drill-down.
NOT a real per-wilaya result breakdown -- confirmed live that English
Wikipedia's own results page publishes only a real pre-election seat-
APPORTIONMENT table (how many of the 407 seats each of the 69 real
electoral constituencies gets), never a real post-election per-
constituency breakdown of which party actually won there, and the one
real source that might carry that (Algeria's own official government
Official Journal PDF, in Arabic) isn't machine-parseable by this app's
own tooling. A wilaya's own detail view therefore shows its own real
name and wilaya code, not a fabricated or approximated result.

Real, sourced territorial/administrative note: Algeria's real 2026
election apportioned all 407 seats across 69 real electoral
constituencies (the 69 provinces/wilayas as reorganized in 2025, plus 8
real diaspora zones) -- but the only real, usable wilaya boundary
source found (see WILAYAS_GEOJSON_URL) reflects Algeria's real, slightly
OLDER 58-wilaya administrative map (the 2019 reform, before 2025 split
11 new wilayas out of existing ones -- mostly small-population Saharan
subdivisions). No real boundary source for the newer 69-wilaya map was
found. The wilaya map built here therefore shows those real, still-
valid 58 wilayas (a real, recognizable, standard reference map of
Algeria's own administrative geography) rather than the newer 69 --
called out explicitly here rather than silently passed off as current
down to the smallest 2025-era subdivision.

Produces:
  - app/static/data/algeria_wilayas.geojson -- real boundaries for the
    58 real (pre-2025-split) wilayas, fetched once and cached.
  - app/static/data/algeria_country.geojson -- Algeria's own real whole-
    country outline, unioned from the SAME source as the wilayas (same
    real "size-consistency" fix as every other country's own dedicated
    country geojson in this app -- see build_morocco_election_results.
    py's own build_country_geojson docstring).
  - app/static/data/algeria_election_results.json -- real national party
    summary + real wilaya reference data (name/code).

Usage:
  python -m ingestion.build_algeria_election_results
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import shapely.geometry
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from app.services import algeria_client as client
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

# A real, community-maintained GeoJSON export of Algeria's 58 real
# (pre-2025-split) wilayas -- confirmed live 2026-09-15: 58 features,
# real "name"/"city_code" properties (EPSG:4326, no reprojection
# needed). See this module's own top docstring for the real, confirmed
# "58 vs. the 2026 election's own 69 electoral constituencies" gap.
WILAYAS_GEOJSON_URL = "https://raw.githubusercontent.com/fr33dz/Algeria-geojson/master/all-wilayas.geojson"

ELECTION_DATE = "2026-07-02"
TOTAL_SEATS = 407
MAJORITY_SEATS = 204

# This real source's own "name" property already matches English
# Wikipedia's own "Provinces of Algeria" article spelling for 54 of the
# real 58 wilayas as-is -- these 4 real overrides fix the real source's
# own minor spelling gaps (a missing real diacritic, or a stray real
# trailing "e") against that same real Wikipedia article, cross-checked
# directly, not typed from memory alone. Keyed by the real source's own
# "name" property.
WILAYA_NAME_OVERRIDES = {
    "Timimoune": "Timimoun",
    "Ghardaia": "Ghardaïa",
    "Bouira": "Bouïra",
    "Bordj Bou Arreridj": "Bordj Bou Arréridj",
}

# Real official wilaya codes (01-58) for the 10 real southern wilayas
# this particular source's own data left uncoded (the 10 real wilayas
# added in the 2019 reform) -- cross-checked by name directly against
# English Wikipedia's own "Provinces of Algeria" article, which lists
# every real wilaya's own real code.
WILAYA_CODE_OVERRIDES = {
    "Timimoune": 49,
    "Bordj Badji Mokhtar": 50,
    "Ouled Djellal": 51,
    "Béni Abbès": 52,
    "In Salah": 53,
    "In Guezzam": 54,
    "Touggourt": 55,
    "Djanet": 56,
    "El M'Ghair": 57,
    "El Menia": 58,
}


def _wilaya_id(code: int) -> str:
    return f"DZ-{code:02d}"


def _cw_orient(geom):
    """d3-geo's own real winding convention (clockwise exterior rings,
    viewed north-up) is the real OPPOSITE of what GeoJSON's own RFC 7946
    spec requires (counter-clockwise) -- a real, well-documented d3-geo
    gotcha. This real source's own raw polygons are real RFC-7946-
    compliant (real, confirmed counter-clockwise exterior rings), which
    d3-geo's own adaptive-resampling path generator renders BACKWARDS --
    the real polygon's own true complement (everywhere on the real
    projected frame EXCEPT the real wilaya) fills instead, which is
    exactly why this real bug's own first build filled the whole visible
    map with solid green (confirmed live, screenshotted, and fixed here)
    rather than showing 58 real distinct wilaya shapes. Every other real
    country's own working geojson in this app (confirmed directly
    against Morocco's own real morocco_regions.geojson) already carries
    this same real reversed (clockwise) winding -- this re-orients every
    real ring here to match that same real, working convention."""
    if geom.geom_type == "Polygon":
        return orient(geom, sign=-1.0)
    return shapely.geometry.MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])


# Real, standard English-language abbreviations for the 22 real named
# parties/blocs that won at least one real seat (the 23rd real row,
# "Minor independent lists that won seats", has no real single-party
# abbreviation of its own -- see algeria_client.py's own docstring).
# Matches English Wikipedia's own results-table short forms for each,
# confirmed live, in the same real party-number order client.py's own
# parse_results returns (1-22).
PARTY_ABBREV = {
    1: "FLN", 2: "RND", 3: "FM", 4: "MSP", 5: "El Binaa", 6: "PVP",
    7: "FFS", 8: "El Karama", 9: "PFD", 10: "TAJ", 11: "PLJ", 12: "PT",
    13: "FJD", 14: "MRI", 15: "Jil Jadid", 16: "FAN", 17: "RCD",
    18: "ANR", 19: "FBG", 20: "FCL", 21: "PRA", 22: "PUND",
}

# Real, individually-sourced colours for the 5 real parties that
# actually hold a meaningful share of the real 407 seats (FLN's own
# real Wikipedia infobox: red/green/white; RND's own: blue/green/red --
# the single real distinguishing shade of each used here, adjusted only
# to stay visually distinct from one another). No real documented
# "Colours" infobox field was found for the other 17 real minor
# parties/blocs (each holding six or fewer real seats) -- each still
# gets its own distinct representative shade below (never left to the
# same DEFAULT_PARTY_COLOR two different real parties would otherwise
# share), same real "assigned, not sourced" convention already used for
# Morocco's own FFD/Hungary's own several minor parties.
PARTY_COLORS = {
    1: "#0B6E4F",   # FLN -- real: green (from red/green/white)
    2: "#1E5AA8",   # RND -- real: blue (from blue/green/red)
    3: "#E67E22",   # FM -- no official hex found, representative orange
    4: "#2E8B57",   # MSP -- no official hex found, representative sea green
    5: "#16A085",   # El Binaa -- no official hex found, representative teal
    6: "#8E44AD",   # PVP -- no official hex found, representative purple
    7: "#F1C40F",   # FFS -- no official hex found, representative gold
    8: "#C0392B",   # El Karama -- no official hex found, representative dark red
    9: "#3498DB",   # PFD -- no official hex found, representative sky blue
    10: "#D35400",  # TAJ -- no official hex found, representative burnt orange
    11: "#27AE60",  # PLJ -- no official hex found, representative green
    12: "#E74C3C",  # PT -- no official hex found, representative red
    13: "#1ABC9C",  # FJD -- no official hex found, representative turquoise
    14: "#9B59B6",  # MRI -- no official hex found, representative violet
    15: "#F39C12",  # Jil Jadid -- no official hex found, representative amber
    16: "#7F8C8D",  # FAN -- no official hex found, representative slate grey
    17: "#2980B9",  # RCD -- no official hex found, representative blue
    18: "#B7950B",  # ANR -- no official hex found, representative dark gold
    19: "#A04000",  # FBG -- no official hex found, representative rust
    20: "#5B2C6F",  # FCL -- no official hex found, representative plum
    21: "#117864",  # PRA -- no official hex found, representative dark teal
    22: "#943126",  # PUND -- no official hex found, representative brick
}
INDEPENDENTS_COLOR = "#808080"
DEFAULT_PARTY_COLOR = "#808080"


def _party_json(p: client.PartyResult) -> dict:
    is_independents = p.number not in PARTY_ABBREV
    return {
        "number": p.number,
        "name": p.name,
        "abbrev": PARTY_ABBREV.get(p.number, "Independents"),
        "leader": p.leader,
        "color": INDEPENDENTS_COLOR if is_independents else PARTY_COLORS.get(p.number, DEFAULT_PARTY_COLOR),
        "votes": p.votes,
        "seats": p.seats,
        "seatChange": p.seat_change,
        "pct": p.pct,
        "lastElection2021Seats": p.last_election_seats,
    }



# The 8 diaspora electoral zones (constituencies 71-78) and the countries
# each one covers, per the "Electoral system" table on the same Wikipedia
# page (its consulate footnotes list the countries for the two European
# zones; the other zones are defined by region). Only countries the page
# names are highlighted -- European countries it does not name (e.g.
# Luxembourg, the Baltics) are left unassigned rather than guessed into a
# zone. Country ids match world_countries.geojson (ISO 3166-1 alpha-3, except
# the few Natural Earth entries it keys as "X<n>", e.g. France = X21).
DIASPORA_ZONES = [
    (71, 'Zone 1', 'Zone 1', 'France 1 — consulates of Paris, Nantes, Bobigny, Créteil and Pontoise', ['X21']),
    (72, 'Zone 2', 'Zone 2', 'France 2 — consulates of Lille, Strasbourg, Metz, Nantes, Besançon and Grenoble', ['X21']),
    (73, 'Zone 3', 'Zone 3', 'France 3 — consulates of Lyon, Saint-Étienne, Marseille, Nice, Montpellier, Toulouse and Bordeaux', ['X21']),
    (74, 'Zone 4', 'Zone 4', 'Maghreb and rest of Africa', ['AGO', 'BDI', 'BEN', 'BFA', 'BWA', 'CAF', 'CIV', 'CMR', 'COD', 'COG', 'COM', 'CPV', 'DJI', 'EGY', 'ERI', 'ETH', 'GAB', 'GHA', 'GIN', 'GMB', 'GNB', 'GNQ', 'KEN', 'LBR', 'LBY', 'LSO', 'MAR', 'MDG', 'MLI', 'MOZ', 'MRT', 'MUS', 'MWI', 'NAM', 'NER', 'NGA', 'RWA', 'SDN', 'SEN', 'SLE', 'SOM', 'SSD', 'STP', 'SWZ', 'SYC', 'TCD', 'TGO', 'TUN', 'TZA', 'UGA', 'ZAF', 'ZMB', 'ZWE', 'X20']),
    (75, 'Zone 5', 'Zone 5', 'North America and Latin America', ['ABW', 'AIA', 'ARG', 'ATG', 'BHS', 'BLZ', 'BMU', 'BOL', 'BRA', 'BRB', 'CAN', 'CHL', 'COL', 'CRI', 'CUB', 'CUW', 'DMA', 'DOM', 'ECU', 'FLK', 'GRD', 'GRL', 'GTM', 'GUY', 'HND', 'HTI', 'JAM', 'KNA', 'LCA', 'MEX', 'MSR', 'NIC', 'PAN', 'PER', 'PRI', 'PRY', 'SLV', 'SUR', 'TCA', 'TTO', 'URY', 'USA', 'VCT', 'VEN', 'VGB', 'VIR', 'CYM', 'SPM', 'SXM', 'MAF', 'BLM']),
    (76, 'Zone 6', 'Zone 6', 'Middle East, rest of Asia and Oceania', ['AFG', 'ARE', 'ARM', 'AZE', 'BGD', 'BHR', 'BRN', 'BTN', 'CHN', 'CYP', 'GEO', 'HKG', 'IDN', 'IND', 'IRN', 'IRQ', 'ISR', 'JOR', 'JPN', 'KAZ', 'KGZ', 'KHM', 'KOR', 'KWT', 'LAO', 'LBN', 'LKA', 'MAC', 'MMR', 'MNG', 'MYS', 'NPL', 'OMN', 'PAK', 'PHL', 'PRK', 'PSE', 'QAT', 'SAU', 'SGP', 'SYR', 'THA', 'TJK', 'TKM', 'TLS', 'TWN', 'UZB', 'VNM', 'YEM', 'AUS', 'NZL', 'PNG', 'FJI', 'SLB', 'VUT', 'NCL', 'PYF', 'WSM', 'TON', 'KIR', 'FSM', 'MHL', 'PLW', 'NRU', 'TUV', 'MDV', 'ASM', 'GUM', 'COK', 'NIU', 'PCN', 'NFK', 'MNP', 'WLF']),
    (77, 'Zone 7', 'Zone 7', 'Northern Europe — consulates in Germany, Belgium, the United Kingdom, Sweden, Denmark, Finland, Norway, Russia, Ukraine, Ireland, the Netherlands, Poland, the Czech Republic and Slovakia', ['DEU', 'BEL', 'GBR', 'SWE', 'DNK', 'FIN', 'X52', 'RUS', 'UKR', 'IRL', 'NLD', 'POL', 'CZE', 'SVK']),
    (78, 'Zone 8', 'Zone 8', 'Southern Europe — consulates in Portugal, Spain, Italy, Switzerland, Austria, Hungary, Croatia, Serbia, Bosnia and Herzegovina, Slovenia, Greece, Romania, Bulgaria and Turkey', ['PRT', 'ESP', 'ITA', 'CHE', 'AUT', 'HUN', 'HRV', 'SRB', 'BIH', 'SVN', 'GRC', 'ROU', 'BGR', 'TUR']),
]

# The French regions each France zone covers, taken as the region each
# listed consulate city sits in (the source lists consulates, not consular
# jurisdictions by departement, so this is the closest sourced mapping: a
# zone's real catchment can extend past its consulates' own regions).
# Nantes is listed under both zone 1 and zone 2 on the source page; both
# are kept as listed. Keys are slugs of the geoBoundaries region names.
DIASPORA_FRENCH_REGIONS = {
    71: ["ile_de_france", "pays_de_la_loire"],
    72: ["hauts_de_france", "grand_est", "pays_de_la_loire", "bourgogne_franche_comte", "auvergne_rhone_alpes"],
    73: ["auvergne_rhone_alpes", "provence_alpes_cote_d_azur", "occitanie", "nouvelle_aquitaine"],
}

# The two European zones cover the countries' European territory; their
# country features also carry far-off pieces (Dutch Caribbean, Canaries,
# Azores, Madeira) that the inset leaves out.
DIASPORA_EUROPE_ONLY = {77, 78}

FRANCE_REGIONS_URL = "https://github.com/wmgeolab/geoBoundaries/raw/9469f09/releaseData/gbOpen/FRA/ADM1/geoBoundaries-FRA-ADM1.geojson"


def _slug(text: str) -> str:
    import re
    import unicodedata

    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")


def build_france_regions_geojson(raw: dict) -> dict:
    """The 13 metropolitan French regions, simplified for the web (the raw
    file is ~70MB)."""
    from shapely.geometry import mapping, shape
    from shapely.geometry.polygon import orient
    from shapely.ops import unary_union

    features = []
    for f in raw["features"]:
        rid = _slug(f["properties"]["shapeName"])
        geom = shape(f["geometry"]).simplify(0.01, preserve_topology=True)
        geom = orient(geom, sign=-1.0) if geom.geom_type == "Polygon" else unary_union([orient(g, sign=-1.0) for g in geom.geoms])
        features.append({"type": "Feature", "id": rid, "properties": {"id": rid, "name": f["properties"]["shapeName"]}, "geometry": mapping(geom)})
    wanted = {r for rs in DIASPORA_FRENCH_REGIONS.values() for r in rs}
    missing = wanted - {f["id"] for f in features}
    if missing:
        raise RuntimeError(f"France region ids missing from boundary file: {sorted(missing)}")
    return {"type": "FeatureCollection", "features": features}


# The table's own party label -> this file's party abbrev.
DIASPORA_PARTY_ALIASES = {"Binaa": "El Binaa", "Karama": "El Karama", "IND": "Independents"}


# The 11 wilayas created in 2021 have their own constituency but no outline
# in the 58-wilaya boundary file; each was carved out of the wilaya below
# (code), whose outline still covers the new wilaya's territory.
NEW_WILAYA_PARENT = {
    59: 3, 60: 5, 61: 7, 62: 12, 63: 13, 64: 14, 65: 17, 66: 17, 67: 26, 68: 28, 69: 32,
}


def build_wilaya_constituencies(zones: list[client.DiasporaConstituency], parties: list[dict]) -> list[dict]:
    """The 69 wilaya constituencies (numbers 1-69) with their elected
    deputies and per-party seat counts. Raises if a party label in the
    table has no match in the national party list, or the deputies do not
    add up to the 407 national seats."""
    party_by_abbrev = {p["abbrev"]: p for p in parties}
    out = []
    for z in zones:
        if z.number > 69:
            continue
        deputies = []
        for d in z.deputies:
            abbrev = DIASPORA_PARTY_ALIASES.get(d.party_abbrev, d.party_abbrev)
            party = party_by_abbrev.get(abbrev)
            if party is None:
                raise RuntimeError(f"Constituency {z.number}: party {d.party_abbrev!r} not in the national party list")
            deputies.append({"name": d.name, "abbrev": abbrev, "listName": d.list_name})
        seats: dict[str, dict] = {}
        for d in deputies:
            party = party_by_abbrev[d["abbrev"]]
            entry = seats.setdefault(d["abbrev"], {"name": party["name"], "abbrev": d["abbrev"], "color": party["color"], "seats": 0})
            entry["seats"] += 1
        out.append({
            "number": z.number,
            "name": z.source_name,
            "wilayaId": _wilaya_id(z.number) if z.number <= 58 else None,
            "parentWilayaId": _wilaya_id(NEW_WILAYA_PARENT[z.number]) if z.number in NEW_WILAYA_PARENT else None,
            "seats": len(deputies),
            "electorate": z.electorate,
            "turnoutPct": z.turnout_pct,
            "votesCast": z.votes_cast,
            "validVotes": z.valid_votes,
            "partySeats": sorted(seats.values(), key=lambda e: -e["seats"]),
            "deputies": deputies,
        })
    if len(out) != 69:
        raise RuntimeError(f"Expected 69 wilaya constituencies, got {len(out)}")
    return out


def build_diaspora_zones(zones: list[client.DiasporaConstituency], parties: list[dict], world_ids: set[str] | None) -> list[dict]:
    """One dict per diaspora zone, in zone order. Raises if the source
    table does not carry exactly the 8 zones this module knows about, or
    if a zone names a country absent from the world geometry -- better a
    failed build (the last good file stays in place) than a silently
    wrong inset."""
    by_number = {z.number: z for z in zones}
    meta = {n: (short, label, desc, iso) for n, short, label, desc, iso in DIASPORA_ZONES}
    if set(by_number) != set(meta):
        raise RuntimeError(f"Expected diaspora zones {sorted(meta)}, source has {sorted(by_number)}")
    party_by_abbrev = {p["abbrev"]: p for p in parties}
    out = []
    for number in sorted(meta):
        z = by_number[number]
        short, label, desc, iso = meta[number]
        if world_ids is not None:
            missing = [c for c in iso if c not in world_ids]
            if missing:
                raise RuntimeError(f"Zone {number} names countries missing from world geometry: {missing}")
        deputies = []
        for d in z.deputies:
            abbrev = DIASPORA_PARTY_ALIASES.get(d.party_abbrev, d.party_abbrev)
            party = party_by_abbrev.get(abbrev)
            deputies.append({
                "name": d.name,
                "party": party["name"] if party else d.party_abbrev,
                "abbrev": abbrev if party else d.party_abbrev,
                "color": party["color"] if party else DEFAULT_PARTY_COLOR,
                "listName": d.list_name,
            })
        out.append({
            "number": number,
            "id": f"DZ-DIASPORA-{number - 70}",
            "shortName": short,
            "label": label,
            "coverage": desc,
            "countries": iso,
            "frenchRegions": DIASPORA_FRENCH_REGIONS.get(number, []),
            "europeOnly": number in DIASPORA_EUROPE_ONLY,
            "seats": len(deputies),
            "electorate": z.electorate,
            "turnoutPct": z.turnout_pct,
            "votesCast": z.votes_cast,
            "validVotes": z.valid_votes,
            "deputies": deputies,
        })
    return out


def build_results_json(
    parties: list[client.PartyResult], summary: client.ElectionSummary, diaspora_zones: list[dict] | None = None,
    wilaya_constituencies: list[dict] | None = None,
) -> dict:
    return {
        "electionDate": ELECTION_DATE,
        "totalSeats": TOTAL_SEATS,
        "majoritySeats": MAJORITY_SEATS,
        "electorate": summary.electorate,
        "validVotes": summary.valid_votes,
        "invalidVotes": summary.invalid_votes,
        "turnoutPct": summary.turnout_pct,
        "parties": [_party_json(p) for p in parties],
        "diasporaZones": diaspora_zones or [],
        "constituencies": wilaya_constituencies or [],
    }


async def fetch_wilayas_geojson() -> dict:
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http_client:
        resp = await http_client.get(WILAYAS_GEOJSON_URL)
        resp.raise_for_status()
        return resp.json()


def build_wilayas_geojson(raw_geojson: dict) -> dict:
    """Real wilaya boundaries, simplified for web performance (same
    "don't ship full-resolution geometry" rule as every other country's
    own boundary build in this app). Built directly with shapely rather
    than gpd.read_file -- this real source's own "density"/"city_code"
    columns mix real numbers, real comma-formatted strings (e.g.
    "2,511"), and real blanks across different features, which OGR's
    own GeoJSON driver (fiona/pyogrio, what gpd.read_file uses
    underneath) mis-detects as a JSON-typed column and then fails to
    actually parse as JSON -- confirmed live, a real crash, not a
    theoretical one. Reading each real feature's own properties as a
    plain dict (as done here) never triggers that real per-column type
    inference at all."""
    features = []
    for feat in raw_geojson["features"]:
        props = feat["properties"]
        raw_name = props.get("name")
        name_en = WILAYA_NAME_OVERRIDES.get(raw_name, raw_name)
        code = WILAYA_CODE_OVERRIDES.get(raw_name)
        if code is None:
            raw_code = props.get("city_code")
            code = int(raw_code) if raw_code not in (None, "") else None
        if code is None:
            print(f"  WARNING: real wilaya '{raw_name}' has no real code (source or override) -- skipped")
            continue
        wid = _wilaya_id(code)
        geom = shapely.geometry.shape(feat["geometry"]).simplify(0.005, preserve_topology=True)
        geom = _cw_orient(geom)
        features.append({
            "type": "Feature",
            "id": wid,
            "properties": {
                "id": wid,
                "name": name_en,
                "code": code,
                "capital": name_en,
            },
            "geometry": shapely.geometry.mapping(geom),
        })
    return {"type": "FeatureCollection", "features": features}


def build_country_geojson(raw_geojson: dict) -> dict:
    """Algeria's own real whole-country outline -- the SAME real wilaya
    shapes algeria_wilayas.geojson's own features dissolve out of
    (unioned at full source resolution, simplified only once after), not
    a separately-sourced/simplified shape -- same real "size
    consistency" fix as every other country's own dedicated country
    geojson here (see build_morocco_election_results.py's own
    build_country_geojson docstring). Same real shapely-direct
    construction as build_wilayas_geojson above, for the same real
    reason (see that function's own docstring)."""
    geoms = [shapely.geometry.shape(feat["geometry"]) for feat in raw_geojson["features"]]
    union = unary_union(geoms)
    simplified = _cw_orient(union.simplify(0.005, preserve_topology=True))
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "DZA",
            "properties": {"name": "Algeria"},
            "geometry": shapely.geometry.mapping(simplified),
        }],
    }


async def build_and_write_all() -> list[client.PartyResult]:
    """Fetches English Wikipedia's own "2026 Algerian parliamentary
    election" page (already complete/certified, unlike Morocco's own
    still-upcoming page) and writes algeria_election_results.json (every
    run) and algeria_wilayas.geojson/algeria_country.geojson (first run
    only -- boundaries don't change)."""
    wikitext = client.fetch_wikitext(client.PAGE_TITLE)
    if wikitext is None:
        raise RuntimeError("Real Wikipedia 2026 Algerian parliamentary election page not reachable -- aborting, not guessing")

    parties = client.parse_results(wikitext)
    if len(parties) != 23:
        raise RuntimeError(
            f"Expected all 23 real parties/blocs, parsed {len(parties)} -- "
            "aborting rather than writing a real, incomplete-looking file silently"
        )
    summary = client.parse_summary(wikitext)

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    parties_json = [_party_json(p) for p in parties]
    world_path = STATIC_DATA_DIR / "world_countries.geojson"
    world_ids = None
    if world_path.exists():
        with open(world_path, encoding="utf-8") as f:
            world_ids = {feat.get("id") for feat in json.load(f)["features"]}
    all_constituencies = client.parse_constituencies(wikitext)
    diaspora = build_diaspora_zones([c for c in all_constituencies if c.number >= 71], parties_json, world_ids)
    wilaya_constituencies = build_wilaya_constituencies(all_constituencies, parties_json)
    if sum(c["seats"] for c in wilaya_constituencies) + sum(z["seats"] for z in diaspora) != 407:
        raise RuntimeError("Constituency deputies do not add up to 407 seats")
    results_json = build_results_json(parties, summary, diaspora, wilaya_constituencies)
    atomic_write_json(STATIC_DATA_DIR / "algeria_election_results.json", results_json)
    france_path = STATIC_DATA_DIR / "france_regions.geojson"
    if not france_path.exists():
        print("Fetching French region boundaries (one-time)...")
        async with httpx.AsyncClient(timeout=300.0, follow_redirects=True) as http_client:
            resp = await http_client.get(FRANCE_REGIONS_URL)
            resp.raise_for_status()
        atomic_write_json(france_path, build_france_regions_geojson(resp.json()))
        print("Wrote france_regions.geojson")
    print(f"Wrote algeria_election_results.json ({len(parties)} parties/blocs, {sum(p.seats for p in parties)} total seats)")

    wilayas_path = STATIC_DATA_DIR / "algeria_wilayas.geojson"
    country_path = STATIC_DATA_DIR / "algeria_country.geojson"
    if not wilayas_path.exists() or not country_path.exists():
        print("Fetching real Algerian wilaya boundaries (one-time)...")
        raw_geojson = await fetch_wilayas_geojson()
        if not wilayas_path.exists():
            wilayas_geojson = build_wilayas_geojson(raw_geojson)
            with open(wilayas_path, "w", encoding="utf-8") as f:
                json.dump(wilayas_geojson, f, ensure_ascii=False)
            print(f"Wrote algeria_wilayas.geojson ({len(wilayas_geojson['features'])} wilayas)")
        if not country_path.exists():
            country_geojson = build_country_geojson(raw_geojson)
            with open(country_path, "w", encoding="utf-8") as f:
                json.dump(country_geojson, f, ensure_ascii=False)
            print("Wrote algeria_country.geojson")
    else:
        print("algeria_wilayas.geojson/algeria_country.geojson already exist -- skipping (boundaries don't change)")

    return parties


async def main() -> None:
    await build_and_write_all()


if __name__ == "__main__":
    asyncio.run(main())
