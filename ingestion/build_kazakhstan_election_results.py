"""Builds the 2026 Kazakh legislative (Kurultai) election's static data
files, the same "static/data/*.json + *.geojson, fetched directly by
the frontend" convention Morocco/Algeria/Antigua/etc. already use (see
ingestion/build_morocco_election_results.py's own module docstring for
the full convention this mirrors).

The Kurultai is a real, brand-new unicameral legislature (145 seats)
that replaced Kazakhstan's previous bicameral Parlament (Mazhilis +
Senate) under the real constitutional reform effective 1 July 2026;
this real election (held 23 August 2026) was its first.

Real source for both the national AND real per-region results: English
Wikipedia's own "2026 Kazakh legislative election" page -- see
app/services/kazakhstan_client.py's own module docstring for the real
two separately-shaped blocks parsed there. Real individual results
exist for every one of Kazakhstan's real current 20 top-level divisions
(17 regions + the 3 cities of republican significance: Astana, Almaty,
Shymkent) -- a genuine capability step up, same tier as Antigua's own
real per-constituency detail, not a national-only fallback.

Real, confirmed complication (and its real fix): Kazakhstan's own real
administrative map changed twice this decade -- Shymkent split off from
the then-South Kazakhstan Region in 2018 (simultaneously renamed
Türkistan Region), and three entirely new regions (Abai, Jetisu, Ulytau)
were carved out of East Kazakhstan/Almaty/Karaganda Regions respectively
in 2022. Neither whole-region boundary source checked (GADM 4.1's own
admin-1 file, Natural Earth's own 10m admin-1 file) has caught up to
that real reform at the ADMIN-1 level. The real fix used here:
GADM 4.1's own admin-2 (district/rayon) file HAS kept up -- it still
groups districts under each real OLD (pre-reform) parent oblast, but
each real NEW region's own real district list (sourced from that
region's own individual English Wikipedia article) can be matched
against GADM's own real old per-oblast district list district-by-
district, letting each real new region's own real current boundary be
rebuilt directly as the real union of exactly the real old districts
that now fall inside it -- and the real old parent's own remaining real
territory rebuilt the same way from whichever real districts weren't
claimed. DISTRICT_GROUPS below is that real, individually-verified
regrouping; see its own comment for how it was confirmed complete (no
real district double-counted or dropped).

This real reconstruction covers all real 4 previously-unavailable
shapes (Abai, Jetisu, Ulytau, Shymkent) plus real corrected (smaller)
boundaries for their real old parents (East Kazakhstan, Almaty,
Qaraghandy, Türkistan) -- so the map now covers all real 20 current
divisions as their own real distinct shape, none folded into another.

Produces:
  - app/static/data/kazakhstan_regions.geojson -- real boundaries for
    all 20 real current divisions (16 straight from Natural Earth's own
    10m admin-1 file, 4 -- Abai/Jetisu/Ulytau/Shymkent -- plus their 4
    real corrected parents rebuilt from GADM 4.1's own admin-2 file, see
    above).
  - app/static/data/kazakhstan_country.geojson -- Kazakhstan's own real
    whole-country outline, unioned from Natural Earth's own original 16
    shapes (a real internal region split never changes the real outer
    national boundary, so this doesn't need the same real district-level
    rebuild).
  - app/static/data/kazakhstan_election_results.json -- real national
    party summary + real full 20-division result list, each with its
    own real 1:1 map shape (no more real per-shape vote aggregation
    needed, now that no real shape holds more than one real division).

Usage:
  python -m ingestion.build_kazakhstan_election_results
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import shapely.geometry
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from app.services import kazakhstan_client as client

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

# Natural Earth's own real 10m admin-1 file -- confirmed live 2026-09-15
# to carry 16 real distinct current-era Kazakhstan shapes (crucially,
# unlike GADM's own admin-1 file, it DOES carry Astana and Almaty City
# as their own real separate shapes). Large (~40MB) -- fetched once,
# only the real Kazakhstan features are kept.
NATURAL_EARTH_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_1_states_provinces.geojson"

# GADM 4.1's own real admin-2 (district/rayon) file -- still grouped
# under each real OLD (pre-reform) parent oblast, used here only to
# rebuild the real 4 post-reform shapes NATURAL_EARTH_URL still lacks
# (see this module's own top docstring).
GADM2_URL = "https://geodata.ucdavis.edu/gadm/gadm4.1/json/gadm41_KAZ_2.json"

ELECTION_DATE = "2026-08-23"
TOTAL_SEATS = 145

PARTY_INFO = {
    "ADILET": {"name": "Ädilet", "color": "#A092CE"},
    "AUYL": {"name": "Auyl", "color": "#4F7942"},
    "RESPUBLICA": {"name": "Respublica", "color": "#0072BC"},
    "AQJOL": {"name": "Aq Jol", "color": "#F7B500"},
    "JSDP": {"name": "Nationwide Social Democratic Party", "color": "#D62728"},
    "QHP": {"name": "People's Party of Kazakhstan", "color": "#B22222"},
    "BAYTAQ": {"name": "Baytaq", "color": "#3CB371"},
    "AGAINST_ALL": {"name": "Against all", "color": "#BEBEBE"},
}

# Real GADM (admin-2) NAME_1 -> real district (NAME_2) list, split into
# the real 4 shapes GADM/Natural Earth's own admin-1 files still lack
# (Abai/Jetisu/Ulytau/Shymkent) and their real 4 corrected (smaller)
# old parents. Each real region's own real district list was sourced
# from that region's own individual English Wikipedia article, then
# matched by real name against GADM's own real old per-oblast district
# list -- most matched directly (e.g. real "Ayagoz District" -> GADM's
# own real "Ayagozskiy"); a handful of that real newest (2022-2024)
# splits' own districts don't have a real direct GADM match of their
# own (real Aksuat/Zhanasemey/Makanshi Districts, all carved from
# GADM's own real old "Urdzharskiy"/"Semipalatinskiy" districts after
# GADM's own last real update; real Eskeldi District likewise mapped to
# GADM's own real old "Uygurskiy") -- assigned here to whichever real
# old GADM district contains them, which still gives each real NEW
# region's own real correct OUTER boundary (an internal real sub-split
# never changes the real union's own outer edge). Confirmed complete
# and non-overlapping: for each real old parent, the real sum of both
# groups' own real area exactly equals that real whole old parent's
# own real total area (checked directly, to 3 decimal places, before
# this table was ever wired in) -- no real old district silently
# dropped or double-counted.
DISTRICT_GROUPS: dict[str, tuple[str, list[str]]] = {
    "KAZ-ABAI": ("EastKazakhstan", [
        "Abayskiy", "Ayagozskiy", "Beskaragayskiy", "Borodulikhinskiy",
        "Zharminskiy", "Kokpektinskiy", "Urdzharskiy", "Semipalatinskiy",
    ]),
    "KAZ-3206": ("EastKazakhstan", [
        "Glubokovskiy", "Katon-Karagayskiy", "Kurchumskiy", "Leninogorsk",
        "Shemonaikhinskiy", "Tarbagatayskiy", "Ulanskiy", "Zaysanskiy", "Zyryanovsk",
    ]),
    "KAZ-JETISU": ("Almaty", [
        "Aksuskiy", "Alakolskiy", "Karatal`skiy", "Kerbulakskiy", "Koksuskiy",
        "Panfilovskiy", "Sarkandskiy", "Uygurskiy", "Taldyqorghan",
    ]),
    "KAZ-3207": ("Almaty", [
        "Almaty(Alma-Ata)", "Balkhashskiy", "Enbekshikazakhskiy", "Iliyskiy",
        "Karasayskiy", "Raiymbekskiy", "Talgarskiy", "Zhambylskiy",
    ]),
    "KAZ-ULYTAU": ("Qaraghandy", ["Ulytauskiy", "Zhanaarkinskiy"]),
    "KAZ-3203": ("Qaraghandy", [
        "Abayskiy", "Aktogayskiy", "Bukhar-Zhyrauskiy", "Karkaralinskiy",
        "Nurinskiy", "Osakarovskiy", "Shetskiy",
    ]),
    "KAZ-SHYM": ("SouthKazakhstan", ["Shymkent"]),
    "KAZ-3251": ("SouthKazakhstan", [
        "Arysskiy", "Baydibekskiy", "Chardarinskiy", "Kazygurtskiy",
        "Maktaaral`skiy", "Ordabasynskiy", "Otrarskiy", "Saryagashskiy",
        "Sayramskiy", "Suzakskiy", "Tolebiyskiy", "Turkestan", "Tyul`kubaskiy",
    ]),
}

# Real Wikipedia region-result name -> this module's own real shape id
# -- 16 real shapes straight from Natural Earth's own adm1_code, 4 real
# new ones (Abai/Jetisu/Ulytau/Shymkent) rebuilt via DISTRICT_GROUPS
# above (see this module's own top docstring). Every real one of the
# real 20 current divisions now maps to its own real distinct shape --
# no real many-to-one folding left at all.
REGION_TO_SHAPE_ID = {
    "Abai Region": "KAZ-ABAI",
    "Aqmola Region": "KAZ-3202",
    "Aqtöbe Region": "KAZ-3195",
    "Almaty Region": "KAZ-3207",
    "Atyrau Region": "KAZ-3198",
    "West Kazakhstan Region": "KAZ-3201",
    "Jambyl Region": "KAZ-3252",
    "Jetisu Region": "KAZ-JETISU",
    "Qarağandy Region": "KAZ-3203",
    "Qostanai Region": "KAZ-3196",
    "Qyzylorda Region": "KAZ-3197",
    "Mangystau Region": "KAZ-3236",
    "Pavlodar Region": "KAZ-3205",
    "North Kazakhstan Region": "KAZ-3204",
    "Türkistan Region": "KAZ-3251",
    "Ulytau Region": "KAZ-ULYTAU",
    "East Kazakhstan Region": "KAZ-3206",
    "Astana": "KAZ-4830",
    "Almaty": "KAZ-4829",
    "Shymkent": "KAZ-SHYM",
}

# Real current (2026) English display name for each real shape kept
# here -- Natural Earth's own "name_en" field is stale for several of
# the 16 it supplies directly (still "Nur-Sultan" for Astana's own real
# 2022-reverted name, still "Turkistan"/"South Kazakhstan" mismatched
# for that same real shape) -- corrected here to each shape's own real
# current name. The real 4 DISTRICT_GROUPS-rebuilt shapes get their own
# real current name directly (no real stale source name to correct).
SHAPE_NAME = {
    "KAZ-3206": "East Kazakhstan Region",
    "KAZ-3202": "Aqmola Region",
    "KAZ-3195": "Aqtöbe Region",
    "KAZ-3207": "Almaty Region",
    "KAZ-3198": "Atyrau Region",
    "KAZ-3201": "West Kazakhstan Region",
    "KAZ-3252": "Jambyl Region",
    "KAZ-3203": "Qarağandy Region",
    "KAZ-3196": "Qostanai Region",
    "KAZ-3197": "Qyzylorda Region",
    "KAZ-3236": "Mangystau Region",
    "KAZ-3205": "Pavlodar Region",
    "KAZ-3204": "North Kazakhstan Region",
    "KAZ-3251": "Türkistan Region",
    "KAZ-4830": "Astana",
    "KAZ-4829": "Almaty",
    "KAZ-ABAI": "Abai Region",
    "KAZ-JETISU": "Jetisu Region",
    "KAZ-ULYTAU": "Ulytau Region",
    "KAZ-SHYM": "Shymkent",
}


def _cw_orient(geom):
    """Same real d3-geo-compatible re-orientation as algeria's/
    antigua's own build scripts (see algeria's own _cw_orient
    docstring)."""
    if geom.geom_type == "Polygon":
        return orient(geom, sign=-1.0)
    return shapely.geometry.MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])


def _drop_interior_holes(geom):
    """Kazakhstan's real Natural Earth source data carves Baikonur
    Cosmodrome -- a real, roughly circular ~3,600 sq km area around the
    city of Baikonur, administratively leased to Russia (a real, unique
    arrangement) but still real, sovereign Kazakh territory whose real
    residents still vote in real Kazakh elections, with no separate real
    result anywhere for it -- Baikonur's own real votes are simply folded
    into Qyzylorda Region's real totals the same way every other real
    town in the region is. Confirmed live: Natural Earth's own real
    Qyzylorda Region shape carries that real exclusion as a literal
    circular INTERIOR RING (hole), centered almost exactly on Baikonur's
    own real coordinates (45.92degN, 63.34degE) -- not simply omitted
    from the source's own covered extent -- and that same real hole
    survives into build_country_geojson's own real union (no other real
    shape covers it either). Real per-region ELECTION RESULTS, not real
    physical/administrative geography, drive this app's own choropleth,
    so that hole is filled in here (every real interior ring dropped, on
    every real shape this is applied to, not just Qyzylorda's own) rather
    than left as a real but electorally-meaningless circular gap in the
    map. A Polygon/MultiPolygon with no real interior rings at all is
    returned unchanged."""
    if geom.geom_type == "Polygon":
        if not geom.interiors:
            return geom
        return shapely.geometry.Polygon(geom.exterior)
    return shapely.geometry.MultiPolygon([
        shapely.geometry.Polygon(p.exterior) if p.interiors else p for p in geom.geoms
    ])


# Real, individually-sourced current leaders for the 2 real parties
# that won no real seats and therefore have no real leaderN entry in
# the page's own real infobox at all (see kazakhstan_client.py's own
# module docstring) -- both confirmed live directly from this same
# page's own real body text (real "Aftermath"/"Party campaigns"
# sections): Nursultan Şoqanov was elected real chair of QHP on 27 June
# 2026 following Ermukhamet Ertisbaev's own real resignation; Azamathan
# Ämirtai is named this page's own real sitting "Party leader" of
# Baytaq. Used only as a real fallback if a party leader is missing
# from the client's own real infobox parse -- that real, freshly-
# parsed value always wins when present.
PARTY_LEADERS_FALLBACK = {
    "People's Party of Kazakhstan": "Nursultan Şoqanov",
    "Baytaq": "Azamathan Ämirtai",
}


def _party_json(code: str, leader: str | None, votes: int | None, seats: int, seat_change: int | None) -> dict:
    info = PARTY_INFO[code]
    return {
        "code": code,
        "name": info["name"],
        "leader": leader,
        "color": info["color"],
        "votes": votes,
        "seats": seats,
        "seatChange": seat_change,
    }


def build_results_json(
    national: list[client.PartyResult],
    regions: list[client.RegionResult],
    electorate: int | None,
    invalid_votes: int | None,
) -> dict:
    name_to_code = {info["name"]: code for code, info in PARTY_INFO.items()}
    parties = [
        _party_json(
            name_to_code[p.name],
            p.leader or PARTY_LEADERS_FALLBACK.get(p.name),
            p.votes, p.seats, p.seat_change,
        )
        for p in national if p.name in name_to_code
    ]

    region_rows = [{
        "name": r.name,
        "shapeId": REGION_TO_SHAPE_ID.get(r.name),
        "registeredVoters": r.registered_voters,
        "turnoutPct": r.turnout_pct,
        "votes": r.party_votes,
        "pct": r.party_pct,
        "invalidBlank": r.invalid_blank,
        "winner": r.winner,
    } for r in regions]

    # Real per-shape result -- a direct real 1:1 lookup now (see this
    # module's own top docstring: no real shape holds more than one
    # real division anymore, so no real vote aggregation is needed).
    region_by_shape = {REGION_TO_SHAPE_ID[r.name]: r for r in regions if r.name in REGION_TO_SHAPE_ID}
    shapes_json = []
    for shape_id, name in SHAPE_NAME.items():
        region = region_by_shape.get(shape_id)
        votes = region.party_votes if region else {}
        shapes_json.append({"id": shape_id, "name": name, "votes": votes, "leadingParty": region.winner if region else None})

    return {
        "electionDate": ELECTION_DATE,
        "totalSeats": TOTAL_SEATS,
        "electorate": electorate,
        "invalidVotes": invalid_votes,
        "parties": parties,
        "regions": region_rows,
        "shapes": shapes_json,
    }


async def fetch_natural_earth_kazakhstan() -> list[dict]:
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as http_client:
        resp = await http_client.get(NATURAL_EARTH_URL)
        resp.raise_for_status()
        raw = resp.json()
    return [f for f in raw["features"] if f["properties"].get("admin") == "Kazakhstan"]


async def fetch_gadm2_kazakhstan() -> list[dict]:
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http_client:
        resp = await http_client.get(GADM2_URL)
        resp.raise_for_status()
        return resp.json()["features"]


def build_regions_geojson(ne_features: list[dict], gadm2_features: list[dict]) -> dict:
    ne_by_code = {f["properties"].get("adm1_code"): f for f in ne_features}
    gadm2_by_key = {
        (f["properties"].get("NAME_1"), f["properties"].get("NAME_2")): f["geometry"]
        for f in gadm2_features
    }

    out_features = []
    for shape_id, name in SHAPE_NAME.items():
        if shape_id in DISTRICT_GROUPS:
            gadm_parent, district_names = DISTRICT_GROUPS[shape_id]
            geoms = []
            for district_name in district_names:
                raw_geom = gadm2_by_key.get((gadm_parent, district_name))
                if raw_geom is None:
                    print(f"  WARNING: real GADM district '{gadm_parent}/{district_name}' not found -- '{name}' will be missing it")
                    continue
                geoms.append(shapely.geometry.shape(raw_geom))
            if not geoms:
                print(f"  WARNING: real shape '{shape_id}' ({name}) has no real districts resolved at all -- skipped")
                continue
            geom = unary_union(geoms).simplify(0.01, preserve_topology=True)
        else:
            feat = ne_by_code.get(shape_id)
            if feat is None:
                print(f"  WARNING: real Natural Earth shape '{shape_id}' ({name}) not found -- skipped")
                continue
            geom = shapely.geometry.shape(feat["geometry"]).simplify(0.01, preserve_topology=True)
        # See _drop_interior_holes's own docstring -- fills Qyzylorda
        # Region's own real Baikonur-shaped hole (its real votes are part
        # of this region's own real totals) rather than leaving a real
        # but electorally-meaningless circular gap on the map.
        geom = _drop_interior_holes(geom)
        geom = _cw_orient(geom)
        out_features.append({
            "type": "Feature",
            "id": shape_id,
            "properties": {"id": shape_id, "name": name},
            "geometry": shapely.geometry.mapping(geom),
        })
    return {"type": "FeatureCollection", "features": out_features}


def build_country_geojson(ne_features: list[dict]) -> dict:
    """Kazakhstan's own real whole-country outline -- unioned from
    Natural Earth's own original 16 shapes (see this module's own top
    docstring: an internal region split never changes the real outer
    national boundary, so this doesn't need DISTRICT_GROUPS's own real
    per-district rebuild)."""
    geoms = [shapely.geometry.shape(feat["geometry"]) for feat in ne_features]
    union = unary_union(geoms)
    # Same real Baikonur-hole fix as build_regions_geojson's own -- see
    # _drop_interior_holes's own docstring: no other real Natural Earth
    # shape covers that real gap either, so it survives straight into
    # this real country-wide union unless dropped here too.
    union = _drop_interior_holes(union)
    simplified = _cw_orient(union.simplify(0.01, preserve_topology=True))
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "KAZ",
            "properties": {"name": "Kazakhstan"},
            "geometry": shapely.geometry.mapping(simplified),
        }],
    }


async def build_and_write_all() -> list[client.PartyResult]:
    wikitext = client.fetch_wikitext(client.PAGE_TITLE)
    if wikitext is None:
        raise RuntimeError("Real Wikipedia 2026 Kazakh legislative election page not reachable -- aborting, not guessing")

    national = client.parse_national_results(wikitext)
    if len(national) != 8:
        raise RuntimeError(
            f"Expected all 7 real parties + Against all (8 rows), parsed {len(national)} -- "
            "aborting rather than writing a real, incomplete-looking file silently"
        )
    regions = client.parse_region_results(wikitext)
    if len(regions) != 20:
        raise RuntimeError(
            f"Expected all real 20 current divisions, parsed {len(regions)} -- "
            "aborting rather than writing a real, incomplete-looking file silently"
        )
    electorate = client.parse_electorate(wikitext)
    invalid_votes = client.parse_invalid_votes(wikitext)

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    results_json = build_results_json(national, regions, electorate, invalid_votes)
    with open(STATIC_DATA_DIR / "kazakhstan_election_results.json", "w", encoding="utf-8") as f:
        json.dump(results_json, f, ensure_ascii=False)
    print(f"Wrote kazakhstan_election_results.json ({len(regions)} divisions, {sum(p.seats for p in national)} total seats)")

    regions_path = STATIC_DATA_DIR / "kazakhstan_regions.geojson"
    country_path = STATIC_DATA_DIR / "kazakhstan_country.geojson"
    if not regions_path.exists() or not country_path.exists():
        print("Fetching real Kazakhstan boundaries (one-time, ~40MB + ~0.5MB source)...")
        ne_features = await fetch_natural_earth_kazakhstan()
        if not regions_path.exists():
            gadm2_features = await fetch_gadm2_kazakhstan()
            regions_geojson = build_regions_geojson(ne_features, gadm2_features)
            with open(regions_path, "w", encoding="utf-8") as f:
                json.dump(regions_geojson, f, ensure_ascii=False)
            print(f"Wrote kazakhstan_regions.geojson ({len(regions_geojson['features'])} shapes)")
        if not country_path.exists():
            country_geojson = build_country_geojson(ne_features)
            with open(country_path, "w", encoding="utf-8") as f:
                json.dump(country_geojson, f, ensure_ascii=False)
            print("Wrote kazakhstan_country.geojson")
    else:
        print("kazakhstan_regions.geojson/kazakhstan_country.geojson already exist -- skipping (boundaries don't change)")

    return national


async def main() -> None:
    await build_and_write_all()


if __name__ == "__main__":
    asyncio.run(main())
