"""Builds the 2026 Israeli legislative (Knesset) election's static data
files, the same "static/data/*.json + *.geojson, fetched directly by the
frontend" convention Kazakhstan/Russia/etc. already use (see
ingestion/build_kazakhstan_election_results.py's own module docstring
for the full convention this mirrors).

Real, confirmed electoral-system fact this whole build is built around
(see app/services/israel_client.py's own module docstring for the full
detail): the Knesset's 120 seats are elected by closed-list proportional
representation in ONE SINGLE NATIONWIDE CONSTITUENCY -- there is no real
electoral-district system, so nothing this module builds ever allocates
a seat by district. The real 6 official Districts (Machozot) this module
draws are a geographic DISPLAY layer only (same non-seat-determining
role Kazakhstan's own 20 divisions play), built from the SAME "leading
bloc" grain the source itself actually publishes (see below) -- never a
fabricated per-party breakdown finer than that.

Real sources:
  - National party roster + (once counted, official) real national
    result: English Wikipedia's own "2026 Israeli legislative election"
    page -- see israel_client.py's own module docstring for the real
    pre-/post-election page-shape split this handles. Carries the real
    official SEATS (Bader-Ofer apportionment), never computed by this
    app itself.
  - Real LIVE (not yet official) national vote counts/turnout, while
    counting is still in progress and Wikipedia's own editor-maintained
    result hasn't been posted yet: Israel's own Central Elections
    Committee, via its real per-locality data.gov.il feed -- see
    app/services/israel_cec_client.py's own module docstring. Prefers
    Wikipedia's own official result the moment it's posted.
  - Real per-district BLOC totals (Right-wing / Center-left / Arab
    parties / Other), once counted: the same Wikipedia page's own real
    "Coalition results by district" wikitable (see israel_client.py
    again).
  - Real district boundaries: Natural Earth's own 10m admin-1 file --
    confirmed live 2026-09-23 to carry exactly the real 6 official
    Districts as their own distinct shapes (Central, Haifa, Jerusalem,
    Northern, Southern, Tel Aviv). Real Judea and Samaria Area is NOT
    among them -- Natural Earth's own Israel boundary follows the
    internationally-recognized (pre-1967) line, the same real "never
    draw disputed territory as settled" policy this app already applies
    to Russia's own disputed constituencies (see russia_duma_client.py).

Produces:
  - app/static/data/israel_regions.geojson -- real boundaries for the
    real 6 Districts.
  - app/static/data/israel_country.geojson -- Israel's own real whole-
    country outline, unioned from those same 6 shapes.
  - app/static/data/israel_election_results.json -- real national party
    roster/result + real per-district bloc totals once published.

Usage:
  python -m ingestion.build_israel_election_results
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

import httpx
import requests
import shapely.geometry
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from app.services import call_characterization as characterization
from app.services import israel_cec_client as cec
from app.services import israel_cec_sources as cec_sources
from app.services import israel_client as client
from app.services import seat_projection, vote_projection
from ingestion import batch_log
from ingestion.atomic_write import atomic_write_json
from ingestion.israel_leader_photos import photo_for
from ingestion.israel_party_names import shorten

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
CEC_ROSTER_CACHE = Path(__file__).resolve().parent.parent / "data" / "israel_cec_roster.json"

# Same real Natural Earth 10m admin-1 file every other custom-built
# country map in this app (Kazakhstan/Russia/Morocco/Algeria) already
# uses -- confirmed live 2026-09-23 to carry exactly 6 real Israel
# features, one per real official District.
NATURAL_EARTH_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_1_states_provinces.geojson"

# Real, confirmed-live (2026-09-23) adm1_code -> real English display
# name, read directly off Natural Earth's own real "name_en"/"type_en"
# fields for every feature with admin=="Israel" -- matches
# israel_client.DRAWN_DISTRICT_NAMES exactly (that set is what the real
# "Coalition results by district" wikitable itself calls these same 6
# real places, confirmed against the already-decided 2022 election page).
SHAPE_NAME: dict[str, str] = {
    "ISR-3055": "Central",
    "ISR-3054": "Haifa",
    "ISR-3058": "Jerusalem",
    "ISR-3056": "Northern",
    "ISR-3053": "Southern",
    "ISR-3057": "Tel Aviv",
    "ISR-JS": "Judea and Samaria",
}

# Real, individually-sourced colors for this app's own choropleth, same
# "well-known real branding, individually cross-referenced -- not an
# exhaustive official Pantone/hex audit" bar this app already applies to
# Kazakhstan's/Germany's own minor-party colors. Where a real, directly-
# sourced hex was actually found (RZP-Zehut via Wikidata P465; Amcha
# Yisrael/New Economic Party via the 2022 Israeli election page's own
# real inline colorN= field, confirmed live -- see israel_client.py's
# own PartyResult.color, preferred over this table when the LIVE page
# itself gives one), that real sourced value is used instead of this
# table's own fallback. Keyed by the real party name as Wikipedia's own
# {{Infobox legislative election}}/{{Election results}} templates give
# it (post-_strip_wikilink).
PARTY_COLORS: dict[str, str] = {
    "Likud": "#0038B8",
    "Together (Israel)": "#6A3D9A",
    "Together": "#6A3D9A",
    "Shas": "#002D72",
    "Blue and White (political party)": "#1E3A8A",
    "Blue and White": "#1E3A8A",
    "RZP–Zehut": "#044595",
    "Religious Zionist Party–Zehut": "#7B3F00",
    "Religious Zionist Party": "#7B3F00",
    "RZP": "#7B3F00",                      # the same party under its short display name; a brown of its own so it is not mistaken for Likud's blue
    "United Torah Judaism": "#000000",
    "Otzma Yehudit": "#FFC800",
    "Yisrael Beiteinu": "#0057B7",
    "Ra'am": "#159957",
    "Joint List": "#DA251D",
    "Democrats": "#DC241F",
    "The Democrats (Israel)": "#DC241F",
    "New Hope": "#00A19A",
    "Noam": "#1B5E20",
    "Yashar (political party)": "#4A4A4A",
    "Amcha Yisrael": "#8301D2",
    "Reservists–NEP": "#FEB414",
    "The Reservists (political party)–New Economic Party": "#FEB414",
    "Haredi Public": "#F5C518",
}
# Real, plain neutral grey -- same role as Morocco's own
# MOROCCO_PARTY_FALLBACK_COLOR (see app/static/js/map_app.js): used only
# for a real party this table has no individually-sourced color for
# (mostly the real ~22 minor lists that never made Wikipedia's own
# infobox, or a real small list only the eventual {{Election results}}
# template's own full roster reveals), never a guess dressed up as that
# party's own real branding.
PARTY_FALLBACK_COLOR = "#8A8A8A"

# Real Hebrew core-brand substrings -- links the CEC's own real Hebrew
# ballot list names (see israel_cec_client.py's own module docstring;
# confirmed live e.g. "הליכוד בהנהגת בנימין נתניהו לראשות הממשלה" for
# Likud) back to this table's own English party names above, so a real
# LIVE result (Hebrew name, from the CEC) can still show this app's own
# already-known leader/color (English name, from Wikipedia) rather than
# falling back to a flat grey swatch with no leader line. Matched by
# SUBSTRING against the real Hebrew CORE brand name only (never the
# "headed by <leader>" clause after it, which is real but changes more
# often and isn't needed for a real, stable match) -- confirmed
# individually against the real 2022 (25th Knesset) CEC ballot names
# while building this table; a brand-new 2026 merged list (e.g.
# "Together", Bennett+Lapid's real new joint brand) has no real prior
# Hebrew ballot name to source a substring from yet, so it's
# deliberately left OUT here rather than guessed -- it'll still show its
# own real live vote count, just without a matched leader/color, until
# a real one can be confirmed.
PARTY_HEBREW_SUBSTRINGS: dict[str, str] = {
    "הליכוד": "Likud",
    "כחול לבן": "Blue and White",
    "התאחדות הספרדים": "Shas",
    "יהדות התורה": "United Torah Judaism",
    "ישראל ביתנו": "Yisrael Beiteinu",
    "הציונות הדתית": "RZP–Zehut",
    "עוצמה יהודית": "Otzma Yehudit",
    "הרשימה הערבית": "Ra'am",
    "רע\"ם": "Ra'am",
    "חד\"ש": "Joint List",
    "תע\"ל": "Joint List",
    "הרשימה המשותפת": "Joint List",
    "נעם": "Noam",
    "תקווה חדשה": "New Hope",
    "יש עתיד": "Together",
}


def _resolve_live_party_name(hebrew_name: str) -> str:
    """Real English display name for a real Hebrew CEC ballot name (see
    PARTY_HEBREW_SUBSTRINGS's own docstring) -- the Hebrew name itself,
    unresolved, when no real substring match exists (never a guess)."""
    for substring, english_name in PARTY_HEBREW_SUBSTRINGS.items():
        if substring in hebrew_name:
            return english_name
    return hebrew_name

# Real bloc colors for the district choropleth -- see israel_client.py's
# own module docstring on why bloc-level (not per-party) is the real
# grain the source itself publishes. Right-wing/Center-left match this
# app's own established US red/blue convention loosely (never literally
# "Republican red" -- these are Israeli blocs, not US parties); Arab
# parties uses the same real green already used for Ra'am above (the
# largest, longest-serving real Arab-Israeli party); Other stays neutral.
BLOC_COLORS = {
    "right_wing": "#0038B8",
    "center_left": "#DC241F",
    "arab_parties": "#159957",
    "other": "#8A8A8A",
}
BLOC_LABELS = {
    "right_wing": "Right-wing bloc",
    "center_left": "Center-left bloc",
    "arab_parties": "Arab parties",
    "other": "Other parties",
}


def _cw_orient(geom):
    """Same real d3-geo-compatible re-orientation as kazakhstan's/
    algeria's/antigua's own build scripts."""
    if geom.geom_type == "Polygon":
        return orient(geom, sign=-1.0)
    return shapely.geometry.MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])


async def fetch_natural_earth_israel() -> list[dict]:
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as http_client:
        resp = await http_client.get(NATURAL_EARTH_URL)
        resp.raise_for_status()
        raw = resp.json()
    return [f for f in raw["features"] if f["properties"].get("admin") == "Israel"]


def build_regions_geojson(ne_features: list[dict]) -> dict:
    ne_by_code = {f["properties"].get("adm1_code"): f for f in ne_features}
    out_features = []
    for shape_id, name in SHAPE_NAME.items():
        feat = ne_by_code.get(shape_id)
        if feat is None:
            print(f"  WARNING: real Natural Earth shape '{shape_id}' ({name}) not found -- skipped")
            continue
        geom = shapely.geometry.shape(feat["geometry"]).simplify(0.01, preserve_topology=True)
        geom = _cw_orient(geom)
        out_features.append({
            "type": "Feature",
            "id": shape_id,
            "properties": {"id": shape_id, "name": name},
            "geometry": shapely.geometry.mapping(geom),
        })
    return {"type": "FeatureCollection", "features": out_features}


def build_country_geojson(ne_features: list[dict]) -> dict:
    """Israel's own real whole-country outline -- unioned from the same
    real 6 Natural Earth shapes build_regions_geojson draws (unlike
    Kazakhstan's own build_country_geojson, there's no real disjoint 7th
    piece here: Natural Earth's Israel coverage IS just these 6)."""
    geoms = [shapely.geometry.shape(feat["geometry"]) for feat in ne_features]
    union = unary_union(geoms)
    simplified = _cw_orient(union.simplify(0.01, preserve_topology=True))
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "ISR",
            "properties": {"name": "Israel"},
            "geometry": shapely.geometry.mapping(simplified),
        }],
    }


# Real Wikipedia disambiguation suffixes this page's own real field
# values carry verbatim (e.g. "party2 = Together (Israel)", "party4 =
# Blue and White (political party)" -- both real plain text on the page
# itself, not a wikilink with display text this app's own israel_client.
# _strip_wikilink would already have resolved away) -- these exist only
# because ANOTHER real Wikipedia article shares the bare name, never
# because the real party's own branding includes this suffix, so it's
# stripped here for display, after PARTY_COLORS/leader-matching (which
# both key off the real, unstripped name straight from the page).
_DISAMBIGUATION_SUFFIX_RE = re.compile(r"\s*\((?:political party|political alliance|Israel)\)\s*$")


def _display_name(name: str) -> str:
    return _DISAMBIGUATION_SUFFIX_RE.sub("", name).strip()


# The polling average's party names -> the ballot-list names used here.
_POLL_NAME_ALIASES = {"democrats": "the democrats", "rzp": "religious zionist party and zehut", "b&w": "blue and white", "beiteinu": "beiteinu",
                      "religious zionism-zehut": "religious zionist party and zehut", "the reservists-new economic": "the reservists and the economic party", "nep": "the reservists and the economic party"}
_MAJOR_FALLBACK = 10_000


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", shorten(_display_name(name or "")).strip().lower())


def _major_ranks() -> dict[str, int]:
    """Rank of every party in the polling average (1 = highest average), read from the published israel_polls.json. The parties polled at all are the major ones: they head every list ahead
    of the many small ballot lists. Empty (every party ranks alike) when the polling file is missing."""
    try:
        averaged = json.loads((STATIC_DATA_DIR / "israel_polls.json").read_text(encoding="utf-8"))["averaged"]
    except (OSError, ValueError, KeyError):
        return {}
    ranks: dict[str, int] = {}
    for i, entry in enumerate(averaged):
        key = _norm(entry.get("party", ""))
        ranks[_POLL_NAME_ALIASES.get(key, key)] = i
    return ranks


def _canon(name: str) -> str:
    key = _norm(name)
    return _POLL_NAME_ALIASES.get(key, key)


def _major_rank(name: str) -> int:
    """Sort key: position in the polling average, else after every polled party."""
    return _major_ranks().get(_canon(name), _MAJOR_FALLBACK)


def _poll_leaders() -> dict[str, str]:
    """{canonical party name: leader} from the published polling average (a leader the Wikipedia infobox does not name)."""
    try:
        averaged = json.loads((STATIC_DATA_DIR / "israel_polls.json").read_text(encoding="utf-8"))["averaged"]
    except (OSError, ValueError, KeyError):
        return {}
    leaders = {"the reservists and the economic party": "Yoaz Hendel"}               # the Reservists' leader, as Wikipedia's infobox named him before it dropped that entry
    leaders.update({_canon(e.get("party", "")): e["leader"] for e in averaged if e.get("leader")})
    return leaders


def add_district_progress(results: dict, baseline: dict | None = None) -> dict:
    """Gives each district an estimated counted share: its valid votes so far over the valid votes expected there. The expectation is the district's valid votes in the previous Knesset election
    (ingestion/israel_district_baseline.py), scaled by the growth of the national electorate -- an ESTIMATE (no feed publishes district totals), flagged as one. A district with no baseline gets nothing."""
    if baseline is None:
        try:
            baseline = json.loads((Path(__file__).resolve().parent.parent / "data" / "israel_district_baseline.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return results
    electorate = results.get("electorate") or (results.get("turnout") or {}).get("eligibleVoters")
    for district in results.get("districts") or []:
        slot = (baseline.get("districts") or {}).get(district.get("id"))
        counted = district.get("totalVotes") or 0
        if not slot or not slot.get("valid") or not baseline.get("nationalEligible") or not counted:
            continue
        growth = (electorate / baseline["nationalEligible"]) if electorate else 1.0
        expected = max(round(slot["valid"] * growth), round(counted / 0.999))
        district.update({"expectedValidVotes": expected, "countedShare": min(counted / expected, 0.999), "countedShareEstimated": True})
    return results


def _geographic_districts(live_summary) -> tuple[list[dict], dict | None]:
    """District entries (votes by LIST, the leading list) built from the CEC's per-locality results joined by LOCALITY CODE to the CBS register's official district (data/israel_locality_codes.json, built by
    ingestion/israel_locality_codes.py), then to the existing shape ids. Votes the join cannot place (a locality outside the six districts, an unknown code, the double-envelope ballots, a list letter with no
    name) stay out of every district and are reported by kind in the coverage -- nothing is spread, and the coverage is mapping coverage, not the share of ballots counted."""
    if live_summary and live_summary.source_info.get("method") == "civicapi":
        return ([{**d, "name": SHAPE_NAME.get(d["id"])} for d in live_summary.geographic_districts], dict(live_summary.geographic_coverage))
    if not live_summary or not getattr(live_summary, "localities", None):
        return [], None
    from ingestion import israel_locality_districts as geo

    try:
        codes_file = json.loads(Path(geo.CODES_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        codes_file = {"localities": {}}
    try:
        name_table = json.loads(geo.OUT.read_text(encoding="utf-8"))["localities"]
    except (OSError, ValueError, KeyError):
        name_table = {}
    letters = {k: _display_name(_resolve_live_party_name(v)) for k, v in live_summary.party_letters}
    placed = geo.aggregate_by_district(live_summary.localities, letters, codes_file.get("localities"), name_table)
    out = []
    for shape_id, by_party in placed["districts"].items():
        total = sum(by_party.values())
        top = max(by_party.values())
        leaders = [name for name, votes in by_party.items() if votes == top]
        out.append({"id": shape_id, "name": SHAPE_NAME.get(shape_id), "votesByParty": by_party, "totalVotes": total, "localitiesReporting": placed["localitiesReporting"].get(shape_id, 0), "leadingParty": leaders[0] if len(leaders) == 1 and top > 0 else None, "tiedParties": leaders if len(leaders) > 1 else None})
    buckets = placed["buckets"]
    coverage = {"buckets": buckets, "totalVotesRead": placed["total"], "assignedShare": (buckets["assigned"] + buckets["assignedByNameFallback"]) / placed["total"] if placed["total"] else None,
                "diagnostics": placed["diagnostics"], "largestUnmapped": placed["largestUnmapped"],
                "basis": f"each locality joined by its code to the CBS register's district ({codes_file.get('vintage')}); mapping coverage, not the share of ballots counted"}
    return out, coverage


def carry_last_good_counts(results: dict, previous: dict | None) -> dict:
    """An official-feed outage cannot replace known votes with empty/older data."""
    if not previous:
        return results
    old_sources = previous.get("sources") or {}
    official_info = old_sources.get("cecSourceInfo") or old_sources.get("cecFileInfo")
    old_has_votes = any((p.get("votes") or 0) > 0 for p in previous.get("parties", []))
    new_has_votes = any((p.get("votes") or 0) > 0 for p in results.get("parties", []))
    if results.get("isFinal") and new_has_votes:
        return results
    missing_roster = not results.get("sources", {}).get("wikipedia") and not results.get("parties") and previous.get("parties")
    if (old_has_votes and (official_info or not new_has_votes)) or missing_roster:
        for key in ("parties", "turnout", "electorate", "invalidVotes", "isLive", "isFinal"):
            if key in previous:
                results[key] = previous[key]
        if official_info:
            results["sources"]["cecSourceInfo"] = {**official_info, "stale": True}
        results["sources"]["lastGoodNational"] = True
        # Keep a previous projection labelled with its existing state, but do
        # not generate a new projection from an unchanged, unavailable source.
        for key in ("projection", "seatProjection"):
            if key in previous:
                results[key] = {**previous[key], "stale": True} if isinstance(previous[key], dict) else previous[key]
    return results


def carry_last_good_districts(results: dict, previous: dict | None) -> dict:
    """When this run has no geographic returns (the export is gone, failed to parse, or the feed is blocked) but the last published file did, keep those districts and mark their coverage stale with their
    own as-of time, so a source outage never blanks the map and an old snapshot is never presented as current. Nothing is merged into this run's national totals."""
    if not previous or any(d.get("votesByParty") for d in results.get("districts", [])):
        return results
    old = [d for d in previous.get("districts") or [] if d.get("votesByParty")]
    if not old:
        return results
    coverage = dict(previous.get("districtCoverage") or {})
    coverage["stale"] = True
    coverage["staleSince"] = coverage.get("asOf") or previous.get("generatedAt")
    results["districts"] = old
    results["districtCoverage"] = coverage
    return results


def _party_color(name: str, inline_color: str | None) -> str:
    if inline_color:
        return inline_color
    return PARTY_COLORS.get(name, PARTY_FALLBACK_COLOR)


def build_results_json(
    wikitext: str,
    live_summary: cec.LiveNationalSummary | None = None,
) -> dict:
    national_electorate = client.parse_electorate(wikitext)
    election_results = client.parse_election_results(wikitext)
    infobox_parties = client.parse_infobox_parties(wikitext)
    # Wikipedia adds the {{Election results}} table before the vote with every party at zero, and its editors fill it in AS THE COUNT COMES IN. Votes in the table are therefore a live count, not a
    # result: the election is FINAL only once all 120 seats are allocated in it.
    has_votes = any((p.votes or 0) > 0 for p in election_results)
    seats_allocated = sum((p.seats or 0) for p in election_results)
    total_votes = sum((p.votes or 0) for p in election_results)
    # Editors may fill the seat column from a projection while the count is still partial, so a full seat column alone does not make it final: the votes behind it must also be a plausible whole
    # electorate's worth (turnout in Israeli Knesset elections has never been below ~50%).
    count_complete = not national_electorate or total_votes >= 0.45 * national_electorate
    is_final = has_votes and seats_allocated >= KNESSET_SEATS and count_complete
    has_official = is_final
    wiki_live = has_votes and not is_final
    # Real, live (not yet official) -- see israel_cec_client.py's own
    # module docstring: real votes are counted and published by the CEC
    # well before Wikipedia's editor-maintained {{Election results}}
    # template catches up. Only used to build parties_json when
    # election_results is empty AND live_summary actually has real
    # resolved party votes -- an official Wikipedia result, once posted,
    # always wins (it carries the real official SEATS this module never
    # computes itself, see that module's own docstring on why).
    is_live = bool(not has_official and live_summary and live_summary.votes_by_party_name)
    wiki_total = sum((p.votes or 0) for p in election_results)

    if has_official:
        parties_json = [{
            "name": _display_name(p.name),
            "leader": next((ip.leader for ip in infobox_parties if ip.name == p.name), None),
            "color": _party_color(p.name, p.color),
            "votes": p.votes,
            "seats": p.seats,
            "seatChange": p.seat_change,
        } for p in sorted(election_results, key=lambda p: (-(p.votes or 0), _major_rank(p.name)))]
    elif is_live:
        # Real live vote counts/percentages, real official seats still
        # pending -- see israel_cec_client.py's own module docstring on
        # why this module never computes Israel's own real Bader-Ofer
        # seat apportionment itself. live_summary's own real party names
        # are in Hebrew (the CEC's own real ballot names) -- resolved to
        # this module's own known English name via PARTY_HEBREW_
        # SUBSTRINGS where possible so the real leader/color this app
        # already has still shows; the real, unresolved Hebrew name
        # itself is shown as a last resort rather than hidden.
        parties_json = []
        poll_leader = _poll_leaders()
        for hebrew_name, votes in sorted(live_summary.votes_by_party_name.items(), key=lambda kv: (-kv[1], _major_rank(_resolve_live_party_name(kv[0])))):
            resolved_name = _resolve_live_party_name(hebrew_name)
            matched_infobox = next((ip for ip in infobox_parties if _canon(ip.name) == _canon(resolved_name)), None)
            parties_json.append({
                "name": _display_name(resolved_name),
                "leader": (matched_infobox.leader if matched_infobox else None) or poll_leader.get(_canon(resolved_name)),
                "color": _party_color(resolved_name, None),
                "votes": votes,
                "pct": (votes / live_summary.valid_votes * 100) if live_summary.valid_votes else None,
                "seats": None,
                "seatChange": None,
                "currentSeats": matched_infobox.current_seats if matched_infobox else None,
                "lastElectionSeats": matched_infobox.last_election_seats if matched_infobox else None,
            })
    elif wiki_live:
        # A count in progress as Wikipedia's editors have posted it: votes and share, seats still pending (never "New for 2026" or a seat change: nothing is final).
        poll_leader = _poll_leaders()
        parties_json = []
        for p in sorted(election_results, key=lambda p: (-(p.votes or 0), _major_rank(p.name), _display_name(p.name))):
            ip = next((i for i in infobox_parties if _canon(i.name) == _canon(p.name)), None)
            parties_json.append({
                "name": _display_name(p.name),
                "leader": (ip.leader if ip else None) or poll_leader.get(_canon(p.name)),
                "color": _party_color(p.name, p.color),
                "votes": p.votes or 0,
                "pct": ((p.votes or 0) / wiki_total * 100) if wiki_total else None,
                "seats": None,
                "seatChange": None,
                "currentSeats": ip.current_seats if ip else None,
                "lastElectionSeats": ip.last_election_seats if ip else None,
            })
    elif election_results:
        # Before the vote Wikipedia's results table already lists EVERY list on the ballot (all at zero): that is the real ballot, so it is the roster -- major (polled) parties first, then the
        # rest alphabetically. Leaders and outgoing-seat fields come from the infobox where it names the party, else from the polling average.
        poll_leader = _poll_leaders()
        parties_json = []
        for p in sorted(election_results, key=lambda p: (_major_rank(p.name), _display_name(p.name))):
            ip = next((i for i in infobox_parties if _canon(i.name) == _canon(p.name)), None)
            parties_json.append({
                "name": _display_name(p.name),
                "leader": (ip.leader if ip else None) or poll_leader.get(_canon(p.name)),
                "color": _party_color(p.name, p.color),
                "votes": None,
                "seats": None,
                "seatChange": None,
                "currentSeats": ip.current_seats if ip else None,
                "lastElectionSeats": ip.last_election_seats if ip else None,
            })
    else:
        # Real, pre-election state -- see israel_client.parse_infobox_
        # parties's own docstring: real current (25th Knesset) standing,
        # no real 2026 vote/seat data exists to show yet.
        parties_json = [{
            "name": _display_name(p.name),
            "leader": p.leader,
            "color": _party_color(p.name, None),
            "votes": None,
            "seats": None,
            "seatChange": None,
            "currentSeats": p.current_seats,
            "lastElectionSeats": p.last_election_seats,
        } for p in sorted(infobox_parties, key=lambda p: (_major_rank(p.name), -(p.current_seats or 0), _display_name(p.name)))]

    turnout_json = None
    if live_summary:
        # Real, live turnout figures -- reported regardless of whether
        # is_live's own real per-party letter crosswalk resolved (a real
        # eligible-voters/votes-cast/valid-votes count needs no real
        # letter->party mapping at all, so it's honest to show this even
        # when live_summary.votes_by_party_name came back empty).
        turnout_json = {
            # The export may contain only localities with counted returns.
            # Their registered voters are not the national electorate.
            "eligibleVoters": national_electorate,
            "eligibleVotersReportingLocalities": live_summary.eligible_voters,
            "votesCast": live_summary.votes_cast,
            "disqualified": live_summary.disqualified,
            "validVotes": live_summary.valid_votes,
            "localitiesReporting": live_summary.localities_reporting,
            "percentReporting": live_summary.source_info.get("percentReporting"),
        }

    if turnout_json is None and wiki_live:
        invalid = client.parse_invalid_votes(wikitext) or 0
        turnout_json = {
            "eligibleVoters": client.parse_electorate(wikitext), "votesCast": wiki_total + invalid, "disqualified": invalid, "validVotes": wiki_total,
            "localitiesReporting": None, "source": "wikipedia",
        }

    district_blocs = client.parse_district_bloc_results(wikitext)
    geo_districts, district_coverage = _geographic_districts(live_summary)
    districts_json = geo_districts if live_summary else [{
        "id": next((sid for sid, nm in SHAPE_NAME.items() if nm == d.name), None),
        "name": d.name,
        "votesByBloc": d.votes_by_bloc,
        "totalVotes": d.total_votes,
        "leadingBloc": d.leading_bloc,
    } for d in district_blocs]

    return {
        "electionDate": client.ELECTION_DATE,
        # Polls close at 22:00 Israel time (a statutory fixed hour); stored with its zone so the map computes "has the poll closed" from the instant, never from a UTC date.
        "pollsClose": datetime.fromisoformat(f"{client.ELECTION_DATE}T22:00:00").replace(tzinfo=ZoneInfo("Asia/Jerusalem")).isoformat(),
        "totalSeats": 120,
        "isFinal": is_final,
        "isLive": is_live or wiki_live,
        "electorate": national_electorate,
        "invalidVotes": live_summary.disqualified if live_summary else client.parse_invalid_votes(wikitext),
        "turnout": turnout_json,
        "parties": parties_json,
        "districts": districts_json,
        "districtCoverage": district_coverage,
        "blocColors": BLOC_COLORS,
        "blocLabels": BLOC_LABELS,
    }


# The CEC publishes no "share of ballots counted", only eligible voters and ballots counted so far, so the share counted is estimated against the turnout the 2022 Knesset election
# actually had (70.6% of eligible voters, CEC). It is an estimate, labelled as such in the reasons; a very different turnout moves it, which is why it only ever feeds the
# Too Early / Too Close to Call label and never a call.
PRIOR_TURNOUT = 0.706


# The CEC feed has no geography to model the uncounted ballots by (only national totals as localities report), and localities do not report in a representative order (small towns before the big
# cities, Arab and ultra-Orthodox localities late), so the national "unit" carries a wide extra error rather than pretending the counted split is a fair sample of the rest.
EXTRA_UNIT_SD = 0.08
KNESSET_SEATS = 120
KNESSET_THRESHOLD = 0.0325


# A colour chosen on purpose, overriding the source's: the Religious Zionist Party's blue was mistaken for Likud's.
CSS_COLORS = {"black": "#000000", "teal": "#008080", "salmon": "#FA8072", "beige": "#F5F5DC", "pink": "#FFC0CB", "orange": "#FFA500", "brown": "#A52A2A", "indigo": "#4B0082", "gold": "#FFD700"}


def clean_color(value):
    """A hex colour as written, or a CSS colour name (the party infobox sometimes gives "#teal") converted to its hex; anything else is None (the fallback grey applies)."""
    text = str(value or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", text):
        return text
    return CSS_COLORS.get(text.lstrip("#").lower())


# Lists with no colour in the source get one of their own, so two lists are never painted the same grey: Yashar (Eisenkot) and NEP (Hendel).
COLOR_OVERRIDES = {"Yashar": "#00A6A6", "NEP": "#5B6C8F", "RZP": "#7B3F00", "Religious Zionist Party": "#7B3F00", "Religious Zionist Party–Zehut": "#7B3F00"}

# The major coalitions, as Israeli political reporting groups the 2026 lists: Netanyahu's governing bloc, the opposition to it, and the Arab parties. Only lists whose side is unambiguous are placed; every other
# list stays in "other" rather than being assigned a side. This is an editorial grouping (it is not a result the CEC publishes and no list is bound to it), so the map says "by coalition" and names the lists.
COALITIONS = [
    {"key": "coalition", "name": "Netanyahu bloc", "color": "#0038B8", "members": ["Likud", "Shas", "UTJ", "Otzma", "RZP"]},
    {"key": "opposition", "name": "Opposition bloc", "color": "#DC241F", "members": ["Yashar", "Together", "Democrats", "Beiteinu", "NEP"]},
    {"key": "arab", "name": "Arab parties", "color": "#159957", "members": ["Joint List", "Ra'am"]},
]
OTHER_COALITION = {"key": "other", "name": "Other lists", "color": "#8A8A8A"}


def coalition_of(party_name: str) -> str:
    for coalition in COALITIONS:
        if party_name in coalition["members"]:
            return coalition["key"]
    return OTHER_COALITION["key"]


def add_coalitions(results: dict) -> dict:
    """`coalitions`: each coalition's votes and share of the counted vote, with the leader of its largest list standing for it, plus every district's votes by coalition (`votesByCoalition`, `leadingCoalition`)
    so the map can shade by coalition. Nothing here is a vote count of its own: it is the sum of the lists' own counted votes."""
    parties = [p for p in results.get("parties", []) if p.get("votes")]
    total = sum(p["votes"] for p in parties)
    if not total:
        results.pop("coalitions", None)
        return results
    rows = []
    for definition in COALITIONS + [OTHER_COALITION]:
        members = [p for p in parties if coalition_of(p["name"]) == definition["key"]]
        votes = sum(p["votes"] for p in members)
        if not members:
            continue
        top = max(members, key=lambda p: p["votes"])
        row = {"key": definition["key"], "name": definition["name"], "color": definition["color"], "votes": votes, "pct": 100 * votes / total, "lists": [p["name"] for p in sorted(members, key=lambda p: -p["votes"])]}
        if definition["key"] != "other":
            row.update({"leader": top.get("leader"), "leaderList": top["name"], "photo": top.get("photo")})
        rows.append(row)
    results["coalitions"] = {"rows": sorted(rows, key=lambda r: (r["key"] == "other", -r["votes"])), "basis": "an editorial grouping of the lists (not a CEC result); lists not clearly in one bloc are 'other'"}
    for district in results.get("districts") or []:
        by_party = district.get("votesByParty")
        if not by_party:
            continue
        sums: dict[str, int] = {}
        for name, votes in by_party.items():
            key = coalition_of(name)
            sums[key] = sums.get(key, 0) + votes
        top_votes = max(sums.values()) if sums else 0
        leaders = [k for k, v in sums.items() if v == top_votes and top_votes > 0]
        district["votesByCoalition"] = sums
        district["leadingCoalition"] = leaders[0] if len(leaders) == 1 else None
    return results


def add_coalition_seats(results: dict, draws=None, allocator=None, previous: dict | None = None) -> dict:
    """Each coalition's seats in the Knesset and the change on the last election. While the count is live they are PROJECTED: every simulated final count (the same draws the per-list seat ranges come from) is
    allocated by Bader-Ofer and the seats are summed by coalition, so the middle value and the 5th-95th percentile range are those of the coalition's own total (not a sum of the lists' ranges), together with the chance of
    holding 61 seats. Once the lists' seats are official they are simply added up. The change is against the same lists' seats at the last election (lastElectionSeats), the basis the per-list arrows use."""
    rows = (results.get("coalitions") or {}).get("rows") or []
    parties = results.get("parties", [])
    before = {row["key"]: sum((p.get("lastElectionSeats") or 0) for p in parties if coalition_of(p["name"]) == row["key"]) for row in rows}
    majority = KNESSET_SEATS // 2 + 1
    if draws and allocator:
        tallies: dict[str, list[int]] = {row["key"]: [] for row in rows}
        for votes in draws:
            allocation = allocator(votes)
            sums: dict[str, int] = {}
            for name, seats in allocation.items():
                key = coalition_of(name)
                sums[key] = sums.get(key, 0) + seats
            for key in tallies:
                tallies[key].append(sums.get(key, 0))
        # The bloc projection: which coalition holds the most seats in the simulated final counts. Same standard as the party call (app/services/vote_projection.py): called at 99.5%, kept until it falls
        # below 95%, and never called while the count is still "too early".
        contenders = [row["key"] for row in rows if row["key"] != "other"]
        wins = {key: 0 for key in contenders}
        if not contenders:
            draws = None
        if contenders:
            for i in range(len(draws)):
                top = max(tallies[key][i] for key in contenders)
                leaders = [key for key in contenders if tallies[key][i] == top]
                if len(leaders) == 1:
                    wins[leaders[0]] += 1
            lead_key = max(wins, key=wins.get)
            probability = wins[lead_key] / len(draws)
            standing = ((previous or {}).get("coalitions") or {}).get("projection") or {}
            held = standing.get("state") == "PROJECTED" and standing.get("leader") == lead_key
            state = "PROJECTED" if probability >= (0.95 if held else 0.995) else "UNCALLED"
            results["coalitions"]["projection"] = {"state": state, "leader": lead_key, "winProbability": round(probability, 5), "basis": "most seats in the simulated final counts", "model": "coalition-seats/1"}
        for row in rows:
            counts = sorted(tallies[row["key"]])
            row["seats"] = {"seats": seat_projection._percentile(counts, 0.5), "low": seat_projection._percentile(counts, 0.05), "high": seat_projection._percentile(counts, 0.95),
                            "chanceMajority": round(sum(1 for c in counts if c >= majority) / len(counts), 3), "previousSeats": before[row["key"]], "projected": True}
    elif parties and all(p.get("seats") is not None for p in parties if p.get("votes")):
        for row in rows:
            total = sum((p.get("seats") or 0) for p in parties if coalition_of(p["name"]) == row["key"])
            row["seats"] = {"seats": total, "low": total, "high": total, "chanceMajority": 1.0 if total >= majority else 0.0, "previousSeats": before[row["key"]], "projected": False}
    return results


def _stale_draws(results: dict, previous: dict | None = None) -> None:
    """The last good counts carry no fresh projection (none is generated from an unchanged, unavailable source), but the coalition seat ranges are a function of those same counts: the same simulated final counts
    are drawn from them and summed by coalition. Marked stale with the rest of the carried seat block."""
    turnout = results.get("turnout") or {}
    parties = [p for p in results.get("parties", []) if p.get("votes")]
    feed_pct = turnout.get("percentReporting")
    if len(parties) < 2 or not turnout.get("validVotes") or not (isinstance(feed_pct, (int, float)) and not isinstance(feed_pct, bool) and 0 < feed_pct < 100):
        return
    counted = {p["name"]: p["votes"] for p in parties}
    done = turnout["validVotes"]
    unit = vote_projection.ProjectionUnit("national", "national", counted, done, max(round(done / (feed_pct / 100)), done))
    draws = vote_projection.sample_final_votes([unit], counted, samples=800, extra_unit_sd=EXTRA_UNIT_SD)
    add_coalition_seats(results, draws, lambda v: seat_projection.bader_ofer(v, seats=KNESSET_SEATS, threshold=KNESSET_THRESHOLD), previous)
    if (results.get("coalitions") or {}).get("projection"):
        results["coalitions"]["projection"]["stale"] = True
    for row in (results.get("coalitions") or {}).get("rows", []):
        if row.get("seats"):
            row["seats"]["stale"] = True


def add_party_seat_changes(results: dict) -> dict:
    """Fill omitted deltas only from an actual previous-election baseline."""
    for party in results.get("parties", []):
        seats, before = party.get("seats"), party.get("lastElectionSeats")
        if party.get("seatChange") is None and type(seats) is int and type(before) is int and seats >= 0 and before >= 0:
            party["seatChange"] = seats - before
    return results


def with_call_characterization(results: dict, previous: dict | None = None) -> dict:
    """Adds, to a live results dict, `projection` (the decision-desk call for the largest party, app/services/vote_projection.py), `seatProjection` (each party's Bader-Ofer seats projected from
    the count so far, with a range, app/services/seat_projection.py) and `callCharacterization` ({state, label, reasons} or null, app/services/call_characterization.py)."""
    # The results table may omit seat deltas. Use its stored, sourced
    # previous-election baseline where available, preserving explicit deltas.
    add_party_seat_changes(results)
    add_district_progress(results)
    add_coalitions(results)
    turnout = results.get("turnout") or {}
    parties = [p for p in results["parties"] if p.get("votes")]
    votes = [p["votes"] for p in parties]
    eligible, cast = results.get("electorate") or turnout.get("eligibleVoters"), turnout.get("votesCast")
    fraction = min(cast / (eligible * PRIOR_TURNOUT), 1.0) if eligible and cast is not None else None
    # The civicAPI feed carries no ballots-cast total, but publishes its own "percent reporting": the counted valid vote over that fraction is the expected valid vote, so the projection (and the votes left)
    # can run in valid-vote units. Only a percentage strictly between 0 and 100 is used.
    feed_pct = turnout.get("percentReporting")
    from_feed = cast is None and isinstance(feed_pct, (int, float)) and not isinstance(feed_pct, bool) and 0 < feed_pct < 100 and bool(turnout.get("validVotes"))
    if from_feed:
        fraction = feed_pct / 100
    batches = batch_log.record_batch("israel_knesset26", f"{turnout.get('localitiesReporting')}:{turnout.get('validVotes')}") if turnout else None
    common = dict(live=bool(turnout) and not results["isFinal"], is_final=results["isFinal"], counted_votes=turnout.get("validVotes"), fraction_counted=fraction, batches=batches, contenders=len(votes))
    projection = None
    if common["live"] and ((eligible and cast) or from_feed) and len(parties) >= 2:
        early = characterization.characterize(called=False, **common)
        counted = {p.get("name") or f"list-{i}": p["votes"] for i, p in enumerate(parties)}
        if from_feed:
            cast = turnout["validVotes"]
            expected_cast = max(round(cast / fraction), cast)
        else:
            expected_cast = max(round(eligible * PRIOR_TURNOUT), cast)
        unit = vote_projection.ProjectionUnit("national", "national", counted, cast, expected_cast)
        projected_result = vote_projection.project([unit], counted, extra_unit_sd=EXTRA_UNIT_SD)
        standing = dict((previous or {}).get("projection") or {})
        if projected_result and standing.get("candidate") == shorten(projected_result.leader):
            standing["candidate"] = projected_result.leader                      # the stored file carries short party names; compare like with like
        projection = vote_projection.decide(projected_result, previous=standing or None, too_early=bool(early and early.state == characterization.TOO_EARLY))
        results["projection"] = projection
        draws = vote_projection.sample_final_votes([unit], counted, samples=800, extra_unit_sd=EXTRA_UNIT_SD)
        invalid_ratio = (turnout.get("disqualified") or 0) / turnout["validVotes"] if turnout.get("validVotes") else 0.0
        seat_block = seat_projection.project_seats(
            draws, invalid_ratio, seats=KNESSET_SEATS, allocator=lambda v: seat_projection.bader_ofer(v, seats=KNESSET_SEATS, threshold=KNESSET_THRESHOLD),
        )
        majority = KNESSET_SEATS // 2 + 1
        for i, p in enumerate(parties):
            entry = seat_block.get(p.get("name") or f"list-{i}")
            if entry is not None:
                entry["previousSeats"] = p.get("lastElectionSeats") or 0          # a party with no 2022 seats is new (or had none): every seat is a gain
        results["seatProjection"] = {"final": False, "total": KNESSET_SEATS, "majority": majority, "thresholdPct": KNESSET_THRESHOLD * 100, "agreements": "not modelled", "lists": seat_block}
        add_coalition_seats(results, draws, lambda v: seat_projection.bader_ofer(v, seats=KNESSET_SEATS, threshold=KNESSET_THRESHOLD), previous)
        if (results.get("coalitions") or {}).get("projection") and early and early.state == characterization.TOO_EARLY:
            results["coalitions"]["projection"]["state"] = "UNCALLED"       # nothing is called while too little of the vote is counted
    projected = bool(projection and projection["state"] == "PROJECTED")
    result = characterization.characterize(called=projected or characterization.leader_decided(votes, fraction), **common)
    results["callCharacterization"] = characterization.as_json(result)
    if not any((row.get("seats") for row in (results.get("coalitions") or {}).get("rows", []))):
        add_coalition_seats(results)                         # official lists' seats add up to the coalitions' (a no-op while there are none)
    return results


async def build_and_write_all() -> dict:
    # Wikipedia is the roster/secondary source (leaders, colours, posted seats); the CEC's own locality data is the primary count. Neither outage blanks the map: with Wikipedia
    # down the CEC counts still publish (roster fields fall back to what the previous file carried), and with both down the last good file stays untouched.
    out_path = STATIC_DATA_DIR / "israel_election_results.json"
    try:
        previous_results = json.loads(out_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous_results = None
    # Wikipedia and export parsing are blocking; keep them off FastAPI's loop.
    try:
        cached_roster = json.loads(CEC_ROSTER_CACHE.read_text(encoding="utf-8"))
        cached_letters = cached_roster.get("partyLetters", {}) if cached_roster.get("election") == 26 else {}
    except (OSError, ValueError, AttributeError):
        cached_letters = {}
    if not isinstance(cached_letters, dict):
        cached_letters = {}
    try:
        wikitext = await asyncio.to_thread(client.fetch)
    except (requests.RequestException, httpx.HTTPError, ValueError) as exc:
        print(f"  WARNING: Wikipedia roster fetch failed ({exc}) -- using cached metadata and official exports")
        wikitext = None
    wikipedia_ok = wikitext is not None
    if not wikipedia_ok:
        print("  WARNING: Wikipedia page not reachable -- continuing from the CEC feed and the last good file")
        wikitext = ""
    if wikipedia_ok:
        from ingestion.israel_cec_import import parse_list_symbols

        fresh_letters = parse_list_symbols(wikitext)
        if fresh_letters:
            cached_letters = fresh_letters
            try:
                atomic_write_json(CEC_ROSTER_CACHE, {"election": 26, "source": "Wikipedia electoral symbols table", "partyLetters": fresh_letters})
            except OSError as exc:
                print(f"  WARNING: roster cache could not be saved: {exc}")

    live_summary, attempts = await cec_sources.collect(26, wikitext)
    if live_summary and cec_sources.older_than_published(live_summary, previous_results):
        attempts.append({"method": "freshness_guard", "status": "older_or_undated_snapshot_rejected"})
        live_summary = None
    if live_summary and live_summary.source_info.get("method") != "civicapi":
        from dataclasses import replace

        old_info = ((previous_results or {}).get("sources") or {}).get("cecSourceInfo") or {}
        old_letters = old_info.get("partyLetters", {}) if old_info.get("election") == 26 else {}
        letters = {**old_letters, **cached_letters, **dict(live_summary.party_letters)}
        live_summary = replace(cec.summarize_national(list(live_summary.localities), letters, 26), source_info=live_summary.source_info)
    manual_file = bool(live_summary and live_summary.source_info.get("method") == "manual")

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    out_path = STATIC_DATA_DIR / "israel_election_results.json"
    if not wikipedia_ok and live_summary is None and not previous_results:
        raise RuntimeError("neither the CEC feed nor Wikipedia is reachable -- keeping the last good israel_election_results.json")
    results_json = await asyncio.to_thread(build_results_json, wikitext, live_summary)
    if live_summary and not results_json.get("electorate") and previous_results and previous_results.get("electionDate") == client.ELECTION_DATE:
        # A temporary roster-source failure must not turn a partial locality
        # electorate into the national denominator used for remaining votes.
        results_json["electorate"] = previous_results.get("electorate")
        results_json["turnout"]["eligibleVoters"] = previous_results.get("electorate")
    if live_summary and previous_results:
        roster = {p["name"]: p for p in previous_results.get("parties", [])}
        for party in results_json["parties"]:
            previous_party = roster.get(party["name"]) or roster.get(shorten(party["name"])) or {}
            for key in ("leader", "color", "currentSeats", "lastElectionSeats"):
                if previous_party.get(key) is not None and not (key == "color" and previous_party[key] == PARTY_FALLBACK_COLOR and party.get("color") not in (None, PARTY_FALLBACK_COLOR)):
                    party[key] = previous_party[key]
    civic_feed = bool(live_summary and live_summary.source_info.get("method") == "civicapi")
    if civic_feed:
        for party in results_json["parties"]:
            party["leader"] = party.get("leader") or live_summary.leaders.get(shorten(party["name"]))
    results_json["sources"] = {"cec": live_summary is not None and not manual_file and not civic_feed,
        "civicapi": civic_feed, "cecFile": manual_file, "wikipedia": wikipedia_ok, "cecAttempts": attempts}
    if live_summary:
        info = {**live_summary.source_info, "partyLetters": dict(live_summary.party_letters)}
        results_json["sources"]["cecSourceInfo"] = info
        if manual_file:
            results_json["sources"]["cecFileInfo"] = info
        if results_json.get("districtCoverage") is not None:
            results_json["districtCoverage"]["asOf"] = info.get("asOf")
            results_json["districtCoverage"]["retrievedAt"] = info.get("retrievedAt")
            results_json["districtCoverage"]["source"] = {
                "manual": "official CEC export, manually imported", "website_export": "official CEC download",
                "browser_capture": "official CEC CSV captured in browser", "ckan_datastore": "government open-data snapshot",
                "ckan_export": "government open-data export",
                "civicapi": "civicAPI regional results (third-party feed)",
            }.get(info.get("method"), "official CEC local returns")
    if not live_summary or not live_summary.votes_by_party_name:
        results_json = carry_last_good_counts(results_json, previous_results)
    for party in results_json["parties"]:
        party["photo"] = photo_for(party.get("leader"))
        party["color"] = clean_color(party.get("color")) or PARTY_FALLBACK_COLOR
        if party["name"] in COLOR_OVERRIDES:
            party["color"] = COLOR_OVERRIDES[party["name"]]          # wins over a colour carried from an earlier file
    results_json = carry_last_good_districts(results_json, previous_results)
    if results_json.get("sources", {}).get("lastGoodNational"):
        results_json["callCharacterization"] = None
        add_district_progress(results_json)                 # the last good counts still get the district estimates and the coalition sums
        add_coalitions(results_json)
        _stale_draws(results_json, previous_results)
    else:
        results_json = await asyncio.to_thread(with_call_characterization, results_json, previous_results)
    results_json = shorten(results_json)
    if previous_results and any((p.get("votes") or 0) > 0 for p in previous_results.get("parties", [])) and not results_json.get("parties"):
        raise RuntimeError("refusing to replace known party results with an empty roster; keeping the last good file")
    atomic_write_json(STATIC_DATA_DIR / "israel_election_results.json", results_json)
    live_note = (", LIVE (civicAPI regional returns)" if civic_feed else f", LIVE ({results_json['turnout']['localitiesReporting']} localities reporting)") if results_json.get("turnout") else ""
    print(
        f"Wrote israel_election_results.json ({len(results_json['parties'])} parties, "
        f"{len(results_json['districts'])} district(s) reported, final={results_json['isFinal']}{live_note})"
    )

    regions_path = STATIC_DATA_DIR / "israel_regions.geojson"
    country_path = STATIC_DATA_DIR / "israel_country.geojson"
    if not regions_path.exists() or not country_path.exists():
        print("Fetching real Israel boundaries (one-time, ~40MB source)...")
        ne_features = await fetch_natural_earth_israel()
        if not regions_path.exists():
            regions_geojson = build_regions_geojson(ne_features)
            atomic_write_json(regions_path, regions_geojson)
            print(f"Wrote israel_regions.geojson ({len(regions_geojson['features'])} shapes)")
        if not country_path.exists():
            country_geojson = build_country_geojson(ne_features)
            atomic_write_json(country_path, country_geojson)
            print("Wrote israel_country.geojson")
    else:
        print("israel_regions.geojson/israel_country.geojson already exist -- skipping (boundaries don't change)")

    return results_json


async def main() -> None:
    await build_and_write_all()


if __name__ == "__main__":
    asyncio.run(main())
