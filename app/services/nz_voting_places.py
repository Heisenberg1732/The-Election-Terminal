"""New Zealand results at the voting-place level, for one electorate at a time.

The Electoral Commission's free XML feed (the same one app/services/nz_results_client.py reads for national and electorate totals) also publishes every counted voting place:
  votingplaces.xml                         id, address, latitude/longitude of every voting place (a mobile team or care home has no coordinates)
  eNN/votingplaces/                        a directory listing of that electorate's counted voting places
  eNN/votingplaces/NN-NNNNN.xml            one voting place: ballots issued, informals, every party's party votes, every candidate's electorate votes

New Zealand has no sub-electorate polygons: the voting place (a school hall, a church, a mobile team) is the real unit, so results are points, not shaded areas. Only places the
Commission has already published appear here (a place not yet counted is absent, never shown as zero). The files are fetched when someone opens an electorate and cached briefly, so the
~100 small requests per electorate are made on demand, never as a standing sweep of all ~2,500 places. Every document is parsed through the same guarded XML reader as the totals.
"""
from __future__ import annotations

import asyncio
import re
import time

import httpx

from app.services import nz_results_client as source

CACHE_SECONDS = 45
PLACES_CACHE_SECONDS = 3600
_places_meta: tuple[float, dict] | None = None
_cache: dict[str, tuple[float, dict]] = {}
_locks: dict[str, asyncio.Lock] = {}


def _count(parent, path, *, optional=False):
    return source.integer(parent, path, optional=optional)


def parse_places_meta(content: bytes) -> dict[str, dict]:
    """vp_id -> {address, lat, lon, electorate} from votingplaces.xml (coordinates absent for a mobile team / care home)."""
    root = source.xml_root(content, "votingplaces")
    out = {}
    for vp in root.findall("votingplace"):
        vp_id = vp.get("vp_id")
        if not vp_id or not vp_id.isdigit():
            continue
        def coord(tag, low, high):
            text = (vp.findtext(tag) or "").strip()
            try:
                value = float(text)
            except ValueError:
                return None
            return value if low <= value <= high else None
        lat, lon = coord("vp_lat", -90, 90), coord("vp_lon", -180, 180)
        if lat is None or lon is None:
            lat = lon = None
        out[vp_id] = {"address": (vp.findtext("vp_address") or "").strip(), "lat": lat, "lon": lon, "electorate": vp.get("vp_e_no")}
    return out


def parse_place(content: bytes, meta: dict, places: dict[str, dict]) -> dict:
    """One voting place document -> {id, name, lat, lon, ballots, updated, candidates:[{name, party, votes}], partyVotes:{party: votes}}. Unknown candidates/parties are an error, never skipped."""
    root = source.xml_root(content, "votingplace")
    vp_id = root.get("vp_id")
    if not vp_id or not vp_id.isdigit():
        raise ValueError("Voting place without an id")
    info = places.get(vp_id, {})
    candidates = []
    for c in root.findall("./candidatevotes/candidate"):
        cand = meta["candidates"].get(c.get("c_no"))
        if cand is None:
            raise ValueError(f"Unresolved candidate {c.get('c_no')}")
        candidates.append({"name": cand["name"], "party": cand["party"], "votes": _count(c, "votes")})
    party_votes = {}
    for p in root.findall("./partyvotes/party"):
        party = meta["parties"].get(p.get("p_no"))
        if party is None:
            raise ValueError(f"Unresolved party {p.get('p_no')}")
        party_votes[party["name"]] = _count(p, "votes")
    candidates.sort(key=lambda c: -c["votes"])
    return {
        "id": vp_id, "name": info.get("address") or f"Voting place {vp_id}", "lat": info.get("lat"), "lon": info.get("lon"),
        "ballots": _count(root, "./statistics/total_issued_ballot_papers", optional=True),
        "updated": root.get("updated"), "candidates": candidates, "partyVotes": party_votes,
    }


async def _get(client: httpx.AsyncClient, path: str) -> bytes:
    response = await client.get(source.BASE + path)
    response.raise_for_status()
    if len(response.content) > 5_000_000:
        raise ValueError("XML response exceeded size limit")
    return response.content


async def _places_metadata(client: httpx.AsyncClient) -> dict[str, dict]:
    global _places_meta
    now = time.monotonic()
    if _places_meta and now - _places_meta[0] < PLACES_CACHE_SECONDS:
        return _places_meta[1]
    meta = parse_places_meta(await _get(client, "votingplaces.xml"))
    _places_meta = (now, meta)
    return meta


async def electorate_places(e_no: int, meta: dict, client: httpx.AsyncClient | None = None) -> dict:
    """Every counted voting place of electorate `e_no` (1-71), cached for CACHE_SECONDS. Files that fail to parse are reported in `failed`, never silently dropped or zero-filled."""
    key = f"{int(e_no):02}"
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        own = client is None
        client = client or httpx.AsyncClient(timeout=httpx.Timeout(10, connect=4), follow_redirects=False,
                                             headers={"User-Agent": "ElectionTerminal/1.0 (public NZ election results)"})
        try:
            places = await _places_metadata(client)
            listing = (await _get(client, f"e{key}/votingplaces/")).decode("utf-8", "replace")
            names = sorted({n for n in re.findall(r'href="([0-9]{2}-[0-9]{5}\.xml)"', listing)})
            slots = asyncio.Semaphore(16)
            out, failed = [], []

            async def one(name):
                async with slots:
                    try:
                        out.append(parse_place(await _get(client, f"e{key}/votingplaces/{name}"), meta, places))
                    except Exception as exc:                      # a bad file is reported, the rest still shows
                        failed.append({"file": name, "error": f"{type(exc).__name__}: {str(exc)[:100]}"})

            await asyncio.gather(*(one(n) for n in names))
        finally:
            if own:
                await client.aclose()
        out.sort(key=lambda p: (-(p["ballots"] or 0), p["name"]))
        result = {"electorate": key, "places": out, "failed": failed, "counted": len(out), "source": source.BASE}
        _cache[key] = (time.monotonic(), result)
        return result
