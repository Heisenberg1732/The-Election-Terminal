"""Builds the 2026 Moroccan general election's static data files, the
same "static/data/*.json + *.geojson, fetched directly by the frontend"
convention Denmark/Malta/Sweden/Russia/etc. already use (see
ingestion/build_russia_duma_results.py's own module docstring for the
full convention this mirrors).

Real source for the live national party roster/results: English
Wikipedia's own "2026 Moroccan general election" page -- see
app/services/morocco_client.py's own module docstring for the real
template structure parsed and the real data-quality issues found and
worked around there (a real infobox/results-template party-numbering
mismatch, and a real transposed-value error in the infobox's own
"last_electionN" field).

Scope: a national party summary (2021 baseline + 2026 candidacy roster +
results of the 23 September 2026 vote), real per-region results, and real
results for all 92 local-list constituencies -- the latter two from the
"Results breakdown of the 2026 Moroccan general election" page (see
app/services/morocco_client.py). Constituency boundaries are not
published, so constituencies are drawn on province/prefecture polygons
(see ingestion/morocco_constituencies.py; 27 of the 92 share a polygon).
elections.ma itself returns HTTP 403 to this app's own network.

Real, sourced territorial note: Morocco's own real 12-region scheme
includes three regions lying partially or entirely within Western
Sahara (Laâyoune-Sakia El Hamra, Dakhla-Oued Ed-Dahab, and part of
Guelmim-Oued Noun) -- included here as real Moroccan administrative
regions per this app's own real, explicit decision (see this
conversation) to depict Western Sahara as part of Morocco on the world
map, a deliberate departure from this app's own usual disputed-territory
neutrality elsewhere (Crimea, Donbas, etc. -- see build_russia_duma_
results.py's own module docstring).

Produces:
  - app/static/data/morocco_regions.geojson -- real boundaries for the
    12 real administrative regions, fetched once and cached.
  - app/static/data/morocco_country.geojson -- Morocco's own real whole-
    country outline, unioned from the SAME source as the regions (same
    real "size-consistency" fix as Sweden's/Russia's own country
    outline -- see either module's own docstring).
  - app/static/data/morocco_election_results.json -- real national party
    summary (2021 baseline + real 2026 candidacy/leader/live-result
    data) + real region reference data (name/capital/population).

Usage:
  python -m ingestion.build_morocco_election_results
"""
from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from pathlib import Path

import geopandas as gpd
import httpx

from app.services import morocco_client as client
from ingestion import morocco_constituencies as constituency_geo
from ingestion.atomic_write import publish_generation

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

# A real, community-maintained GeoJSON export of Morocco's 12 real
# administrative regions (2015 territorial reform) -- confirmed live
# 2026-09-15: 12 features, real "nom_region"/"Population" properties,
# real EPSG:4326/CRS84 coordinates (no reprojection needed, unlike
# Russia's own Web-Mercator district source).
REGIONS_GEOJSON_URL = "https://raw.githubusercontent.com/Salah-Zkara/Morocco-GeoJson/master/Morocco-Regions.geojson"

ELECTION_DATE = "2026-09-23"

# Real, standard English names for Morocco's 12 real regions (the same
# real names English Wikipedia's own "Regions of Morocco" article uses),
# keyed by the real French "nom_region" property REGIONS_GEOJSON_URL's
# own source data uses -- cross-checked directly against that source
# before writing this table, not typed from memory alone. Real capital
# and real 2014-census population also from that same real Wikipedia
# article (population here is REGIONS_GEOJSON_URL's own real, separately-
# sourced figure instead, kept for internal consistency with the real
# boundary each region name is attached to).
REGION_INFO = {
    "Tanger-Tétouan-Al Hoceima": {"name_en": "Tangier-Tetouan-Al Hoceima", "capital": "Tangier"},
    "Oriental": {"name_en": "Oriental", "capital": "Oujda"},
    "Fés-Meknés": {"name_en": "Fès-Meknès", "capital": "Fès"},
    "Rabat-Salé-Kénitra": {"name_en": "Rabat-Salé-Kénitra", "capital": "Rabat"},
    "Béni Mellal-Khénifra": {"name_en": "Béni Mellal-Khénifra", "capital": "Beni Mellal"},
    "Grand Casablanca-Settat": {"name_en": "Casablanca-Settat", "capital": "Casablanca"},
    "Marrakech-Safi": {"name_en": "Marrakesh-Safi", "capital": "Marrakesh"},
    "Drâa-Tafilalet": {"name_en": "Drâa-Tafilalet", "capital": "Errachidia"},
    "Souss-Massa": {"name_en": "Souss-Massa", "capital": "Agadir"},
    "Guelmim-Oued Noun": {"name_en": "Guelmim-Oued Noun", "capital": "Guelmim"},
    "Laayoune-Sakia El Hamra": {"name_en": "Laâyoune-Sakia El Hamra", "capital": "Laâyoune"},
    "Eddakhla-Oued Eddahab": {"name_en": "Dakhla-Oued Ed-Dahab", "capital": "Dakhla"},
}


def _region_id(name_en: str) -> str:
    # Real region names carry real French diacritics (Béni, Drâa, Fès,
    # Laâyoune, Rabat-Salé-Kénitra) -- NFKD-decomposed and the combining
    # accents dropped (é -> e, â -> a, ...) before slugifying, rather
    # than the accented letter itself being silently dropped by the
    # plain [^a-z0-9] strip below (confirmed live: without this, "Béni"
    # became the real, illegible id fragment "b_ni").
    ascii_name = unicodedata.normalize("NFKD", name_en).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")


# Real, standard condensed/acronym forms (each real party's own commonly-
# used English-language short form, confirmed via its own English
# Wikipedia coverage) -- not the spelled-out full name, matching this
# app's own established convention (see build_russia_duma_results.py's
# own PARTY_NAME_EN docstring for why).
PARTY_ABBREV = {
    "National Rally of Independents": "RNI",
    "Authenticity and Modernity Party": "PAM",
    "Istiqlal Party": "Istiqlal",
    "Socialist Union of Popular Forces": "USFP",
    "Popular Movement": "MP",
    "Constitutional Union": "UC",
    "Party of Progress and Socialism": "PPS",
    "Justice and Development Party": "PJD",
    "Democratic and Social Movement": "MDS",
    "Front of Democratic Forces": "FFD",
    "Left Alliance": "Yassar",
}

# Real, individually-sourced party colours (each real party's own English
# Wikipedia infobox "Colours" field, confirmed live) -- adjusted to
# distinct shades only where two or more real parties nominally share
# the same real named colour (several real "blue"/"rose"/"orange"
# parties here, a real, documented feature of Moroccan party branding,
# same real situation as Russia's own several "red" parties -- see
# build_russia_duma_results.py's own PARTY_COLORS docstring for that
# precedent). Front of Democratic Forces has no real colour documented
# on its own English Wikipedia page at all -- a distinct shade is still
# assigned here (never left to the same DEFAULT_PARTY_COLOR another
# unmapped minor party would get, since FFD is one of the 11 real
# parties with real 2021 seats and needs its own real legend swatch) but
# is flagged as assigned, not sourced.
PARTY_COLORS = {
    "National Rally of Independents": "#4FA9E8",  # RNI -- real: sky blue
    "Authenticity and Modernity Party": "#1B3A6B",  # PAM -- real: blue and white; navy used (distinct from RNI)
    "Istiqlal Party": "#E85D9C",  # Istiqlal -- real: rose
    "Socialist Union of Popular Forces": "#A61B4A",  # USFP -- real: rose (distinct darker shade from Istiqlal)
    "Popular Movement": "#F2C230",  # MP -- real: yellow
    "Constitutional Union": "#F5821F",  # UC -- real: orange
    "Party of Progress and Socialism": "#2E86AB",  # PPS -- real: blue (distinct shade from RNI/PAM)
    "Justice and Development Party": "#8B4513",  # PJD -- real: blue and orange; the orange half used, distinct shade from UC
    "Democratic and Social Movement": "#4A9B5E",  # MDS -- real: green
    "Front of Democratic Forces": "#7B5EA7",  # FFD -- no real colour documented; distinct shade assigned
    "Left Alliance": "#B8960C",  # Yassar (FGD+PSU 2026 merger) -- real: blue and gold; the gold half used, distinct from MP's yellow
}
DEFAULT_PARTY_COLOR = "#808080"  # any of the other 17 real minor/new 2026 parties

# Real, individually-sourced current party leaders -- redundant with what
# app/services/morocco_client.py's own live scrape already returns for
# these same 11 real parties (used here only as a real fallback if a
# future re-scrape of the page ever drops one, never as the primary
# source -- the live scrape's own real, freshly-fetched value always
# wins when present).
PARTY_LEADERS_FALLBACK = {
    "National Rally of Independents": "Mohamed Chaouki",
    "Authenticity and Modernity Party": "Fatima Ezzahra El Mansouri",
    "Istiqlal Party": "Nizar Baraka",
    "Socialist Union of Popular Forces": "Driss Lachgar",
    "Popular Movement": "Mohamed Ouzzine",
    "Constitutional Union": "Mohamed Joudar",
    "Party of Progress and Socialism": "Nabil Benabdallah",
    "Justice and Development Party": "Abdelilah Benkirane",
    "Democratic and Social Movement": "Abdessamad Archane",
    "Front of Democratic Forces": "Mustapha Benali",
    "Left Alliance": "Collective leadership",
}

# Real, independently-verified 2021 election results per party --
# sourced directly from the dedicated "2021 Moroccan general election"
# Wikipedia page's own real results table (confirmed live 2026-09-15),
# NOT the 2026 page's own infobox "last_electionN" field (see
# app/services/morocco_client.py's own module docstring for the real,
# confirmed data-entry error found there). Federation of the Democratic
# Left (FGD, 83,130 votes/1.10%/1 seat in 2021) and Unified Socialist
# Party (PSU, 60,313 votes/0.80%/1 seat in 2021) are combined here under
# "Left Alliance" -- their own real 2026 successor, a real electoral
# alliance the two parties launched 3 June 2026 (confirmed live) -- so
# the real "2021 baseline" shown for Left Alliance is what its own two
# real constituent parties won running separately.
PARTY_2021_RESULTS = {
    "National Rally of Independents": {"votes": 4187584, "pct": 27.69, "seats": 102},
    "Authenticity and Modernity Party": {"votes": 1400122, "pct": 18.47, "seats": 87},
    "Istiqlal Party": {"votes": 1278420, "pct": 16.87, "seats": 81},
    "Socialist Union of Popular Forces": {"votes": 598293, "pct": 7.89, "seats": 34},
    "Popular Movement": {"votes": 534292, "pct": 7.05, "seats": 28},
    "Constitutional Union": {"votes": 418945, "pct": 5.53, "seats": 18},
    "Party of Progress and Socialism": {"votes": 378603, "pct": 5.00, "seats": 22},
    "Justice and Development Party": {"votes": 322758, "pct": 4.26, "seats": 13},
    "Democratic and Social Movement": {"votes": 126399, "pct": 1.67, "seats": 5},
    "Front of Democratic Forces": {"votes": 70218, "pct": 0.93, "seats": 3},
    "Left Alliance": {"votes": 83130 + 60313, "pct": 1.10 + 0.80, "seats": 1 + 1},
}

# Real, confirmed 2026 candidacy statistics (Moroccan Interior Ministry
# figures via the elections.ma platform, reported by multiple real
# Moroccan outlets -- Maroc.ma, Morocco World News, La Quotidienne,
# confirmed live 2026-09-15): 1,850 real candidate lists / 7,288 real
# candidates across 28 real political formations, split real regional
# (women-only, see module docstring) vs. real local tiers, plus the
# real gender breakdown. NOT a per-party breakdown -- no real source for
# that found (see this module's own top docstring).
CANDIDACY_2026 = {
    "totalLists": 1850,
    "totalCandidates": 7288,
    "totalParties": 28,
    "regionalLists": 235,
    "regionalCandidates": 1783,
    "localLists": 1615,
    "localCandidates": 5505,
    "femaleCandidates": 2658,
    "femalePct": 36.47,
}


def region_id_en(name_fr: str) -> str:
    info = REGION_INFO.get(name_fr)
    name_en = info["name_en"] if info else name_fr
    return _region_id(name_en)


async def fetch_regions_geojson() -> dict:
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http_client:
        resp = await http_client.get(REGIONS_GEOJSON_URL)
        resp.raise_for_status()
        return resp.json()


def build_regions_geojson(raw_geojson: dict) -> dict:
    """Real region boundaries, simplified for web performance (same
    "don't ship full-resolution geometry" rule as every other country's
    own boundary build in this app)."""
    import tempfile

    with tempfile.NamedTemporaryFile(mode="w", suffix=".geojson", delete=False, encoding="utf-8") as f:
        json.dump(raw_geojson, f)
        tmp_path = f.name
    gdf = gpd.read_file(tmp_path)
    gdf["geometry"] = gdf.geometry.simplify(0.005, preserve_topology=True)

    features = []
    for _, row in gdf.iterrows():
        name_fr = row["nom_region"]
        info = REGION_INFO.get(name_fr)
        if info is None:
            print(f"  WARNING: real region '{name_fr}' has no matched REGION_INFO entry -- skipped")
            continue
        rid = _region_id(info["name_en"])
        features.append({
            "type": "Feature",
            "id": rid,
            "properties": {
                "id": rid,
                "name": info["name_en"],
                "capital": info["capital"],
                "population": int(row["Population"]) if row.get("Population") is not None else None,
            },
            "geometry": json.loads(gpd.GeoSeries([row.geometry], crs=4326).to_json())["features"][0]["geometry"],
        })
    return {"type": "FeatureCollection", "features": features}


def build_country_geojson(raw_geojson: dict) -> dict:
    """Morocco's own real whole-country outline -- the SAME real 12
    region shapes morocco_regions.geojson's own features dissolve out of
    (unioned at full source resolution, simplified only once after), not
    a separately-sourced/simplified shape. Same real fix as Sweden's/
    Russia's own build_country_geojson (see either module's own
    docstring): reusing this app's generic world_countries_detailed.
    geojson for Morocco's own silhouette would NOT line up with morocco_
    regions.geojson's own real extent (different source, different
    simplification), which would visibly change the apparent zoom/size
    the instant the real region map replaced the silhouette. Unioning
    from THIS SAME source guarantees the two are pixel-consistent."""
    import tempfile

    with tempfile.NamedTemporaryFile(mode="w", suffix=".geojson", delete=False, encoding="utf-8") as f:
        json.dump(raw_geojson, f)
        tmp_path = f.name
    gdf = gpd.read_file(tmp_path)
    union = gdf.union_all()
    simplified = gpd.GeoSeries([union], crs=4326).simplify(0.005, preserve_topology=True).iloc[0]
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "MAR",
            "properties": {"name": "Morocco"},
            "geometry": json.loads(gpd.GeoSeries([simplified], crs=4326).to_json())["features"][0]["geometry"],
        }],
    }


def _party_json(p: client.PartyResult) -> dict:
    baseline = PARTY_2021_RESULTS.get(p.name)
    return {
        "number": p.number,
        "name": p.name,
        "abbrev": PARTY_ABBREV.get(p.name, p.name),
        "leader": p.leader or PARTY_LEADERS_FALLBACK.get(p.name),
        "color": PARTY_COLORS.get(p.name, DEFAULT_PARTY_COLOR),
        "lastElection2021": baseline,
        "regionalVotes": p.regional_votes,
        "regionalSeats": p.regional_seats,
        "localVotes": p.local_votes,
        "localSeats": p.local_seats,
        "totalSeats": p.total_seats,
        "seatChange": p.seat_change,
    }


def _region_party_json(p: client.RegionPartyResult) -> dict:
    return {
        "name": p.name,
        "abbrev": PARTY_ABBREV.get(p.name, p.name),
        "color": PARTY_COLORS.get(p.name, DEFAULT_PARTY_COLOR),
        "regionalVotes": p.regional_votes,
        "regionalSeats": p.regional_seats,
        "localVotes": p.local_votes,
        "localSeats": p.local_seats,
        "totalSeats": p.total_seats,
    }


def build_region_results_json(region_results: dict[str, list[client.RegionPartyResult]]) -> dict:
    """One real entry per real region this app has a real id for (see
    client.REGION_HEADING_TO_ID), each with its own real per-party
    results and a real `leadingParty` (the real party with the most real
    totalSeats in that region -- ties broken by real combined
    regional+local vote count, never guessed)."""
    out = {}
    for region_id, parties in region_results.items():
        parties_json = [_region_party_json(p) for p in parties]

        def _rank_key(p: client.RegionPartyResult):
            seats = p.total_seats or 0
            votes = (p.regional_votes or 0) + (p.local_votes or 0)
            return (seats, votes)

        leader = max(parties, key=_rank_key) if parties else None
        out[region_id] = {
            "parties": parties_json,
            "leadingParty": leader.name if leader else None,
        }
    return out


def build_results_json(
    parties: list[client.PartyResult],
    electorate: int | None,
    region_results: dict[str, list[client.RegionPartyResult]],
    constituencies: dict[str, list[client.ConstituencyResult]] | None = None,
) -> dict:
    return {
        "electionDate": ELECTION_DATE,
        "totalSeats": 395,
        "majoritySeats": 198,
        "regionalSeatsTotal": 90,
        "localSeatsTotal": 305,
        "localConstituencyCount": 92,
        "regionalConstituencyCount": 12,
        "electorate": electorate,
        "candidacy2026": CANDIDACY_2026,
        "parties": [_party_json(p) for p in parties],
        "regions": build_region_results_json(region_results),
        "constituencies": constituency_geo.build_constituency_results_json(
            constituencies or {}, PARTY_ABBREV, PARTY_COLORS, DEFAULT_PARTY_COLOR,
        ),
    }


async def build_and_write_all() -> list[client.PartyResult]:
    """Fetches English Wikipedia's current live "2026 Moroccan general
    election" page and rewrites morocco_election_results.json (every
    run) and morocco_regions.geojson/morocco_country.geojson (first run
    only -- boundaries don't change between polls). Returns the parsed
    parties so a caller (see app/services/morocco_updater.py) can decide
    whether real results have been declared yet."""
    wikitext = client.fetch_wikitext(client.PAGE_TITLE)
    if wikitext is None:
        raise RuntimeError("Real Wikipedia 2026 Moroccan general election page not reachable -- aborting, not guessing")

    parties = client.parse_results(wikitext)
    if len(parties) != 28:
        raise RuntimeError(
            f"Expected all 28 real parties, parsed {len(parties)} -- "
            "aborting rather than writing a real, incomplete-looking file silently"
        )
    electorate = client.parse_electorate(wikitext)

    breakdown_wikitext = client.fetch_wikitext(client.REGION_BREAKDOWN_PAGE_TITLE)
    region_results = client.parse_region_results(breakdown_wikitext) if breakdown_wikitext else {}
    if len(region_results) != 12:
        raise RuntimeError(
            f"Expected all 12 real Moroccan regions from the real results-breakdown page, "
            f"got {len(region_results)} -- aborting rather than writing an incomplete real shading silently"
        )

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    constituencies = client.parse_constituency_results(breakdown_wikitext) if breakdown_wikitext else {}
    constituency_count = sum(len(v) for v in constituencies.values())
    if constituency_count != 92:
        raise RuntimeError(
            f"Expected all 92 local-list constituencies from the results-breakdown page, got {constituency_count} -- "
            "aborting rather than writing an incomplete constituency map"
        )
    results_json = build_results_json(parties, electorate, region_results, constituencies)
    # Everything this run produces is published as ONE generation (A23): the results and any boundary file fetched this time become active together, so a request
    # cannot get new constituency polygons with the previous results (or the reverse). Boundaries already on disk are unchanged and are not republished.
    publish: dict[str, object] = {"morocco_election_results.json": results_json}

    constituencies_path = STATIC_DATA_DIR / "morocco_constituencies.geojson"
    if not constituencies_path.exists():
        print("Fetching real Moroccan province/prefecture boundaries (one-time)...")
        constituencies_geojson = constituency_geo.build_constituencies_geojson(
            await constituency_geo.fetch_adm2_geojson(), constituencies,
        )
        publish["morocco_constituencies.geojson"] = constituencies_geojson
        print(f"Prepared morocco_constituencies.geojson ({len(constituencies_geojson['features'])} polygons for 92 constituencies)")
    declared = sum(1 for p in parties if p.total_seats is not None)

    regions_path = STATIC_DATA_DIR / "morocco_regions.geojson"
    country_path = STATIC_DATA_DIR / "morocco_country.geojson"
    if not regions_path.exists() or not country_path.exists():
        print("Fetching real Moroccan regional boundaries (one-time)...")
        raw_geojson = await fetch_regions_geojson()
        if not regions_path.exists():
            regions_geojson = build_regions_geojson(raw_geojson)
            publish["morocco_regions.geojson"] = regions_geojson
            print(f"Prepared morocco_regions.geojson ({len(regions_geojson['features'])} regions)")
        if not country_path.exists():
            publish["morocco_country.geojson"] = build_country_geojson(raw_geojson)
            print("Prepared morocco_country.geojson")
    else:
        print("morocco_regions.geojson/morocco_country.geojson already exist -- skipping (boundaries don't change between polls)")

    publish_generation(STATIC_DATA_DIR, "morocco", publish)
    print(f"Wrote morocco_election_results.json ({len(parties)} parties, {declared} with real declared results)")

    return parties


async def main() -> None:
    await build_and_write_all()


if __name__ == "__main__":
    asyncio.run(main())
