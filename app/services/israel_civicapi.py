"""Free Knesset 26 counts from civicAPI, with conservative geographic joins.

The feed's natural regions are not municipalities or electoral constituencies.
Whole regional counts are joined only when >=90% of the supplied polygon lies
in one existing district and <=10% in any other. Ambiguous/outside regions and
national votes without a regional breakdown remain explicitly unassigned.
Never allocate votes in proportion to polygon area or import projected seats.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
from shapely.geometry import MultiPolygon, Polygon, shape

from app.services.israel_cec_client import CecSchemaError, LiveNationalSummary
from ingestion.atomic_write import atomic_write_json
from ingestion.israel_cec_import import parse_timestamp

ROOT = Path(__file__).resolve().parents[2]
RACE_URL = "https://civicapi.org/api/v2/race/164134"
MAP_URL = "https://civicapi.org/data/geojson/IL_Parliament_2026.json"
DISTRICTS_PATH = ROOT / "app/static/data/israel_regions.geojson"
CACHE_PATH = ROOT / "data/israel_civicapi_geography.json"
MAX_BYTES = 8 * 1024 * 1024
MAX_AGE = timedelta(minutes=20)
_cooldowns: dict[str, float] = {}

# Existing application names; preserve the map's colours, portraits and labels.
# These are identity aliases, never vote/seat values or inferred candidates.
PARTY_ALIASES = {
    "Religious Zionist Party–Zehut": "RZP",
    "The Reservists and the New Economic Party": "NEP",
    "United Arab List (Ra'am)": "Ra'am",
    "United Torah Judaism": "UTJ", "Yisrael Beiteinu": "Beiteinu",
    "Otzma Yehudit": "Otzma", "The Democrats": "Democrats",
    "Amcha Yisrael": "Amcha", "The Color Black": "Code Black",
    "Tzomet – Beit Yisrael": "Tzomet", "Partnership for All": "Partnership",
    "Beyachad Natzliach": "Together We Will Succeed", "HaTikun": "Fixing the System",
    "You and I": "Ani VeAta", "Pirate Party": "Pirates", "Orot HaShahar": "Dawn's Light",
    "Mishpat Tzedek": "Just Law", "Paradise": "Garden of Eden", "Tkuma": "Redemption",
    "Betach": "Social Security", "Shma": "Shema", "Personal Safety": "Personal Security",
    "Brit Olam": "Eternal Covenant",
}


@dataclass(frozen=True)
class CivicSummary(LiveNationalSummary):
    geographic_districts: tuple = ()
    geographic_coverage: dict = field(default_factory=dict)
    leaders: dict = field(default_factory=dict)


def text(value, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200 or any(c in value for c in "<>\x00"):
        raise CecSchemaError(f"civicAPI: invalid {field_name}")
    return value.strip()


def count(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100_000_000:
        raise CecSchemaError("civicAPI: invalid vote count")
    return value


def standings(rows: list) -> tuple[dict, dict]:
    if not isinstance(rows, list) or not rows or len(rows) > 200:
        raise CecSchemaError("civicAPI: missing/oversized party list")
    votes, leaders = {}, {}
    for row in rows:
        party = text(row.get("party"), "party")
        party = PARTY_ALIASES.get(party, party)
        if party in votes:
            raise CecSchemaError("civicAPI: duplicate party")
        votes[party] = count(row.get("votes"))
        if row.get("name"):
            leaders[party] = text(row["name"], "leader")
    return votes, leaders


# civicAPI's regions are the CBS "natural regions". A few straddle two districts' SIMPLIFIED outlines (the region polygons and the district polygons come from different sources and differ by a few km),
# so the 90% overlap rule cannot place them. The CBS locality register can: it lists every locality's sub-district, natural region and official district. A region named here is placed only when (a) the
# register's localities in that natural region all sit in ONE district AND (b) that district is also the region polygon's largest overlap, at least 70%. Both signals must agree; otherwise the region stays held out.
# Reviewed identification of each civicAPI region with its register natural region (sub-district code, natural-region code): Holon (the register's region holding Holon and Bat Yam), Arava (holding Eilat and
# Ein Yahav), Eastern Sharon (Taibe, Tira, Qalansawe), Alexander Mountain (Wadi Ara: Umm al-Fahm, Harish).
REGISTER_REGIONS = {"holon region": (53, 513), "arava region": (62, 625), "eastern sharon": (41, 412), "alexcander mountain": (32, 323)}
REGISTER_MIN_OVERLAP = 0.70


def register_district(region_key: str, codes: dict | None) -> str | None:
    """The single district the register puts every locality of the region's natural region in, or None when the register has no such region or splits it."""
    target = REGISTER_REGIONS.get(region_key)
    if not target or not codes:
        return None
    districts = {e.get("shapeId") for e in codes.values() if (e.get("subDistrict"), e.get("naturalRegion")) == target}
    return next(iter(districts)) if len(districts) == 1 and None not in districts else None


def map_regions(topology: dict, district_data: dict, codes: dict | None = None) -> dict:
    """Decode the supplied TopoJSON and join whole, confidently matched regions."""
    if topology.get("type") != "Topology":
        raise CecSchemaError("civicAPI: expected TopoJSON")
    transform = topology["transform"]
    scale, translate = transform["scale"], transform["translate"]
    arcs = []
    if len(topology["arcs"]) > 10000:
        raise CecSchemaError("civicAPI: oversized geometry")
    for arc in topology["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x, y = x + dx, y + dy
            point = (x * scale[0] + translate[0], y * scale[1] + translate[1])
            if not all(math.isfinite(v) for v in point):
                raise CecSchemaError("civicAPI: invalid coordinates")
            points.append(point)
        arcs.append(points)

    def ring(indices):
        points = []
        for index in indices:
            segment = arcs[index] if index >= 0 else arcs[~index][::-1]
            points.extend(segment if not points else segment[1:])
        return points

    def polygon(rings):
        return Polygon(ring(rings[0]), [ring(r) for r in rings[1:]])

    districts = [(f["id"], shape(f["geometry"])) for f in district_data["features"]]
    result = {}
    geometries = topology["objects"]["regions"]["geometries"]
    if not geometries or len(geometries) > 500:
        raise CecSchemaError("civicAPI: missing/oversized regions")
    for item in geometries:
        name = text(item["properties"]["name"], "map region").casefold()
        if name in result:
            raise CecSchemaError("civicAPI: duplicate map region")
        if item["type"] == "Polygon":
            geom = polygon(item["arcs"])
        elif item["type"] == "MultiPolygon":
            geom = MultiPolygon([polygon(p) for p in item["arcs"]])
        else:
            raise CecSchemaError("civicAPI: unsupported region geometry")
        if not geom.is_valid or geom.area <= 0:
            raise CecSchemaError("civicAPI: invalid region polygon")
        shares = sorted(((geom.intersection(g).area / geom.area, key) for key, g in districts), reverse=True)
        best, runner_up = shares[0], shares[1]
        matched = best[0] >= .90 and runner_up[0] <= .10
        by_register = not matched and best[0] >= REGISTER_MIN_OVERLAP and register_district(name, codes) == best[1]
        result[name] = {"shapeId": best[1] if matched or by_register else None, "overlap": round(best[0], 5),
                        "reason": "matched" if matched else "matchedByRegister" if by_register else "outsideFootprint" if best[0] < .05 else "ambiguousRegion"}
    return result


async def get_json(client: httpx.AsyncClient, url: str) -> dict:
    # URLs are fixed, reviewed public endpoints; never follow feed-supplied URLs.
    if _cooldowns.get(url, 0) > time.monotonic():
        raise CecSchemaError("civicAPI: respecting Retry-After; keeping last-good results")
    async with client.stream("GET", url, timeout=15, follow_redirects=False) as response:
        if response.status_code in (429, 503):
            retry = response.headers.get("retry-after", "")
            try:
                delay = float(retry)
            except ValueError:
                try:
                    delay = (parsedate_to_datetime(retry) - datetime.now(timezone.utc)).total_seconds()
                except (ValueError, TypeError):
                    delay = 120
            _cooldowns[url] = time.monotonic() + max(120, min(delay, 86400))
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                raise CecSchemaError("civicAPI: response exceeds size limit")
    value = json.loads(body)
    if not isinstance(value, dict):
        raise CecSchemaError("civicAPI: expected JSON object")
    _cooldowns.pop(url, None)
    return value


def _load_codes() -> dict | None:
    try:
        return json.loads((ROOT / "data" / "israel_locality_codes.json").read_text(encoding="utf-8"))["localities"]
    except (OSError, ValueError, KeyError):
        return None


async def geography(client: httpx.AsyncClient) -> dict:
    raw = await asyncio.to_thread(DISTRICTS_PATH.read_bytes)
    codes_raw = await asyncio.to_thread(lambda: (ROOT / 'data' / 'israel_locality_codes.json').read_bytes() if (ROOT / 'data' / 'israel_locality_codes.json').exists() else b'')
    fingerprint = hashlib.sha256(raw + codes_raw).hexdigest()
    cached = None
    try:
        cached = json.loads(await asyncio.to_thread(CACHE_PATH.read_text, encoding="utf-8"))
        if cached.get("districtHash") != fingerprint or cached.get("sourceUrl") != MAP_URL:
            cached = None
    except (OSError, ValueError, AttributeError):
        pass
    now = datetime.now(timezone.utc)
    if cached and (saved := parse_timestamp(cached.get("retrievedAt"))) and timedelta(0) <= now - saved < timedelta(days=1):
        return cached["regions"]
    try:
        topology = await get_json(client, MAP_URL)
        regions = await asyncio.to_thread(map_regions, topology, json.loads(raw), _load_codes())
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        if cached:
            return cached["regions"]
        raise
    await asyncio.to_thread(atomic_write_json, CACHE_PATH, {"sourceUrl": MAP_URL, "districtHash": fingerprint,
        "retrievedAt": now.isoformat(), "regions": regions})
    return regions


def parse_summary(data: dict, mapping: dict, now: datetime | None = None) -> CivicSummary:
    now = now or datetime.now(timezone.utc)
    if (data.get("country") != "IL" or data.get("election_name") != "Israel Knesset"
            or not str(data.get("election_date", "")).startswith("2026-10-27T")
            or data.get("election_type") != "Parliament" or data.get("election_scope") != "General"
            or data.get("test_data") is not False or data.get("is_disputed") is not False
            or data.get("round") != 1):
        raise CecSchemaError("civicAPI: wrong election, test data, or disputed feed")
    stamp = parse_timestamp(data.get("last_updated"))
    if stamp is None or stamp > now + timedelta(minutes=2) or now - stamp > MAX_AGE:
        raise CecSchemaError("civicAPI: stale or invalid update timestamp")
    national, leaders = standings(data.get("candidates"))
    total = sum(national.values())
    if not total:
        raise CecSchemaError("civicAPI: no counted votes")
    regions = data.get("region_results")
    if not isinstance(regions, dict) or not regions or len(regions) > 500:
        raise CecSchemaError("civicAPI: no regional breakdown")
    regional = {p: 0 for p in national}
    assigned, reporting, unplaced, seen = {}, {}, {}, set()
    buckets = {"assigned": 0, "assignedByRegister": 0, "outsideFootprint": 0, "ambiguousRegion": 0, "unmappedRegion": 0, "nationalOnly": 0}
    for region in regions.values():
        name = text(region.get("name"), "region")
        if name.casefold() in seen:
            raise CecSchemaError("civicAPI: duplicate reporting region")
        seen.add(name.casefold())
        votes, _ = standings(region.get("candidates"))
        if set(votes) - set(national):
            raise CecSchemaError("civicAPI: region contains a party absent from national results")
        for party, value in votes.items():
            regional[party] += value
        region_total = sum(votes.values())
        match = mapping.get(name.casefold()) or {"shapeId": None, "reason": "unmappedRegion"}
        shape_id = match.get("shapeId")
        if shape_id:
            by_party = assigned.setdefault(shape_id, {})
            for party, value in votes.items():
                by_party[party] = by_party.get(party, 0) + value
            reporting[shape_id] = reporting.get(shape_id, 0) + int(region_total > 0)
            buckets["assignedByRegister" if match.get("reason") == "matchedByRegister" else "assigned"] += region_total
        else:
            reason = match.get("reason", "unmappedRegion")
            buckets[reason] += region_total
            unplaced[name] = region_total
    if any(regional[p] > national[p] for p in national):
        raise CecSchemaError("civicAPI: regional votes exceed national votes; retry a coherent snapshot")
    buckets["nationalOnly"] = total - sum(regional.values())
    districts = []
    for shape_id, votes in assigned.items():
        highest = max(votes.values())
        tied = [p for p, value in votes.items() if value == highest]
        districts.append({"id": shape_id, "votesByParty": votes, "totalVotes": sum(votes.values()),
            "regionsReporting": reporting[shape_id], "localitiesReporting": None,
            "leadingParty": tied[0] if len(tied) == 1 and highest else None, "tiedParties": tied if len(tied) > 1 else None})
    coverage = {"buckets": buckets, "totalVotesRead": total, "assignedShare": (buckets["assigned"] + buckets["assignedByRegister"]) / total,
        "regionsRead": len(regions), "largestUnmapped": sorted(unplaced.items(), key=lambda x: -x[1])[:10],
        "grain": "region", "basis": "whole civicAPI regions matched to existing district polygons (at least 90% overlap; no other district above 10%, or a region the CBS locality register places wholly in the district it overlaps most); ambiguous regions excluded, no votes split by area; mapping coverage is not percent counted"}
    info = {"method": "civicapi", "sourceUrl": RACE_URL, "election": 26, "electionVerified": True,
        "asOf": stamp.isoformat(), "retrievedAt": now.isoformat(), "grain": "region",
        "sha256": hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()}
    progress = data.get("percent_reporting")
    if progress is not None:
        if isinstance(progress, bool) or not isinstance(progress, (int, float)) or not math.isfinite(progress) or not 0 <= progress <= 100:
            raise CecSchemaError("civicAPI: invalid reporting percentage")
        info["percentReporting"] = progress
    # The API supplies valid party votes, not invalid ballots/municipal electorates.
    return CivicSummary(knesset_number=26, eligible_voters=None, votes_cast=None, disqualified=None,
        valid_votes=total, localities_reporting=None, votes_by_letters={}, votes_by_party_name=national,
        source_info=info, geographic_districts=tuple(districts), geographic_coverage=coverage, leaders=leaders)


async def fetch_summary(number: int = 26, client: httpx.AsyncClient | None = None) -> CivicSummary | None:
    if number != 26:
        return None
    if client is None:
        async with httpx.AsyncClient(headers={"User-Agent": "TheElectionTerminal/1.0"}) as owned:
            return await fetch_summary(number, owned)
    data = await get_json(client, RACE_URL)
    return await asyncio.to_thread(parse_summary, data, await geography(client))
