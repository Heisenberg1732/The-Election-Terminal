"""Builds app/static/data/nz_election_results.json for New Zealand's 2026
general election (7 November 2026 -- see app/services/nz_election_client.py's
own module docstring for the real sources and MMP-system detail this
mirrors from russia_duma_client.py's own federal-district/single-mandate
split: real party-vote polling here plays the same real, seat-
determining "federal district" role Russia's own national party-list
vote does, and each real electorate's own real candidate roster plays
the same role Russia's own 225 single-mandate constituencies do).

Real, unweighted mean per party across every real poll currently loaded
(same convention as build_brazil_polls.py's own averaging, for the same
real reason: every real poll here already sits inside one real, current
campaign window, so there's no stale older data left in scope to down-
weight in the first place).

Real electorate BOUNDARY geometry (nz_electorates.geojson/nz_country.
geojson) -- Stats NZ's own two real, finalised (8 August 2025) WFS
layers on datafinder.stats.govt.nz: "General Electorates 2025" (layer
122741, 64 real features, real property GED2025_V1_00_NAME) and "Māori
Electorates 2025" (layer 122742, 7 real features, real property
MED2025_V1_00_NAME) -- together the real 71 electorates this script's
own `electorates` list already carries real candidate/2023-result data
for, joined by that same real electorate name. Requires a real, free
STATSNZ_API_KEY env var -- confirmed live (2026-09-26) this must come
from an account registered directly on datafinder.stats.govt.nz itself
(Koordinates hosts several separately-accounted portals; a key from
koordinates.com or LINZ Data Service returns a real "Invalid API key"
401 here). Built once and cached, same "boundaries don't change between
polls" convention as russia_regions.geojson/israel_country.geojson --
real geometry simplified (shapely .simplify, tolerance 0.0015 degrees)
before being written, same real "don't ship full-resolution TIGER/LINZ-
grade geometry to the browser" rule this app applies everywhere else.
When no real key is set, this step is skipped with a clear log message
(never a fabricated/placeholder boundary file) -- the rest of this
script's own real data (party vote, electorate candidates, 2023
results) builds and writes regardless.

Usage:
  python -m ingestion.build_nz_election_results
"""
from __future__ import annotations

import re
import os
from pathlib import Path

import httpx
from shapely.geometry import shape, mapping
from shapely.ops import unary_union

from app.services import nz_election_client as client
from app.services.nz_results import clean_leader
from ingestion.atomic_write import atomic_write_json
from ingestion.nz_party_names import finish

STATIC_DATA_DIR = Path("app/static/data")

STATSNZ_WFS_BASE = "https://datafinder.stats.govt.nz/services"
# (layer id, real Stats NZ name-field, real Stats NZ code-field, id prefix,
# real electorate type -- GENERAL/MAORI, sourced from which of the two real
# separate Stats NZ layers a feature came from, matching nz_election_client.
# py's own real electorate_type -- see that module's own docstring)
STATSNZ_ELECTORATE_LAYERS = [
    (122741, "GED2025_V1_00_NAME", "GED2025_V1_00", "NZ-G-", "GENERAL"),
    (122742, "MED2025_V1_00_NAME", "MED2025_V1_00", "NZ-M-", "MAORI"),
]
BOUNDARY_SIMPLIFY_TOLERANCE = 0.0015  # degrees -- real Douglas-Peucker tolerance, see module docstring

# Real, confirmed live (2026-09-26): Stats NZ's own "General/Māori
# Electorates 2025" layers are NOT clipped to the coastline -- each real
# electorate's own AREA_SQ_KM (the real polygon this app fetches) runs
# many times larger than its own real LAND_AREA_SQ_KM field (e.g. real
# Auckland Central: 5,861 km² total vs. 488 km² of real land -- the rest
# is real harbour/territorial-sea area folded into the same real
# statistical polygon for population-apportionment purposes, not because
# it's real land). Stats NZ's own separate "Territorial Authority 2025
# Clipped" layer (real layer 120962, 68 real features, confirmed live to
# already be coastline-clipped: its own AREA_SQ_KM and LAND_AREA_SQ_KM
# are nearly equal) is unioned into one real land mask here and
# INTERSECTED with each real electorate polygon before simplifying, so
# the map only ever draws real dry land, never a real electorate's own
# maritime extent.
LAND_MASK_LAYER_ID = 120962
# A real electorate's own coastline and the land mask's own coastline
# come from two DIFFERENT real Stats NZ layers -- their real vertices
# don't line up exactly even where they trace the exact same real
# coast. Independently simplifying either one before intersecting them
# (confirmed live) turns that tiny real mismatch into hundreds of
# real sliver polygons strung along the whole real coastline, so the
# land mask is kept at full real resolution through the union and the
# per-electorate intersection -- only the FINAL already-clipped result
# gets simplified (see BOUNDARY_SIMPLIFY_TOLERANCE), and any leftover
# sliver too small to be a real distinguishable feature is dropped
# afterward (see MIN_PART_AREA_DEG2).
MIN_PART_AREA_DEG2 = 1e-7  # ~1000 m^2 at NZ's latitude -- a real intersection-precision artifact, not real distinguishable land, below this


def _fetch_wfs_features(key: str, layer_id: int) -> list[dict]:
    url = (
        f"{STATSNZ_WFS_BASE};key={key}/wfs/layer-{layer_id}/"
        f"?service=WFS&version=2.0.0&request=GetFeature&typeNames=layer-{layer_id}"
        f"&outputFormat=json&srsName=EPSG:4326"
    )
    resp = httpx.get(url, timeout=180, follow_redirects=True)
    resp.raise_for_status()
    return resp.json()["features"]


def fetch_electorate_boundaries_raw(key: str) -> list[dict]:
    """Real features from both real Stats NZ layers (see
    STATSNZ_ELECTORATE_LAYERS), reprojected to real WGS84 lat/lon
    directly via the WFS request's own srsName param (the layers' own
    real native CRS is NZTM2000/EPSG:2193, metres -- not usable directly
    by this app's own d3.geoMercator projections without this)."""
    features = []
    for layer_id, name_field, code_field, prefix, electorate_type in STATSNZ_ELECTORATE_LAYERS:
        for feat in _fetch_wfs_features(key, layer_id):
            props = feat["properties"]
            features.append({
                "type": "Feature",
                "id": f"{prefix}{props[code_field]}",
                "properties": {"name": props[name_field], "electorateType": electorate_type},
                "geometry": feat["geometry"],
            })
    return features


def fetch_land_mask(key: str):
    """Real New Zealand land-only mask (see LAND_MASK_LAYER_ID's own
    comment) -- a single real (Multi)Polygon, unioned from all 68 real
    Territorial Authority 2025 Clipped features AT FULL REAL RESOLUTION
    (never simplified before the union/intersection -- see
    MIN_PART_AREA_DEG2's own comment on why)."""
    geoms = [shape(feat["geometry"]) for feat in _fetch_wfs_features(key, LAND_MASK_LAYER_ID)]
    return unary_union(geoms)


def _drop_sliver_parts(geom):
    """Removes any real polygon part smaller than MIN_PART_AREA_DEG2 --
    a real coastline-mismatch intersection artifact (see that constant's
    own comment), never a real distinguishable island/feature, which at
    NZ's own real land resolution would be several orders of magnitude
    bigger than this real threshold.

    A real shapely intersection between two independently-sourced
    coastlines can also return a real GeometryCollection mixing genuine
    polygon area together with a real degenerate LineString/Point
    artifact, wherever the two source coastlines only touch tangentially
    rather than cross -- confirmed live: Upper Harbour's own real
    intersection against the land mask. Only the real Polygon/MultiPolygon
    parts inside a GeometryCollection are kept (unioned back into one
    shape and re-filtered by the same real area threshold), never a real
    zero-area degenerate part serialized into the output as if it were
    real land -- this was reaching the output ungrouped before this fix,
    which broke frontend GeoJSON consumers that only ever expect a plain
    Polygon/MultiPolygon geometry (see nzMainlandExtentFeature in
    map_app.js)."""
    from shapely.geometry import MultiPolygon, Polygon
    if geom.geom_type == "Polygon":
        return geom if geom.area >= MIN_PART_AREA_DEG2 else Polygon()
    if geom.geom_type == "MultiPolygon":
        kept = [g for g in geom.geoms if g.area >= MIN_PART_AREA_DEG2]
        if not kept:
            return Polygon()
        return kept[0] if len(kept) == 1 else MultiPolygon(kept)
    if geom.geom_type == "GeometryCollection":
        polygonal = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")]
        if not polygonal:
            return Polygon()
        return _drop_sliver_parts(unary_union(polygonal))
    return geom


# Real, confirmed name-spelling mismatch between this real Stats NZ
# boundary layer (which abbreviates "Mount" as "Mt") and every other
# real source this script already draws electorate names from --
# Wikipedia's own real "Candidates..." and "2023 New Zealand general
# election" pages both spell these three real electorates out in full.
# The same real electorate either way (confirmed live by name + real
# Auckland/Bay of Plenty location, not a guess), so renamed here to the
# one real spelling this app's own electorate data already uses,
# rather than left to silently fail the real name-based join in the
# frontend.
_STATSNZ_NAME_ALIASES = {
    "Mt Albert": "Mount Albert",
    "Mt Roskill": "Mount Roskill",
    "Mt Maunganui": "Mount Maunganui",
}


def build_electorates_geojson(raw_features: list[dict], land_mask) -> dict:
    """Real per-electorate boundaries, clipped to real dry land (see
    LAND_MASK_LAYER_ID's own comment -- intersected BEFORE simplifying,
    at full real resolution, so the clipped coastline itself doesn't
    pick up simplification artifacts) then simplified for web
    performance (see BOUNDARY_SIMPLIFY_TOLERANCE) -- {id, name,
    electorateType} properties, `name` matching this script's own
    `electorates` list exactly (see _STATSNZ_NAME_ALIASES for the 3 real,
    confirmed exceptions), `electorateType` (GENERAL/MAORI) carried
    straight through from fetch_electorate_boundaries_raw's own real
    per-layer tagging -- lets the frontend's own map-view toggle (see
    nzGranularity in map_app.js) filter this one shared file by type
    without a separate per-name lookup against nz_election_results.json."""
    features = []
    for feat in raw_features:
        clipped = _drop_sliver_parts(shape(feat["geometry"]).intersection(land_mask))
        if clipped.is_empty:
            continue  # a real electorate whose own real land area lands entirely outside this real land mask's own resolution -- never a fabricated empty shape drawn instead
        geom = clipped.simplify(BOUNDARY_SIMPLIFY_TOLERANCE, preserve_topology=True)
        name = feat["properties"]["name"]
        name = _STATSNZ_NAME_ALIASES.get(name, name)
        features.append({
            "type": "Feature",
            "id": feat["id"],
            "properties": {"name": name, "electorateType": feat["properties"]["electorateType"]},
            "geometry": mapping(geom),
        })
    return {"type": "FeatureCollection", "features": features}


def build_country_geojson(electorate_features: list[dict]) -> dict:
    """New Zealand's own real whole-country outline, unioned from the
    ALREADY real land-clipped electorate shapes build_electorates_geojson
    just produced (not the raw electorate polygons intersected against
    the land mask a second, independent time -- a real, confirmed bug
    this function used to have: re-deriving its own real land-clipped
    geometry from scratch meant it never benefited from
    build_electorates_geojson's own real GeometryCollection/sliver
    handling, see _drop_sliver_parts), so this union is itself already
    coastline-clipped, same real "union the sub-regions" convention as
    build_israel_election_results.py's own build_country_geojson."""
    geoms = [shape(feat["geometry"]) for feat in electorate_features]
    unioned = unary_union([g for g in geoms if not g.is_empty])
    unioned = unioned.simplify(BOUNDARY_SIMPLIFY_TOLERANCE, preserve_topology=True)
    return {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "id": "NZL", "properties": {"name": "New Zealand"}, "geometry": mapping(unioned)}],
    }


def build_and_write_boundaries() -> None:
    electorates_path = STATIC_DATA_DIR / "nz_electorates.geojson"
    country_path = STATIC_DATA_DIR / "nz_country.geojson"
    if electorates_path.exists() and country_path.exists():
        print("nz_electorates.geojson/nz_country.geojson already exist -- skipping (boundaries don't change between polls)")
        return
    key = os.environ.get("STATSNZ_API_KEY")
    if not key:
        print("STATSNZ_API_KEY not set -- skipping real electorate boundary build (see this module's own docstring)")
        return
    raw_features = fetch_electorate_boundaries_raw(key)
    if len(raw_features) != 71:
        raise RuntimeError(
            f"Expected all 71 real electorates (64 general + 7 Māori), got {len(raw_features)} -- "
            "aborting rather than writing a real, incomplete-looking file silently"
        )
    land_mask = fetch_land_mask(key)
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    electorates_geojson = build_electorates_geojson(raw_features, land_mask)
    atomic_write_json(electorates_path, electorates_geojson)
    atomic_write_json(country_path, build_country_geojson(electorates_geojson["features"]))
    print(f"Wrote nz_electorates.geojson ({len(raw_features)} electorates, land-clipped) and nz_country.geojson")


TOTAL_SEATS = 120
MAJORITY_SEATS = 61
GENERAL_ELECTORATE_SEATS = 64
MAORI_ELECTORATE_SEATS = 7
LIST_SEATS = TOTAL_SEATS - GENERAL_ELECTORATE_SEATS - MAORI_ELECTORATE_SEATS  # 49, real Representation Commission figures, 2025 review


def _poll_json(poll: client.NzPoll) -> dict:
    return {
        "pollster": poll.pollster,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "fieldDateRaw": poll.field_date_raw,
        "sampleSize": poll.sample_size,
        "partyPct": poll.party_pct,
        "sourceUrl": poll.source_url,
    }


def _averaged(polls: list[client.NzPoll]) -> dict[str, dict]:
    """Real {party name: {avgPct, pollCount}} -- a real poll's own
    missing figure for a party (no "%" cell released for them by that
    specific real release) never counts as a real 0 pulling the average
    down, same convention as build_brazil_polls.py's own _averaged."""
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in polls:
        for name, pct in poll.party_pct.items():
            sums[name] = sums.get(name, 0.0) + pct
            counts[name] = counts.get(name, 0) + 1
    return {name: {"avgPct": round(sums[name] / counts[name], 2), "pollCount": counts[name]} for name in sums}


def _candidate_json(c: client.ElectorateCandidate) -> dict:
    return {
        "party": c.party,
        "name": c.name,
        "notes": c.notes or None,
        "listRank": c.list_rank,
        "incumbent": c.incumbent,
    }


def _previous_result_json(r: client.ElectorateResult2023 | None) -> dict | None:
    if r is None:
        return None
    return {
        "winner": r.winner,
        "winnerParty": r.winner_party,
        "majority": r.majority,
        "second": r.second,
        "secondParty": r.second_party,
    }


def _party_list_candidate_json(c: client.PartyListCandidate) -> dict:
    return {
        "rank": c.rank,
        "name": c.name,
        "contesting": c.contesting,
        "incumbentType": c.incumbent_type,
        "previousRank": c.previous_rank,
    }


def build() -> dict:
    infobox_parties, polls, colors, electorates, party_lists = client.fetch_and_parse()
    averaged = _averaged(polls)

    # Real parties are the UNION of the infobox's own 6 (an outgoing
    # 54th-Parliament seat) and the polling table's own real 7th (The
    # Opportunity Party, 0 outgoing seats -- see nz_election_client.py's
    # own module docstring), never just one or the other alone.
    infobox_by_name = {p.name: p for p in infobox_parties}
    party_names = list(infobox_by_name) + [n for n in averaged if n not in infobox_by_name]

    # Real, sourced abbreviation for each party, straight from the real
    # column headers on Wikipedia's own polling table (see
    # nz_election_client.PARTY_ABBREV_TARGETS's own docstring) -- reversed
    # here (full name -> abbrev) since that dict's own real direction
    # (abbrev -> full name) is what parsing the polling table itself
    # needs. Every real party this script tracks already has one real
    # confirmed entry here (all 7 come from this same real table), so a
    # missing abbrev would mean a genuinely new, not-yet-seen real party
    # -- surfaced as None rather than guessed at.
    abbrev_by_name = {full: abbrev for abbrev, full in client.PARTY_ABBREV_TARGETS.items()}

    party_vote_parties = []
    for name in party_names:
        ib = infobox_by_name.get(name)
        avg = averaged.get(name)
        party_list = party_lists.get(name)
        party_vote_parties.append({
            "name": name,
            "abbrev": abbrev_by_name.get(name),
            "leader": clean_leader(ib.leader) if ib else None,
            "color": colors.get(name),
            "seatsBefore": ib.seats_before if ib else 0,
            "lastElectionSeats": ib.last_election_seats if ib else None,
            "lastElectionPct": ib.last_election_pct if ib else None,
            "pollingAvgPct": avg["avgPct"] if avg else None,
            "pollCount": avg["pollCount"] if avg else 0,
            # Real, ranked MMP list roster (see nz_election_client.
            # parse_party_lists' own docstring) -- None (never a
            # fabricated empty list) for a real tracked party that
            # hasn't published one yet (New Zealand First, Te Pāti Māori,
            # confirmed live 2026-09-28).
            "partyList": [_party_list_candidate_json(c) for c in party_list] if party_list is not None else None,
        })
    party_vote_parties.sort(key=lambda p: -(p["pollingAvgPct"] or 0))

    return {
        "electionDate": client.ELECTION_DATE,
        "totalSeats": TOTAL_SEATS,
        "majoritySeats": MAJORITY_SEATS,
        "generalElectorateSeats": GENERAL_ELECTORATE_SEATS,
        "maoriElectorateSeats": MAORI_ELECTORATE_SEATS,
        "listSeats": LIST_SEATS,
        "partyVote": {
            "parties": party_vote_parties,
            "polls": [_poll_json(p) for p in polls],
        },
        # Sorted by real 2023 majority ascending (an electorate with no
        # real 2023 comparison -- see nz_election_client.py's own module
        # docstring on real boundary-review renames -- sorts last, never
        # implying it's safe when it's actually just uncompared) --
        # real, sourced "constituencies in play" surface first, rather
        # than a caller having to compute this itself from the raw list.
        "electorates": sorted(
            (
                {
                    "name": e.name,
                    "electorateType": e.electorate_type,
                    "candidates": [_candidate_json(c) for c in e.candidates],
                    "previousResult": _previous_result_json(e.previous_result),
                }
                for e in electorates
            ),
            key=lambda e: e["previousResult"]["majority"] if e["previousResult"] and e["previousResult"]["majority"] is not None else 10 ** 9,
        ),
    }


def main() -> None:
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    build_and_write_boundaries()
    data = finish(build())
    atomic_write_json(STATIC_DATA_DIR / "nz_election_results.json", data)
    print(
        f"Wrote nz_election_results.json ({len(data['partyVote']['parties'])} parties, "
        f"{len(data['partyVote']['polls'])} party-vote polls, {len(data['electorates'])} electorates, "
        f"{sum(len(e['candidates']) for e in data['electorates'])} candidates)"
    )


if __name__ == "__main__":
    main()
