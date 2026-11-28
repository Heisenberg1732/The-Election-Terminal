"""Builds Sweden's static Riksdag (parliament) election data files, the
same "static/data/*.json + *.geojson, fetched directly by the frontend"
convention Denmark/Malta/Hungary/etc. already use (see app/static/js/
map_app.js's fetchDenmarkResults/fetchDenmarkGeojson for the reuse
pattern this mirrors) rather than the US's live DB-backed pipeline --
appropriate here since, unlike the US's paid/licensed feeds, Sweden's
own real result files (see app/services/sweden_client.py) are simple
enough to reduce to a small static snapshot on every run.

Produces:
  - app/static/data/sweden_results.json -- real per-valkrets (constituency)
    vote totals/percentages by party, keyed by valkrets code "01".."29",
    PLUS (updated finding -- see sweden_client.py's own module docstring)
    each valkrets's own real preliminary seat distribution: `seats`, a
    real per-party breakdown of antalFastaMandat (fixed constituency
    seats, allocated via modified Sainte-Laguë within just this valkrets)
    and antalUtjamningsmandat (nationwide leveling seats, each one real
    and already assigned to a specific valkrets by Valmyndigheten's own
    system -- not a national-only pool), straight from Valmyndigheten's
    own live mandatfordelning file -- never recomputed client-side.
    Still real, still "preliminary" (meta.rakningstillfalle) until the
    final certified count replaces it -- same as every vote total in
    this file. `fastaMandat` (each valkrets's own fixed seat COUNT, a
    population-based constant set before the election, not a result) is
    kept separately, as before.
  - app/static/data/sweden_districts.geojson -- real valkrets boundaries,
    built by dissolving Sweden's real 290 kommun (municipality) boundaries
    (from the swemaps package, itself sourced from Statistics Sweden/
    Lantmateriet) using each municipality's own real kretskod assignment
    -- read live from Valmyndigheten's own current-election precinct data
    (app/services/sweden_client.py's aggregate_by_valkrets input), not a
    hand-typed or Wikipedia-sourced mapping, so a future redrawn valkrets
    needs no code change here.
  - app/static/data/sweden_party_colors.json -- real official party hex
    colors (Valmyndigheten's own fargkod field), keyed by full party name.
  - app/static/data/sweden_country.geojson -- Sweden's own real whole-
    country outline, the SAME real swemaps-derived land mask
    sweden_districts.geojson's own 29 valkrets shapes dissolve out of
    (see build_country_geojson) -- used for map_app.js's own
    renderSwedenSilhouette so the flat outline shown the instant Sweden
    is clicked is pixel-consistent with the same real outline that then
    visibly subdivides into the 29 valkretsar, rather than the app's own
    generic (and visibly different) world_countries_detailed.geojson.
  - app/static/data/sweden_precincts.geojson -- real valdistrikt (precinct)
    boundaries, one level inside a valkrets (the same "county inside a
    state" drill-down the US map already has) -- straight from
    Valmyndigheten's own real "valdistrikt-riket-2026.zip" (see
    build_precincts_geojson), not derived/dissolved like the coarser
    valkrets boundaries above.
  - app/static/data/sweden_precinct_results.json -- each real precinct's
    own real vote result, keyed by its real 8-digit valdistriktskod (see
    app/services/sweden_client.py's precinct_results).

Usage:
  python -m ingestion.build_sweden_results
"""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path

import geopandas as gpd
import httpx
import swemaps
from shapely.geometry import MultiPolygon

from ingestion.atomic_write import atomic_write_json
from shapely.geometry.polygon import orient

from app.services import sweden_client

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

# Valmyndigheten's own real, national valdistrikt (precinct) boundary
# file -- confirmed live: a single 2026-vintage GeoJSON (SWEREF99 TM,
# EPSG:3006), covering all 6,312 real geographic precincts, linked from
# Valmyndigheten's own real raw-data index page for the 2026 election
# (https://www.val.se/valresultat-och-statistik/statistik-och-data/radata-val-2026).
PRECINCTS_ZIP_URL = "https://www.val.se/download/18.332cf48819bd61ac1513889/1785491689960/valdistrikt-riket-2026.zip"


def _valkrets_metadata_from_mandatfordelning(mandat: dict) -> dict[str, dict]:
    """Real {code: {"name":..., "fastaMandat":...}} for all 29 valkretsar,
    straight from Valmyndigheten's own mandatfordelning file's
    valkretsLista (see sweden_client's module docstring: this is real,
    population-based, and fixed for the cycle -- not a vote result)."""
    out = {}
    for vk in mandat["valomrade"]["valkretsLista"]:
        out[vk["kod"]] = {"name": vk["namnValkrets"], "fastaMandat": vk["totaltAntalFastaMandat"]}
    return out


async def _fetch_live() -> tuple[dict, dict, str]:
    """(rostfordelning JSON, mandatfordelning JSON, the real zip path used)
    -- one real live fetch of Valmyndigheten's own current nationwide
    Riksdag zip, which carries both files together (see sweden_client's
    own docstring for why this single fetch gives both national and
    per-valkrets grain)."""
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        index_text = await sweden_client.fetch_index(client)
        if index_text is None:
            raise RuntimeError("Real Valmyndigheten index not reachable -- aborting, not guessing")
        rd_zip_path = sweden_client.find_rd_zip_path(index_text)
        if rd_zip_path is None:
            raise RuntimeError("No real nationwide RD result file listed yet -- aborting, not guessing")
        zip_bytes = await sweden_client.fetch_rd_zip(client, rd_zip_path)
        if zip_bytes is None:
            raise RuntimeError(f"Real RD zip {rd_zip_path!r} listed but not fetchable -- aborting, not guessing")

    rostfordelning = sweden_client.extract_rostfordelning(zip_bytes)
    if rostfordelning is None:
        raise RuntimeError("Real RD zip carried no rostfordelning JSON -- aborting, not guessing")

    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        mandat_name = next(n for n in zf.namelist() if "mandatfordelning" in n and n.endswith(".json"))
        mandatfordelning = json.loads(zf.read(mandat_name).decode("utf-8"))

    return rostfordelning, mandatfordelning, rd_zip_path


def _seat_entries(seats: list[sweden_client.PartySeats], party_colors: dict[str, str]) -> list[dict]:
    """Real PartySeats rows -> JSON, joined against party_colors (built
    from the real fargkod each party's own VOTE rows already carry --
    mandatfordelning's own partiLista has no color field of its own)."""
    return [
        {
            "shortName": s.short_name, "name": s.name, "color": party_colors.get(s.name),
            "fixedSeats": s.fixed_seats, "levelingSeats": s.leveling_seats,
            "totalSeats": s.total_seats, "seatChange": s.seat_change,
        }
        for s in seats
    ]


def build_results_json(
    valkrets_results: dict[str, sweden_client.ValkretsResult],
    valkrets_meta: dict[str, dict],
    national_meta: dict,
    national_parties: list[dict],
    valkrets_seats: dict[str, list[sweden_client.PartySeats]],
    national_seats: list[sweden_client.PartySeats],
    national_seat_totals: dict,
    party_colors: dict[str, str],
) -> dict:
    out = {}
    for code in sweden_client.ALL_VALKRETS_CODES:
        meta = valkrets_meta.get(code, {})
        result = valkrets_results.get(code)
        seats = valkrets_seats.get(code, [])
        out[code] = {
            "name": meta.get("name", result.name if result else code),
            "fastaMandat": meta.get("fastaMandat"),
            "totalVotes": result.total_votes if result else 0,
            "precinctsCounted": result.precincts_counted if result else 0,
            "precinctsTotal": result.precincts_total if result else 0,
            "parties": [
                {
                    "shortName": p.short_name, "name": p.name, "color": p.color,
                    "votes": p.votes, "pct": round(p.pct, 2),
                }
                for p in (result.parties if result else [])
            ],
            "seats": _seat_entries(seats, party_colors),
        }
    return {
        "meta": national_meta,
        "national": {
            "parties": national_parties,
            "seats": _seat_entries(national_seats, party_colors),
            **national_seat_totals,
        },
        "valkretsar": out,
    }


def national_party_rollup(mandatfordelning: dict) -> list[dict]:
    """Sweden's real, already-aggregated NATIONAL vote rollup -- straight
    from Valmyndigheten's own valomrade-level rostfordelning (the same
    real per-party vote counts the national "Riket" total is built from),
    never summed client-side from the 29 valkretsar (which would just be
    recomputing the exact same real number Valmyndigheten already
    publishes, with more chances to drift from it)."""
    parti_roster = ((mandatfordelning["valomrade"].get("rostfordelning") or {}).get("rosterPaverkaMandat") or {}).get("partiRoster") or []
    total = sum(int(p.get("antalRoster") or 0) for p in parti_roster)
    parties = [
        {
            "shortName": p.get("partiforkortning"), "name": p.get("partibeteckning"),
            "color": p.get("fargkod"), "votes": int(p.get("antalRoster") or 0),
            "pct": round(100.0 * int(p.get("antalRoster") or 0) / total, 2) if total else 0.0,
        }
        for p in parti_roster
    ]
    parties.sort(key=lambda p: -p["votes"])
    return parties


def build_districts_geojson(kommun_to_krets: dict[str, str], valkrets_meta: dict[str, dict]) -> dict:
    kommun_path = swemaps.get_path("kommun")
    kommuner = gpd.read_parquet(kommun_path)
    kommuner["kretskod"] = kommuner["kommun_kod"].map(kommun_to_krets)
    unmatched = kommuner[kommuner["kretskod"].isna()]
    if len(unmatched):
        raise RuntimeError(
            f"{len(unmatched)} real Swedish kommun(er) have no real kretskod from the live feed "
            f"-- aborting, not guessing: {unmatched['kommun'].tolist()}"
        )
    dissolved = kommuner.dissolve(by="kretskod").reset_index()
    features = []
    for _, row in dissolved.iterrows():
        code = row["kretskod"]
        meta = valkrets_meta.get(code, {})
        features.append({
            "type": "Feature",
            "id": code,
            "properties": {"code": code, "name": meta.get("name", code)},
            "geometry": json.loads(gpd.GeoSeries([row.geometry], crs=4326).simplify(0.001, preserve_topology=True).to_json())["features"][0]["geometry"],
        })
    return {"type": "FeatureCollection", "features": features}


def build_country_geojson() -> dict:
    """Real whole-of-Sweden outline -- the exact same real land mask
    build_precincts_geojson clips precincts against (_sweden_land_mask,
    all 290 real kommun boundaries unioned), simplified the same way as
    build_districts_geojson's own valkrets shapes above. Used for
    map_app.js's renderSwedenSilhouette (the flat, undivided view shown
    the instant Sweden is clicked, before "Riksdag General Election" is
    also clicked) so that real outline is pixel-consistent with the same
    real outline that then visibly subdivides into the 29 real
    valkretsar -- previously renderSwedenSilhouette instead reused the
    app's own generic world_countries_detailed.geojson (a different,
    lower-detail real source: 78.51 sq. deg., 22 real parts, vs. this
    file's own 77.11 sq. deg., confirmed directly), which visibly did not
    line up with the valkrets map show a moment later."""
    land_mask = _sweden_land_mask()
    simplified = gpd.GeoSeries([land_mask], crs=4326).simplify(0.001, preserve_topology=True).iloc[0]
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "SWE",
            "properties": {"name": "Sweden"},
            "geometry": json.loads(gpd.GeoSeries([simplified], crs=4326).to_json())["features"][0]["geometry"],
        }],
    }


def build_party_colors(valkrets_results: dict[str, sweden_client.ValkretsResult]) -> dict[str, str]:
    colors: dict[str, str] = {}
    for result in valkrets_results.values():
        for p in result.parties:
            if p.color and p.name not in colors:
                colors[p.name] = p.color
    return colors


def _rewind_for_d3(geom):
    """d3-geo's own antimeridian-preclip pipeline (active by default for
    every projection map_app.js uses, including plain Mercator) determines
    a ring's inside/outside by its winding, using the SPHERICAL
    convention -- which, plotted flat (x=lon, y=lat), is the OPPOSITE of
    the plain-planar CCW-exterior winding RFC7946 itself specifies and
    Valmyndigheten's own raw file uses. Left unrewound, d3.geoPath renders
    a real (small, correct) precinct shape PLUS a giant spurious "frame"
    rectangle covering the whole map -- confirmed directly: reproduced
    standalone with d3-geo against this exact file, then fixed by forcing
    sign=-1.0 (still a real, valid, equivalent polygon -- same points,
    same real boundary -- just re-wound the direction d3 needs). Sweden's
    own valkrets boundaries (build_districts_geojson above) never showed
    this bug only because geopandas's own dissolve() happens to already
    emit CW exterior rings; this file is built directly from
    Valmyndigheten's own raw (CCW, spec-compliant) source instead, so
    needs this explicit fix."""
    if geom.geom_type == "Polygon":
        return orient(geom, sign=-1.0)
    if geom.geom_type == "MultiPolygon":
        return MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])
    return geom


def _sweden_land_mask():
    """Real Swedish land extent -- all 290 real kommun boundaries (from
    swemaps, the same real source build_districts_geojson above already
    uses) unioned into one shape. Confirmed tight/land-only, not padded
    into open water: swemaps's own Gotland kommun polygon area (~3111 km2)
    already matches Gotland's real ~3110 km2 land area almost exactly.
    Used to clip each precinct's own raw geometry in
    build_precincts_geojson -- Valmyndigheten's own raw valdistrikt file,
    unlike this kommun data, extends precinct boundaries out into open
    water in long administrative "sector" slices (each precinct's own
    share of its kommun's adjacent sea territory) -- real per
    Valmyndigheten's own convention, but not real LAND, so not something
    a viewer should read as this precinct's own inhabited shape."""
    kommun_path = swemaps.get_path("kommun")
    kommuner = gpd.read_parquet(kommun_path)
    return kommuner.union_all()


async def build_precincts_geojson() -> dict:
    """Real per-valdistrikt (precinct) boundaries, straight from
    Valmyndigheten's own PRECINCTS_ZIP_URL -- clipped to Sweden's real
    land extent (see _sweden_land_mask -- removes the real but
    non-land "maritime sector" portion of each precinct's own raw
    shape) and simplified for web display (finer tolerance than
    build_districts_geojson's own kommun-dissolve above, since a
    precinct is a far smaller real unit than a whole valkrets).
    Reprojected from the file's own real SWEREF99 TM (EPSG:3006) to
    WGS84 -- confirmed directly against the raw GeoJSON's own "crs"
    member before trusting it, rather than assuming. Rewound for d3
    (see _rewind_for_d3) after simplifying, since simplify() can itself
    flip a ring's winding."""
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
        resp = await client.get(PRECINCTS_ZIP_URL, headers=sweden_client.HEADERS)
        resp.raise_for_status()
        zip_bytes = resp.content

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        geojson_name = next(n for n in zf.namelist() if n.endswith(".geojson"))
        raw_bytes = zf.read(geojson_name)

    gdf = gpd.read_file(io.BytesIO(raw_bytes))
    gdf = gdf.set_crs(3006, allow_override=True).to_crs(4326)

    land_mask = _sweden_land_mask()

    features = []
    for _, row in gdf.iterrows():
        code = row["Valdistriktskod"]
        clipped = row.geometry.intersection(land_mask)
        if clipped.is_empty:
            # A real precinct whose own shape happens to fall entirely
            # outside this land mask (e.g. a small island the kommun
            # layer's own simplification dropped) -- keep its real
            # unclipped shape rather than losing it from the map.
            clipped = row.geometry
        simplified = gpd.GeoSeries([clipped], crs=4326).simplify(0.0004, preserve_topology=True).iloc[0]
        geometry = _rewind_for_d3(simplified)
        features.append({
            "type": "Feature",
            "id": code,
            "properties": {
                "code": code,
                "name": row["Valdistriktsnamn"],
                "kretskod": row["Riksdagsvalkretskod"],
            },
            "geometry": json.loads(gpd.GeoSeries([geometry], crs=4326).to_json())["features"][0]["geometry"],
        })
    return {"type": "FeatureCollection", "features": features}


def build_precinct_results_json(precincts: dict[str, sweden_client.PrecinctResult]) -> dict:
    return {
        code: {
            "name": p.name,
            "kretskod": p.kretskod,
            "registeredVoters": p.registered_voters,
            "totalVotes": p.total_votes,
            "turnoutPct": p.turnout_pct,
            "reportingTime": p.reporting_time,
            "parties": [
                {
                    "shortName": party.short_name, "name": party.name, "color": party.color,
                    "votes": party.votes, "pct": round(party.pct, 2),
                }
                for party in p.parties
            ],
        }
        for code, p in precincts.items()
    }


async def build_and_write_all() -> dict:
    """Fetches Valmyndigheten's current live data and rewrites every real
    Sweden static data file (sweden_results.json, sweden_party_colors.json,
    sweden_precinct_results.json, and -- only the first time, see each
    one's own already-exists check below -- sweden_districts.geojson/
    sweden_precincts.geojson). Returns the real national meta dict
    (rakningstillfalle, senasteUppdateringstid, antalValdistriktRaknade,
    antalValdistriktSomSkaRaknas) so a caller (see
    app/services/sweden_updater.py, the recurring live-refresh loop) can
    decide its own next real polling interval from it -- tighter while
    rakningstillfalle == "preliminar" (still counting on election night),
    looser once "slutlig" (final, certified)."""
    print("Fetching Valmyndigheten's real, live nationwide Riksdag result file...")
    rostfordelning, mandatfordelning, rd_zip_path = await _fetch_live()
    print(f"  using {rd_zip_path}")
    valkrets_results, national_meta = sweden_client.aggregate_by_valkrets(rostfordelning)
    print(f"  {national_meta['antalValdistriktRaknade']} of {national_meta['antalValdistriktSomSkaRaknas']} precincts counted "
          f"as of {national_meta['senasteUppdateringstid']} ({national_meta['rakningstillfalle']})")

    valkrets_meta = _valkrets_metadata_from_mandatfordelning(mandatfordelning)
    national_parties = national_party_rollup(mandatfordelning)
    party_colors = build_party_colors(valkrets_results)

    valkrets_seats_map = sweden_client.valkrets_seats(mandatfordelning)
    national_seats_list = sweden_client.national_seats(mandatfordelning)
    national_seat_totals = sweden_client.national_seat_totals(mandatfordelning)
    print(f"  real preliminary mandate distribution: {national_seat_totals['totalFastaMandat']} fixed + "
          f"{national_seat_totals['totalUtjamningsMandat']} leveling = {national_seat_totals['totalMandat']} total seats")

    results_json = build_results_json(
        valkrets_results, valkrets_meta, national_meta, national_parties,
        valkrets_seats_map, national_seats_list, national_seat_totals, party_colors,
    )
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_json(STATIC_DATA_DIR / "sweden_results.json", results_json)
    print(f"Wrote sweden_results.json ({len(results_json['valkretsar'])} valkretsar)")

    atomic_write_json(STATIC_DATA_DIR / "sweden_party_colors.json", party_colors)
    print(f"Wrote sweden_party_colors.json ({len(party_colors)} parties)")

    districts_path = STATIC_DATA_DIR / "sweden_districts.geojson"
    if not districts_path.exists():
        print("Building real valkrets boundaries (dissolving 290 real kommun boundaries by live kretskod)...")
        # Real kommun -> kretskod mapping, straight from this same live
        # precinct data (see sweden_client.aggregate_by_valkrets's own
        # per-precinct loop) -- rebuilt here from the raw precinct list
        # rather than threading it out of aggregate_by_valkrets, which
        # only keeps the already-aggregated valkrets-level result.
        kommun_to_krets = {}
        for p in rostfordelning.get("valdistrikt") or []:
            if p.get("kommunkod") and p.get("kretskod"):
                kommun_to_krets[p["kommunkod"]] = p["kretskod"]
        geojson = build_districts_geojson(kommun_to_krets, valkrets_meta)
        atomic_write_json(districts_path, geojson)
        print(f"Wrote sweden_districts.geojson ({len(geojson['features'])} valkretsar)")
    else:
        print("sweden_districts.geojson already exists -- skipping (boundaries don't change between polls)")

    country_path = STATIC_DATA_DIR / "sweden_country.geojson"
    if not country_path.exists():
        print("Building real whole-of-Sweden outline (same land mask as the valkrets boundaries above)...")
        country_geojson = build_country_geojson()
        atomic_write_json(country_path, country_geojson)
        print("Wrote sweden_country.geojson")
    else:
        print("sweden_country.geojson already exists -- skipping (boundaries don't change between polls)")

    precincts_path = STATIC_DATA_DIR / "sweden_precincts.geojson"
    if not precincts_path.exists():
        print("Fetching real valdistrikt (precinct) boundaries from Valmyndigheten (one-time, ~28MB)...")
        precincts_geojson = await build_precincts_geojson()
        atomic_write_json(precincts_path, precincts_geojson)
        print(f"Wrote sweden_precincts.geojson ({len(precincts_geojson['features'])} precincts)")
    else:
        print("sweden_precincts.geojson already exists -- skipping (boundaries don't change between polls)")

    precinct_results = sweden_client.precinct_results(rostfordelning)
    precinct_results_json = build_precinct_results_json(precinct_results)
    atomic_write_json(STATIC_DATA_DIR / "sweden_precinct_results.json", precinct_results_json)
    counted = sum(1 for p in precinct_results.values() if p.parties)
    print(f"Wrote sweden_precinct_results.json ({counted} of {len(precinct_results_json)} real precincts counted)")

    return national_meta


async def main() -> None:
    await build_and_write_all()


if __name__ == "__main__":
    asyncio.run(main())
