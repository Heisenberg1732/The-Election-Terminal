"""The Early Voting Map's data (Data Maps & Tools): ballots requested and cast early, by state and county, and how that compares with the 2022 general election.

Static inputs written by ingestion builders (no collection on a map request):
  * app/static/data/early_vote.json -- 2026 counts from civicAPI's Early Vote Tracker (ingestion/build_early_vote.py): per state and category (`requested` mail ballots, `returned` mail ballots,
    `inperson` early votes), the statewide total and, where the state publishes it, each county's, split by the voter's REGISTERED PARTY. These are ballots, not votes: no early-vote file says
    how anyone voted, and a state that does not publish party reports only "Unspecified".
  * app/static/data/early_vote_2022_base.json -- how many ballots were counted in 2022 and how many of them were cast early (EAC's 2022 EAVS, ingestion/build_eavs_2022.py).
  * Official NC/FL adapters and NBC's separately labelled statewide voter-file tracker.
  * early_vote_county_parties.json / early_vote_pdi.json -- dated county supplements
    where the turnout feed has no complete party split. Texas is observed March
    early/mail primary history, Louisiana is registration, California is mail-return
    registration. Unknown history stays unknown. Supplements never change turnout.

"Ballots cast early" = mail ballots returned + in-person early votes. "How much of the vote early voting will account for" is shown only as what 2022 looked like (early ballots / all ballots counted
in the 2022 general election) next to how much of 2022's total vote is already in -- a guide, not a forecast. A state or county either input does not cover shows "data unavailable".
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

STATIC = Path(__file__).resolve().parent.parent / "static" / "data"
MODES = ("lead",)
DEM, REP, UNSPECIFIED = "Democratic", "Republican", "Unspecified"

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}


def _read(name: str) -> dict:
    path = STATIC / name
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    with _lock:
        cached = _cache.get(name)
        if cached and cached[0] == mtime:
            return cached[1]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        _cache[name] = (mtime, data)
        return data


def early_vote_data() -> dict:
    return _read("early_vote.json")


OFFICIAL_FILES = ("early_vote_official_nc.json", "early_vote_official_fl.json")      # one reviewed adapter per file (ingestion/official_*_early_vote.py)
SELECTABLE = ("requested", "returned", "inperson")                                    # categories a source may supply for the map; `outstanding` (FL) is kept but never summed


def official_data() -> dict:
    """{"states": {ST: entry}} merged from every official adapter file; a state has one official entry."""
    states: dict[str, dict] = {}
    for name in OFFICIAL_FILES:
        for abbr, entry in (_read(name).get("states") or {}).items():
            states[abbr] = entry
    return {"states": states}


def official_wins(civ: dict | None, off: dict | None) -> bool:
    """One source for the ballots-cast categories of a state, so returned + in-person never mixes vintages or definitions: an official source is used only when it supplies BOTH returned and in-person
    and is at least as recent as civicAPI for each of them. Otherwise civicAPI's stays, and the official figures remain a cross-check (see early_vote_coverage)."""
    if not off:
        return False
    cats = off.get("categories") or {}
    if "returned" not in cats or "inperson" not in cats:
        return False
    civ_cats = (civ or {}).get("categories") or {}
    return all((cats[c].get("snapshotDate") or "") >= ((civ_cats.get(c) or {}).get("snapshotDate") or "") for c in ("returned", "inperson"))


def state_data_for(abbr: str | None) -> dict | None:
    """The state's categories from ONE source for returned + in-person (see official_wins); `requested` always comes from civicAPI unless the official source supplies it. Each block carries
    `source` ("official" or "civicapi"). Nothing is ever added across sources: they describe the same ballots."""
    if not abbr:
        return None
    civ = (early_vote_data().get("states") or {}).get(abbr)
    off = official_data()["states"].get(abbr)
    categories = {c: {**b, "source": "civicapi"} for c, b in ((civ or {}).get("categories") or {}).items()}
    context = {"party_context": {"basis": "optional_registration", "comparison": "major_parties",
                                "basisLabel": "Recorded party affiliation", "scope": "cast"}} if abbr == "AR" else {}
    if not official_wins(civ, off):
        return {"categories": categories, **context} if civ else None
    for category, block in (off.get("categories") or {}).items():
        if category in SELECTABLE:
            categories[category] = {**block, "source": "official", "checkedAt": off.get("checkedAt"), "status": off.get("status", "ok")}
    return {"categories": categories, **context}


def base_2022() -> dict:
    return _read("early_vote_2022_base.json")


# ---- names ----------------------------------------------------------------------------------------------------------------------------------------------------------
_SUFFIX = re.compile(r"\s+(county|parish|borough|census area|municipality|city and borough|town|township)$")


def norm_name(name: str, *, strip_suffix: bool = True) -> str:
    text = re.sub(r"[^a-z0-9 ]", "", (name or "").lower().replace("saint ", "st ").replace("st.", "st").replace("&", "and"))
    text = re.sub(r"\s+", " ", text).strip()
    return _SUFFIX.sub("", text) if strip_suffix else text


def match_counties(feed_names: list[str], counties: list[tuple[str, str]]) -> dict[str, str]:
    """{feed name: County.fips} by name within one state, trying stricter keys first (exact with suffix, then county/parish/borough suffix stripped, then also " city" stripped, then spaces ignored).
    A key only counts when it names exactly one county; a name that matches nothing, or is ambiguous at every level, is left out."""
    levels = (
        lambda n: norm_name(n, strip_suffix=False),
        lambda n: norm_name(n),
        lambda n: re.sub(r"\s+city$", "", norm_name(n)),
        lambda n: re.sub(r"\s+city$", "", norm_name(n)).replace(" ", ""),
    )
    tables = []
    for key in levels:
        table: dict[str, list[str]] = {}
        for fips, name in counties:
            table.setdefault(key(name), []).append(fips)
        tables.append(table)
    out: dict[str, str] = {}
    for feed in feed_names:
        for key, table in zip(levels, tables):
            hit = table.get(key(feed))
            if hit and len(hit) == 1:
                out[feed] = hit[0]
                break
    return out


# ---- counts ---------------------------------------------------------------------------------------------------------------------------------------------------------
def bucket(parties: dict[str, int] | None) -> dict[str, Any]:
    """{total, dem, rep, ind, unspecified, party_reported}: independents are everyone registered with no party or a minor party. A count labelled "Unspecified" next to real Democratic/Republican
    counts (Kentucky: ~6-11% of ballots, close to its ~11% of voters registered with neither major party) is the remainder -- voters registered with another party or none -- and is counted with the
    independents; a bucket that is ALL "Unspecified" (California, Georgia, ...) has no party information at all and reports none."""
    parties = parties or {}
    dem, rep = parties.get(DEM, 0), parties.get(REP, 0)
    unspecified = parties.get(UNSPECIFIED, 0)
    total = sum(parties.values())
    remainder_is_other = unspecified > 0 and (dem > 0 or rep > 0)
    ind = total - dem - rep - (0 if remainder_is_other else unspecified)
    return {"total": total, "dem": dem, "rep": rep, "ind": ind, "unspecified": 0 if remainder_is_other else unspecified, "party_reported": total > 0 and (unspecified == 0 or remainder_is_other)}


def _combine(parts: list[dict[str, Any]]) -> dict[str, Any] | None:
    parts = [p for p in parts if p is not None]
    if not parts:
        return None
    return {
        "total": sum(p["total"] for p in parts), "dem": sum(p["dem"] for p in parts), "rep": sum(p["rep"] for p in parts), "ind": sum(p["ind"] for p in parts),
        "unspecified": sum(p["unspecified"] for p in parts), "party_reported": all(p["party_reported"] for p in parts if p["total"] > 0) and any(p["total"] > 0 for p in parts),
    }


def _entry(state_data: dict, category: str, county: str | None) -> dict | None:
    block = (state_data.get("categories") or {}).get(category)
    if not block:
        return None
    parties = block["statewide"] if county is None else (block.get("counties") or {}).get(county)
    return None if parties is None else bucket(parties)


STALE_AFTER_DAYS = 2              # a state/category whose own snapshot is this many days older than the newest one is flagged stale (its numbers stay, labelled by their own date)
PARTIAL_BELOW = 0.92              # county-feed ballots below this share of the statewide voter-file total: the state leaves a category (usually in-person early votes) out of its county files


def _record(state_data: dict, county: str | None) -> dict[str, Any]:
    requested = _entry(state_data, "requested", county)
    returned = _entry(state_data, "returned", county)
    inperson = _entry(state_data, "inperson", county)
    # A large Other/no-affiliation share does not invalidate observed D/R
    # counts. Arkansas's registration form makes party optional. Missing-party
    # categories are already excluded by bucket/_combine, without a guessed
    # statewide percentage threshold.
    return {"requested": requested, "returned": returned, "inperson": inperson, "cast": _combine([returned, inperson])}


def _base_for(base_state: dict | None, db_fips: str | None, statewide: bool = False) -> dict | None:
    """{total, early} of 2022 ballots for the state, or for one county/town (aggregating EAVS jurisdictions to the County row's own fips format). A jurisdiction whose early count was unusable is left
    out of both numbers; if those left-out jurisdictions are more than 5% of the area's ballots the area is unavailable (None) rather than published from a partial sum."""
    if not base_state:
        return None
    if statewide:
        if not base_state.get("valid_total") or base_state["valid_total"] < 0.95 * base_state["total"]:
            return None
        return {"total": base_state["valid_total"], "early": base_state["early"]}
    jurisdictions = base_state.get("jurisdictions") or {}
    if not db_fips:
        return None
    if len(db_fips) == 10:                          # town-level rows: the 5-digit town code identifies a town within its state (CT's planning-region county codes differ from EAVS's old counties)
        parts = [v for key, v in jurisdictions.items() if len(key) == 10 and key[5:] == db_fips[5:]]
    else:
        parts = [v for key, v in jurisdictions.items() if key[:5] == db_fips]
    if not parts:
        return None
    usable = [v for v in parts if v[1] is not None]
    everything = sum(v[0] for v in parts)
    covered = sum(v[0] for v in usable)
    if not usable or not everything or covered < 0.95 * everything:
        return None
    return {"total": covered, "early": sum(v[1] for v in usable)}


def _share(base: dict | None) -> float | None:
    return base["early"] / base["total"] if base and base["total"] else None


def _pct_of_2022(record: dict, base: dict | None) -> float | None:
    cast = record["cast"]
    return cast["total"] / base["total"] if cast and base and base["total"] else None


def _leader(record: dict, *, major_only: bool = False) -> tuple[str, float] | None:
    """Group lead as a share of all recorded ballots. `major_only` compares
    recorded D/R affiliations without treating no-affiliation/other as a party;
    an empty leader marks a recorded D/R tie. No counts are redistributed.
    """
    cast = record["cast"]
    if not cast or not cast["party_reported"] or not cast["total"]:
        return None
    if major_only:
        if not cast["dem"] and not cast["rep"]:
            return None
        difference = cast["dem"] - cast["rep"]
        return ("dem" if difference > 0 else "rep" if difference < 0 else "", abs(difference) / cast["total"])
    ranked = sorted((("dem", cast["dem"]), ("rep", cast["rep"]), ("ind", cast["ind"])), key=lambda item: -item[1])
    return ranked[0][0], (ranked[0][1] - ranked[1][1]) / cast["total"]


def _public(bucket_: dict | None) -> dict | None:
    return None if bucket_ is None else {k: bucket_[k] for k in ("total", "dem", "rep", "ind", "party_reported")}


def _abbr(db: Session, fips: str) -> str | None:
    from app.models.election import State

    state = db.get(State, fips)
    return state.abbr if state else None


def category_freshness(state_data: dict, newest: str | None) -> dict[str, dict]:
    """Per category: the source's own snapshot date, when this app last checked, the retention status and whether it lags the newest snapshot by more than STALE_AFTER_DAYS."""
    from datetime import date, timedelta

    out = {}
    for category, block in (state_data.get("categories") or {}).items():
        snapshot = block.get("snapshotDate")
        stale = False
        if snapshot and newest:
            try:
                stale = date.fromisoformat(snapshot) < date.fromisoformat(newest) - timedelta(days=STALE_AFTER_DAYS)
            except ValueError:
                stale = False
        out[category] = {"snapshotDate": snapshot, "checkedAt": block.get("checkedAt"), "status": block.get("status", "ok"), "stale": stale, "source": block.get("source", "civicapi")}
    return out


def history(abbr: str, history_dir: Path | None = None) -> dict:
    """Daily history of a state's statewide early ballots cast, from the dated aggregates the collector keeps (data/early_vote_history/<source>/<date>.json.gz): per source and date, returned and
    in-person totals and the change since that source's previous snapshot. A negative change is shown as a correction, not as ballots removed; nothing is summed across sources."""
    import gzip

    from app.services.early_vote_collector import HISTORY_DIR

    root = history_dir or HISTORY_DIR
    out: dict[str, list[dict]] = {}
    if not root.exists():
        return {"state": abbr, "sources": out}
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        points = []
        for path in sorted(folder.glob("*.json.gz")):
            try:
                with gzip.open(path, "rt", encoding="utf-8") as handle:
                    saved = json.load(handle)
            except (OSError, ValueError):
                continue
            state_data = None
            for payload in (saved.get("files") or {}).values():
                state_data = (payload.get("states") or {}).get(abbr) or state_data
            if not state_data:
                continue
            categories = state_data.get("categories") or {}
            totals = {c: sum((categories.get(c, {}).get("statewide") or {}).values()) for c in ("returned", "inperson") if c in categories}
            if totals:
                points.append({"date": path.name.removesuffix(".json.gz"), **totals, "cast": sum(totals.values())})
        for previous, point in zip([None] + points, points):
            if previous:
                point["change"] = point["cast"] - previous["cast"]
                point["correction"] = point["change"] < 0
        if points:
            out[folder.name] = points
    return {"state": abbr, "sources": out}


def _official_demographics(abbr: str | None) -> dict | None:
    """Gender / race / ethnicity of ballots cast where an official source publishes them (North Carolina), as published: undesignated groups stay in; a voter-file model is never used here."""
    entry = official_data()["states"].get(abbr) if abbr else None
    demographics = entry.get("demographics") if entry else None
    if not demographics:
        return None
    return {"basis": demographics.get("basis"), "asOf": entry.get("asOf"), **{key: demographics[key] for key in ("gender", "race", "ethnicity") if key in demographics}}


def _official_county_gender(abbr: str | None) -> dict[str, dict[str, int]]:
    """{county name: {gender label: ballots cast}} where an official source publishes gender by county (North Carolina), as published. No source publishes age by county, so there is no age counterpart."""
    entry = official_data()["states"].get(abbr) if abbr else None
    return (((entry or {}).get("demographics") or {}).get("byCounty") or {}).get("gender") or {}


def _attach_county_gender(features: list[dict], abbr: str | None, counties: list) -> int:
    """Puts `gender_cast` ({female, male, undesignated, total}) on every county feature the official by-county gender file covers; returns how many. Names are matched to County rows like the
    party figures are."""
    by_name = _official_county_gender(abbr)
    if not by_name:
        return 0
    matched = match_counties(list(by_name), [(c.fips, c.name) for c in counties])
    by_fips = {fips_: by_name[name] for name, fips_ in matched.items()}
    attached = 0
    for feature in features:
        split = by_fips.get(feature["properties"]["fips"])
        if not split:
            continue
        female, male = split.get("FEMALE", 0), split.get("MALE", 0)
        undesignated = sum(n for label, n in split.items() if label not in ("FEMALE", "MALE"))
        feature["properties"]["gender_cast"] = {"female": female, "male": male, "undesignated": undesignated, "total": female + male + undesignated}
        attached += 1
    return attached


def nbc_data() -> dict:
    return _read("early_vote_nbc.json")


PARTY_PROFILE_FILES = ("early_vote_county_parties.json", "early_vote_pdi.json")


def county_party_profiles(abbr: str | None) -> dict:
    """Separately dated county aggregates, never added to the turnout feed."""
    entry = {}
    for name in PARTY_PROFILE_FILES:
        found = (_read(name).get("states") or {}).get(abbr)
        if found:
            entry = found
            break
    if abbr != "TX":
        return entry
    extra = (_read("early_vote_texas_history.json").get("states") or {}).get("TX") or {}
    if not extra.get("counties"):
        return entry
    from datetime import date

    result = {**entry, "basis": "primary_history", "historyCoverage": "early_mail_primary_2026",
              "counties": dict(entry.get("counties") or {})}
    names = {norm_name(name): name for name in result["counties"]}
    for name, row in extra["counties"].items():
        key = names.get(norm_name(name), name)
        old = result["counties"].get(key)
        try:
            lag = (date.fromisoformat((old or {}).get("asOfDate") or entry["asOfDate"]) - date.fromisoformat(row["asOfDate"])).days if old else 0
            if old and (lag > 2 or row["total"] < old["total"] * .98 or row["dem"] + row["rep"] < old["dem"] + old["rep"]):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        # A whole county snapshot replaces the limited snapshot. Never add
        # overlapping rosters, allocate unknowns, or relabel an older date.
        result["counties"][key] = row
    days = {row.get("asOfDate") or entry.get("asOfDate") for row in result["counties"].values()}
    result["asOfDates"] = sorted(day for day in days if day)
    result["asOfDate"] = max(result["asOfDates"], default=entry.get("asOfDate"))
    result["basisLabel"] = "Recorded 2026 primary participation"
    result["note"] = "Full March primary history is used where reviewed county records include Election Day; other counties retain limited early/mail history. Unknown histories are never estimated."
    return result


def _attach_party_profiles(features: list[dict], abbr: str | None, counties: list) -> dict | None:
    from datetime import date

    entry = county_party_profiles(abbr)
    if not entry or entry.get("basis") not in ("registration", "primary_history"):
        return None
    try:
        day = date.fromisoformat(entry["asOfDate"])
    except (KeyError, TypeError, ValueError):
        return None
    if day.year != 2026 or day > date.today():
        return None
    names = entry.get("counties") or {}
    matched = match_counties(list(names), [(c.fips, c.name) for c in counties])
    by_fips = {fips: names[name] for name, fips in matched.items()}
    count = 0
    aggregate = dict.fromkeys(("total", "dem", "rep", "ind", "unknown"), 0)
    meta_keys = ("basis", "basisLabel", "asOfDate", "source", "scope", "note", "checkedAt", "status", "historyCoverage", "asOfDates")
    meta = {k: entry.get(k) for k in meta_keys}
    meta["stale"] = (date.today() - day).days > STALE_AFTER_DAYS
    for feature in features:
        props = feature["properties"]
        row = by_fips.get(props["fips"])
        if not row or props.get("has_data"):
            continue  # preserve the existing complete party split
        keys = tuple(aggregate)
        if any(type(row.get(k)) is not int or row[k] < 0 for k in keys):
            continue
        if not row["total"] or row["total"] != sum(row[k] for k in keys[1:]):
            continue
        profile = {**meta, **{k: row[k] for k in keys}, **{k: row[k] for k in meta_keys if k in row}}
        try:
            row_day = date.fromisoformat(profile["asOfDate"])
        except (TypeError, ValueError):
            continue
        if row_day.year != 2026 or row_day > date.today():
            continue
        profile["stale"] = (date.today() - row_day).days > STALE_AFTER_DAYS
        # Unknown/no primary history is neither independent registration nor a
        # third party. Compare observed D/R histories; leave unknown unallocated.
        compared = ("dem", "rep") if entry["basis"] == "primary_history" else ("dem", "rep", "ind")
        ranked = sorted(compared, key=lambda key: -row[key])
        reported = row[ranked[0]] > 0
        margin = (row[ranked[0]] - row[ranked[1]]) / row["total"]
        props.update(party_profile=profile, has_data=reported,
                     leader=ranked[0] if reported and margin else None, margin=margin if reported else None)
        for key in aggregate:
            aggregate[key] += row[key]
        count += 1
    full_history = sum(f["properties"].get("party_profile", {}).get("historyCoverage") == "full_primary_2026" for f in features)
    return {**meta, **aggregate, "counties": count, "full_history_counties": full_history, "counties_in_source": len(names),
            "unmatched": sorted(set(names) - set(matched)), "counties_total": len(counties)} if count else None


def _nbc(abbr: str | None) -> dict | None:
    return (nbc_data().get("states") or {}).get(abbr) if abbr else None


def state_has_data(abbr: str | None) -> bool:
    return bool(abbr and (state_data_for(abbr) or _nbc(abbr)))


def headline_cast(state_data: dict | None, record: dict | None, nbc: dict | None) -> int | None:
    """The early-ballots-cast total the state panel leads with: the state's own count where an official source is in use, otherwise the statewide voter-file figure, otherwise the county feed's."""
    own = bool(state_data and ((state_data.get("categories") or {}).get("returned") or {}).get("source") == "official" and record and record["cast"])
    if own:
        return record["cast"]["total"]
    if nbc and nbc.get("cast") is not None:
        return nbc["cast"]
    return record["cast"]["total"] if record and record["cast"] else None


def expected_early_share(base: dict | None, cast: int | None) -> float | None:
    """The early + mail-in share of a general election's vote as the 2022 survey shows it -- unless this year's early ballots ALREADY exceed 2022's whole early total, which proves the 2022 pattern
    no longer describes the state (early voting was added or expanded since): then there is no honest estimate, so None. NBC publishes no expected-share figure to compare with; its 24% for Texas is
    registered voters who have already voted, a different quantity."""
    share = _share(base)
    if share is None or not base:
        return None
    if cast is not None and cast >= base["early"]:
        return None
    return share


def national_properties(abbr: str | None) -> dict:
    """Per-state flags/figures for the national view (states.geojson): civicAPI's counts where it has the state, else NBC's statewide ones."""
    data = state_data_for(abbr)
    nbc = _nbc(abbr)
    if not data and not nbc:
        return {"has_early_vote_data": False}
    record = _record(data, None) if data else None
    cast = record["cast"]["total"] if record and record["cast"] else (nbc or {}).get("cast")
    base = _base_for(base_2022().get("states", {}).get(abbr), None, statewide=True)
    return {
        "has_early_vote_data": True,
        "early_vote_cast": cast,
        "early_vote_share_2022": expected_early_share(base, headline_cast(data, record, nbc)),
        "early_vote_pct_of_registered": (nbc or {}).get("pct_of_registered"),
    }


def _nbc_public(nbc: dict | None, *, allow_modeled_party: bool = False) -> dict | None:
    """Expose recorded parties by default; Texas also shows labeled statewide
    TargetSmart estimates, without allocating them to counties.
    """
    if not nbc:
        return None
    facts = {key: nbc.get(key) for key in ("cast", "requested", "mail_cast", "in_person_cast", "registered", "pct_of_registered", "party_cast", "party_requested_pct", "party_source", "demographics_cast", "demographics_requested", "last_modified", "status", "checkedAt")}
    estimated = allow_modeled_party and facts.get("party_source") == "targetSmart"
    if facts.get("party_source") != "state" and not estimated:
        facts["party_cast"] = None
        facts["party_requested_pct"] = None
    facts["party_estimated"] = bool(estimated)
    party = facts.get("party_cast")
    if party is not None and not sum(party.values()) and facts.get("cast"):
        facts["party_cast"] = None                                       # all-zero parties beside real ballots (Kentucky) is a missing split, never "0%"
    return facts


def state_geojson(db: Session, fips: str, mode: str = "lead") -> dict:
    """FeatureCollection of the state's counties (their real geometry) shaded by which party holds the most early ballots cast there, plus a statewide `summary` (civicAPI's counts and NBC's)."""
    from app.models.election import County

    abbr = _abbr(db, fips)
    data = early_vote_data()
    state_data = state_data_for(abbr)
    nbc = _nbc(abbr)
    counties = db.query(County).filter(County.state_fips == fips).all()
    if not counties:
        from app.api.routes_map import TOWN_LEVEL_STATE_FIPS, seed_counties_for_state, seed_town_subdivisions_for_state

        (seed_town_subdivisions_for_state if fips in TOWN_LEVEL_STATE_FIPS else seed_counties_for_state)(db, fips)
        counties = db.query(County).filter(County.state_fips == fips).all()
    base_state = base_2022().get("states", {}).get(abbr) if abbr else None
    base = _base_for(base_state, None, statewide=True)
    nbc_summary = _nbc_public(nbc, allow_modeled_party=abbr == "TX")
    source_url = (data.get("source") or {}).get("url")

    if not state_data:
        summary = {"mode": mode, "has_data": bool(nbc), "state": abbr, "snapshot_date": data.get("snapshotDate"), "nbc": nbc_summary, "early_share_2022": expected_early_share(base, (nbc or {}).get("cast")),
                   "counties_with_data": 0, "counties_total": len(counties), "counties_in_feed": 0, "nbc_source_url": (nbc_data().get("source") or {}).get("url")}
        features = _features(counties, {}, None, base_state)
        summary["county_party_profile"] = None if abbr == "TX" else _attach_party_profiles(features, abbr, counties)
        return {"type": "FeatureCollection", "features": features, "summary": summary}

    # Each category's county names are matched to County rows on their own: two sources (or two categories) can spell the same county differently ("Anson" / "ANSON"), and one county must read the
    # same in every category. Figures are then keyed by County.fips.
    db_counties = [(c.fips, c.name) for c in counties]
    indexed: dict[str, dict] = {}
    feed_total = 0
    for category, block in state_data["categories"].items():
        names = list(block.get("counties") or {})
        feed_total = max(feed_total, len(names))
        matched_block = match_counties(names, db_counties)
        indexed[category] = {**block, "counties": {matched_block[name]: block["counties"][name] for name in names if name in matched_block}}
    matched_fips = set().union(*[set(block["counties"]) for block in indexed.values()]) if indexed else set()
    feed_by_fips = {fips_: fips_ for fips_ in matched_fips}
    features = _features(counties, feed_by_fips, {**state_data, "categories": indexed}, base_state)
    gender_counties = _attach_county_gender(features, abbr, counties)
    # Texas returns to turnout-only counties; statewide model totals must never
    # be mixed with partial primary-history matches or distributed geographically.
    party_profiles = None if abbr == "TX" else _attach_party_profiles(features, abbr, counties)

    record = _record(state_data, None)
    nbc_cast = (nbc or {}).get("cast")
    coverage = record["cast"]["total"] / nbc_cast if record["cast"] and nbc_cast else None
    with_value = sum(1 for f in features if f["properties"]["has_data"])
    summary = {
        "mode": mode, "has_data": True, "state": abbr, "snapshot_date": data.get("snapshotDate"),
        "published": sorted(state_data["categories"]), "requested": _public(record["requested"]), "returned": _public(record["returned"]), "inperson": _public(record["inperson"]), "cast": _public(record["cast"]),
        "base_2022": base, "early_share_2022": expected_early_share(base, headline_cast(state_data, record, nbc)), "estimate_exceeded": bool(base and _share(base) is not None and expected_early_share(base, headline_cast(state_data, record, nbc)) is None),
        "cast_pct_of_2022": _pct_of_2022(record, base),
        "requested_below_returned": bool(record["requested"] and record["returned"] and record["requested"]["total"] < record["returned"]["total"]),
        "county_coverage": coverage, "county_counts_partial": coverage is not None and coverage < PARTIAL_BELOW,
        "counties_with_data": with_value, "counties_total": len(counties), "counties_in_feed": feed_total, "counties_matched": len(matched_fips),
        "freshness": category_freshness(state_data, data.get("snapshotDate")),
        "demographics": _official_demographics(abbr), "county_gender_counties": gender_counties,
        "county_party_profile": party_profiles,
        "party_context": state_data.get("party_context"),
        "source_url": source_url, "nbc": nbc_summary, "nbc_source_url": (nbc_data().get("source") or {}).get("url"),
    }
    return {"type": "FeatureCollection", "features": features, "summary": summary}


def _features(counties: list, feed_by_fips: dict[str, str], state_data: dict | None, base_state: dict | None) -> list[dict]:
    features = []
    for county in counties:
        if not county.geometry_geojson:
            continue
        geometry = json.loads(county.geometry_geojson)["features"][0]["geometry"]
        props: dict[str, Any] = {"fips": county.fips, "name": county.name, "has_data": False}
        feed_name = feed_by_fips.get(county.fips)
        base = _base_for(base_state, county.fips)
        if state_data is not None and feed_name is not None:
            record = _record(state_data, feed_name)
            context = state_data.get("party_context")
            leader = _leader(record, major_only=bool(context and context.get("comparison") == "major_parties"))
            cast = record["cast"]
            left = max(0.0, 1 - cast["total"] / base["total"]) if cast and base and base["total"] else None
            props.update({
                "votes_left_share": left,
                "has_data": leader is not None, "leader": leader[0] if leader else None, "margin": leader[1] if leader else None,
                "requested": _public(record["requested"]), "returned": _public(record["returned"]), "inperson": _public(record["inperson"]), "cast": _public(record["cast"]),
                "base_2022": base, "early_share_2022": _share(base), "cast_pct_of_2022": _pct_of_2022(record, base),
            })
            if context:
                props["party_context"] = context
        features.append({"type": "Feature", "geometry": geometry, "properties": props})
    return features
