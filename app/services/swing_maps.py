"""Observed county/unit margin shifts: 2024 President -> a 2026 general trend.

Read-only. No vote allocation, independent-party inference, or synthetic baseline.
Exact House comparisons require complete county coverage. The general trend
can instead expose labeled regional House indicators where local data is absent.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
import hashlib
import json

from sqlalchemy import case, func, or_
from sqlalchemy.orm import aliased, contains_eager
from shapely.errors import ShapelyError

from app.models.election import (
    AlaskaHouseDistrict,
    AlaskaHouseDistrictHistoricalResult,
    Candidate,
    County,
    District,
    District2024,
    ElectionType,
    HistoricalCountyResult,
    HistoricalOfficeType,
    Office,
    OfficeType,
    Race,
    ResultSnapshot,
)

OFFICES = (
    OfficeType.SENATE,
    OfficeType.GOVERNOR,
    OfficeType.LIEUTENANT_GOVERNOR,
    OfficeType.ATTORNEY_GENERAL,
    OfficeType.SECRETARY_OF_STATE,
    OfficeType.OTHER_STATEWIDE,
    OfficeType.HOUSE,
    OfficeType.HOUSE_SPECIAL,
)


def party_side(value):
    value = str(value or "").strip().upper()
    if value in ("D", "DEM", "DEMOCRAT", "DEMOCRATIC", "DEMOCRATIC PARTY"):
        return "DEM"
    if value in ("R", "REP", "GOP", "REPUBLICAN", "REPUBLICAN PARTY"):
        return "REP"
    return "OTHER"


def unit_rows(db, fips):
    if fips == "02":
        return [(r.district_number, r.name, r.geometry_geojson) for r in db.query(AlaskaHouseDistrict).order_by(AlaskaHouseDistrict.district_number)]
    return [(r.fips, r.name, r.geometry_geojson) for r in db.query(County).filter(County.state_fips == fips).order_by(County.name)]


def unit_label(fips):
    if fips == "02":
        return "State House district"
    if fips == "11":
        return "Ward"
    if fips in ("09", "23", "25", "33", "44", "50"):
        return "Township"
    return "County"


def geometry_value(raw):
    """The stored boundary format is a FeatureCollection; accept geometries too."""
    from shapely.geometry import mapping, shape
    from shapely.ops import unary_union

    value = json.loads(raw)
    if value.get("type") == "FeatureCollection":
        geometries = [f["geometry"] for f in value.get("features", []) if f.get("geometry")]
        if not geometries:
            raise ValueError("Empty boundary")
        return geometries[0] if len(geometries) == 1 else mapping(unary_union([shape(g) for g in geometries]))
    if value.get("type") == "Feature":
        return value["geometry"]
    return value


def baseline(db, fips, ids):
    if fips == "02":
        rows = (
            db.query(AlaskaHouseDistrictHistoricalResult)
            .filter(AlaskaHouseDistrictHistoricalResult.year == 2024, AlaskaHouseDistrictHistoricalResult.office_type == HistoricalOfficeType.PRESIDENT)
            .all()
        )
    else:
        rows = (
            db.query(HistoricalCountyResult)
            .filter(HistoricalCountyResult.state_fips == fips, HistoricalCountyResult.year == 2024, HistoricalCountyResult.office_type == HistoricalOfficeType.PRESIDENT)
            .all()
        )
    grouped = defaultdict(list)
    for row in rows:
        key = row.county_fips or getattr(row, "source_county_fips", None)
        if key in ids:
            grouped[key].append(row)
    result = {}
    for key, records in grouped.items():
        # Repeated imports are not additional votes. Conflicting records cannot
        # be resolved by choosing the most convenient value or summing copies.
        values = {(r.dem_votes, r.rep_votes) for r in records}
        if len(values) != 1:
            result[key] = dict(valid=False, reason="Conflicting 2024 records for this unit")
            continue
        dem, rep = next(iter(values))
        if dem is None or rep is None or min(dem, rep) < 0 or dem + rep <= 0:
            continue
        result[key] = dict(valid=True, dem=dem, rep=rep, total=dem + rep, margin=100 * (rep - dem) / (rep + dem), sources=sorted({r.source_url for r in records if r.source_url}))
    return result


def geography(db, fips):
    features = []
    from shapely.geometry import shape

    for key, name, geometry in unit_rows(db, fips):
        if not geometry:
            continue
        try:
            geo = geometry_value(geometry)
            point = shape(geo).representative_point()
            if point.is_empty:
                continue
            features.append(dict(type="Feature", id=key, properties=dict(fips=key, name=name, label_point=[point.x, point.y]), geometry=geo))
        except (ValueError, TypeError, KeyError, ShapelyError):
            continue
    return dict(type="FeatureCollection", features=features, unit_label=unit_label(fips))


def race_query(db, fips):
    return (
        db.query(Race)
        .join(Office)
        .options(contains_eager(Race.office))
        .execution_options(all_election_years=True)
        .filter(Office.state_fips == fips, Office.type.in_(OFFICES), Race.election_type == ElectionType.GENERAL, Race.election_date >= date(2026, 1, 1), Race.election_date < date(2027, 1, 1))
    )


def race_label(race):
    names = {
        OfficeType.SENATE: "Senate",
        OfficeType.GOVERNOR: "Governor",
        OfficeType.HOUSE: "U.S. House",
        OfficeType.HOUSE_SPECIAL: "U.S. House special",
        OfficeType.LIEUTENANT_GOVERNOR: "Lieutenant governor",
        OfficeType.ATTORNEY_GENERAL: "Attorney general",
        OfficeType.SECRETARY_OF_STATE: "Secretary of state",
    }
    name = names.get(race.office.type, race.office.title or "Statewide election")
    if race.office.district:
        name += f" — District {race.office.district.lstrip('0') or '0'}"
    if race.is_runoff:
        name += " — runoff"
    return f"{name} ({race.election_date})"


def choices(db, fips):
    races = race_query(db, fips).all()
    race_ids = [r.id for r in races]
    parties = defaultdict(set)
    if race_ids:
        for rid, party in db.query(Candidate.race_id, Candidate.party).filter(Candidate.race_id.in_(race_ids), Candidate.withdrawn.is_(False)):
            parties[rid].add(party_side(party))
        local = {r[0] for r in db.query(Race.id).filter(Race.id.in_(race_ids), db.query(ResultSnapshot.id).filter(
            ResultSnapshot.race_id == Race.id, ResultSnapshot.county_fips.isnot(None), ResultSnapshot.votes.isnot(None)).exists())}
    else:
        local = set()
    rows = [dict(id=r.id, label=race_label(r), office=r.office.type.value, has_local_results=r.id in local, major_party_contest={"DEM", "REP"}.issubset(parties[r.id])) for r in races]
    preference = {kind.value: i for i, kind in enumerate(OFFICES)}
    rows.sort(key=lambda r: (not (r["has_local_results"] and r["major_party_contest"]), preference[r["office"]], r["label"]))
    return dict(baseline="2024 President", comparison_year=2026, races=rows, unit_label=unit_label(fips))


def _district_units(db, race, units):
    if race.office.type not in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL):
        return {key for key, _, _ in units}, None
    if race.office.state_fips == "02":  # the federal House seat is statewide
        return {key for key, _, _ in units}, None
    district_number = (race.office.district or "").lstrip("0") or "0"
    districts = db.query(District).filter(District.state_fips == race.office.state_fips).all()
    district = next((d for d in districts if (d.district_number.lstrip("0") or "0") == district_number), None)
    if race.office.type == OfficeType.HOUSE_SPECIAL:
        previous = db.query(District2024).filter(District2024.state_fips == race.office.state_fips).all()
        district = next((d for d in previous if (d.district_number.lstrip("0") or "0") == district_number), district)
    if district is None:
        return set(), "A matching House district boundary has not been loaded"
    if getattr(district, "is_at_large", False):
        return {key for key, _, _ in units}, None
    if not district.geometry_geojson:
        return set(), "A matching House district boundary has not been loaded"
    from shapely.geometry import shape

    try:
        boundary = shape(geometry_value(district.geometry_geojson))
        covered = {key for key, _, geo in units if geo and boundary.covers(shape(geometry_value(geo)))}
    except (ValueError, TypeError, KeyError, ShapelyError):
        return set(), "The House geography could not be verified"
    return covered, "Split counties or units outside this district lack a matching 2024 county-part baseline"


def _county_snapshots(db, race_id, *, local=True):
    # Same authority order as the existing results UI, but explicitly restrict
    # to first-choice local rows: different RCV rounds cannot be mixed.
    rank = (
        func.row_number()
        .over(
            partition_by=(ResultSnapshot.race_id, ResultSnapshot.county_fips, ResultSnapshot.candidate_id),
            order_by=(
                ResultSnapshot.votes.isnot(None).desc(),
                ResultSnapshot.is_final.desc(),
                case((ResultSnapshot.reporting_basis == "source_progress", -1.0), else_=func.coalesce(ResultSnapshot.pct_reporting, -1.0)).desc(),
                ResultSnapshot.timestamp.desc(),
                ResultSnapshot.id.desc(),
            ),
        )
        .label("rn")
    )
    race_ids = [race_id] if isinstance(race_id, int) else list(race_id)
    if not race_ids:
        return []
    subquery = (
        db.query(ResultSnapshot, rank)
        .filter(
            ResultSnapshot.race_id.in_(race_ids),
            ResultSnapshot.county_fips.isnot(None) if local else ResultSnapshot.county_fips.is_(None),
            or_(ResultSnapshot.round_number.is_(None), ResultSnapshot.round_number == 1),
        )
        .subquery()
    )
    snapshot = aliased(ResultSnapshot, subquery)
    return db.query(snapshot).filter(subquery.c.rn == 1).all()


def _local_count(candidates, snapshots):
    """One observed local contest; missing candidates are never zero-filled."""
    active_sides = {party_side(c.party) for c in candidates.values() if not c.withdrawn}
    if not {"DEM", "REP"}.issubset(active_sides):
        return None
    expected = {c.id for c in candidates.values() if not c.withdrawn and party_side(c.party) in ("DEM", "REP")}
    totals = {"DEM": 0, "REP": 0}
    seen = set()
    included = []
    for snapshot in snapshots:
        candidate = candidates.get(snapshot.candidate_id)
        side = party_side(candidate.party) if candidate else "OTHER"
        if side not in totals or snapshot.votes is None or snapshot.votes < 0:
            continue
        totals[side] += snapshot.votes
        seen.add(candidate.id)
        included.append(snapshot)
    total = totals["DEM"] + totals["REP"]
    if not expected.issubset(seen) or not total:
        return None
    return dict(
        dem=totals["DEM"],
        rep=totals["REP"],
        total=total,
        margin=100 * (totals["REP"] - totals["DEM"]) / total,
        final=all(bool(s.is_final) for s in included),
        updated_at=max(s.timestamp.isoformat() for s in included),
        providers=sorted({s.source_provider for s in included if s.source_provider}),
    )


def _contest_key(race):
    # Merge duplicate imports and successive rounds for the same office.
    kind = OfficeType.HOUSE if race.office.type == OfficeType.HOUSE_SPECIAL else race.office.type
    title = " ".join((race.office.title or "").casefold().split()) if kind == OfficeType.OTHER_STATEWIDE else ""
    return kind, (race.office.district or "0").lstrip("0") or "0", title


def trend(db, fips):
    """Equal-weight local margins, with a combined House delegation counting once.

    The vote selections retained for transparency are not unique voters. The
    displayed shares derive from the mean margin, not from pooled selections.
    Complete House county coverage contributes an exact local component. If no
    local component is usable, partial county-part votes or district-level margins
    can provide a labeled regional indicator. District indicators never claim a
    county vote count; neither population nor land area is used to allocate votes.
    """
    from shapely.geometry import shape
    from shapely.prepared import prep

    prepared = {}

    def indexed(boundary):
        if id(boundary) not in prepared:
            prepared[id(boundary)] = prep(boundary)
        return prepared[id(boundary)]

    units = unit_rows(db, fips)
    base = baseline(db, fips, {key for key, _, _ in units})
    races = race_query(db, fips).all()
    race_ids = [race.id for race in races]
    house_ids = [r.id for r in races if r.office.type in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL)]
    # Check existence before ranking historical batches. Superseded specials
    # can have years of snapshots; they cannot contribute to the latest round.
    has_report = (
        db.query(ResultSnapshot.id)
        .filter(
            ResultSnapshot.race_id == Race.id,
            ResultSnapshot.votes > 0,
            or_(ResultSnapshot.round_number.is_(None), ResultSnapshot.round_number == 1),
            or_(ResultSnapshot.county_fips.isnot(None), ResultSnapshot.race_id.in_(house_ids)),
        )
        .correlate(Race)
        .exists()
    )
    reported = {row[0] for row in db.query(Race.id).execution_options(all_election_years=True).filter(Race.id.in_(race_ids), has_report)} if race_ids else set()
    selected = {}
    for race in races:
        if race.id not in reported:
            continue
        key = _contest_key(race)
        previous = selected.get(key)
        if previous is None or (race.election_date, race.is_runoff, race.id) > (previous.election_date, previous.is_runoff, previous.id):
            selected[key] = race
    race_ids = [r.id for r in selected.values()]
    candidates = defaultdict(dict)
    if race_ids:
        for candidate in db.query(Candidate).filter(Candidate.race_id.in_(race_ids)):
            candidates[candidate.race_id][candidate.id] = candidate
    snapshots = defaultdict(lambda: defaultdict(list))
    statewide_ids = [r.id for r in selected.values() if r.office.type not in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL)]
    for snapshot in _county_snapshots(db, statewide_ids):
        snapshots[snapshot.race_id][snapshot.county_fips].append(snapshot)
    house_ids = [r.id for r in selected.values() if r.office.type in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL)]
    house_totals = defaultdict(list)
    components = defaultdict(list)
    house = []
    for race in selected.values():
        if race.office.type in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL):
            house.append(race)
            continue
        for key, values in snapshots[race.id].items():
            count = _local_count(candidates[race.id], values)
            if count:
                components[key].append(dict(label=race_label(race), race_ids=[race.id], **count))
    # House is the fallback, not a second ballot for already covered units.
    # This also avoids scanning lengthy House batch histories unnecessarily.
    missing_local = {key for key, _, _ in units if not components[key] and base.get(key, {}).get("valid")}
    if not missing_local:
        house = []

    # Preload each boundary once. A House family is usable only if the union of
    # locally reported districts covers the complete mapped unit.
    districts = {}
    at_large_districts = set()
    if house:
        for snapshot in _county_snapshots(db, house_ids):
            if snapshot.county_fips in missing_local:
                snapshots[snapshot.race_id][snapshot.county_fips].append(snapshot)
        for snapshot in _county_snapshots(db, house_ids, local=False):
            house_totals[snapshot.race_id].append(snapshot)
        regional_counts = {r.id: _local_count(candidates[r.id], house_totals[r.id]) for r in house}
        models = (District, District2024) if any(r.office.type == OfficeType.HOUSE_SPECIAL for r in house) else (District,)
        for model in models:
            for district in db.query(model).filter(model.state_fips == fips):
                number = district.district_number.lstrip("0") or "0"
                if district.is_at_large:
                    at_large_districts.add((model, number))
                try:
                    districts[model, number] = shape(geometry_value(district.geometry_geojson)) if district.geometry_geojson else None
                except (ValueError, TypeError, KeyError, ShapelyError):
                    continue
        house_groups = defaultdict(list)
        for race in house:
            # Do not mix old special-election boundaries with the regular map.
            model = District2024 if race.office.type == OfficeType.HOUSE_SPECIAL else District
            number = (race.office.district or "0").lstrip("0") or "0"
            boundary = districts.get((model, number))
            if boundary is None and model == District2024:
                boundary = districts.get((District, number))
            for key, values in snapshots[race.id].items():
                count = _local_count(candidates[race.id], values)
                if count:
                    house_groups[key, model].append((race, boundary, count))
        for key, _, geometry in units:
            if key not in missing_local:
                continue
            possible = []
            partial = []
            for model in (District, District2024):
                rows = house_groups.get((key, model), [])
                if not rows or not geometry:
                    continue
                try:
                    # A single federal House seat is statewide; district 0 is
                    # the existing model's at-large convention.
                    at_large = fips == "02" or (len(rows) == 1 and (model, (rows[0][0].office.district or "0").lstrip("0") or "0") in at_large_districts)
                    boundaries = [boundary for _, boundary, _ in rows if boundary is not None]
                    if at_large:
                        complete = True
                    elif not boundaries:
                        complete = False
                    else:
                        # Subtract from the small county polygon rather than
                        # repeatedly unioning entire high-resolution districts.
                        remaining = shape(geometry_value(geometry))
                        for boundary in boundaries:
                            if indexed(boundary).covers(remaining):
                                remaining = None
                                break
                            remaining = remaining.difference(boundary)
                            if remaining.is_empty:
                                break
                        complete = remaining is None or remaining.is_empty
                except (ValueError, TypeError, KeyError, ShapelyError):
                    complete = False
                if not complete and components[key]:
                    continue
                counts = [value for _, _, value in rows]
                dem, rep = sum(c["dem"] for c in counts), sum(c["rep"] for c in counts)
                (possible if complete else partial).append(
                    (
                        max(r.election_date for r, _, _ in rows),
                        dict(
                            label="U.S. House (combined local districts)",
                            basis="local" if complete else "house_partial",
                            race_ids=sorted(r.id for r, _, _ in rows),
                            dem=dem,
                            rep=rep,
                            total=dem + rep,
                            margin=100 * (rep - dem) / (dem + rep),
                            final=all(c["final"] for c in counts),
                            updated_at=max(c["updated_at"] for c in counts),
                            providers=sorted({provider for c in counts for provider in c["providers"]}),
                        ),
                    )
                )
            if possible:
                components[key].append(max(possible, key=lambda item: item[0])[1])
            elif not components[key] and partial:
                components[key].append(max(partial, key=lambda item: item[0])[1])
            elif not components[key] and geometry:
                # A regional signal, explicitly not a fabricated county tally.
                # Equally weight House districts that actually overlap this unit;
                # do not allocate district votes by population or land area.
                for model in (District, District2024):
                    signals = []
                    try:
                        unit_shape = shape(geometry_value(geometry))
                        for race in house:
                            expected_model = District2024 if race.office.type == OfficeType.HOUSE_SPECIAL else District
                            if expected_model != model or not regional_counts[race.id]:
                                continue
                            number = (race.office.district or "0").lstrip("0") or "0"
                            boundary = districts.get((model, number))
                            if boundary is None and model == District2024:
                                boundary = districts.get((District, number))
                            at_large = fips == "02" or (model, number) in at_large_districts
                            if at_large or (
                                boundary is not None and indexed(boundary).intersects(unit_shape) and (indexed(boundary).covers(unit_shape) or boundary.intersection(unit_shape).area > 1e-12)
                            ):
                                signals.append((race, regional_counts[race.id]))
                    except (ValueError, TypeError, KeyError, ShapelyError):
                        signals = []
                    if signals:
                        counts = [count for _, count in signals]
                        components[key].append(
                            dict(
                                label="U.S. House (regional district indicator)",
                                basis="house_district_proxy",
                                race_ids=sorted(r.id for r, _ in signals),
                                margin=sum(c["margin"] for c in counts) / len(counts),
                                dem=None,
                                rep=None,
                                total=None,
                                final=all(c["final"] for c in counts),
                                updated_at=max(c["updated_at"] for c in counts),
                                providers=sorted({p for c in counts for p in c["providers"]}),
                                district_count=len(signals),
                            )
                        )
                        break

    rows = []
    for key, name, _ in units:
        old = base.get(key)
        values = sorted(components[key], key=lambda c: (c["label"], c["race_ids"]))
        current, swing, reason = None, None, None
        if not old or not old.get("valid"):
            reason = old.get("reason") if old else "No matching recorded 2024 presidential baseline"
        elif not values:
            reason = "No comparable 2026 partisan results cover this complete reporting unit"
        else:
            margin = sum(c["margin"] for c in values) / len(values)
            proxy = any(c.get("basis") == "house_district_proxy" for c in values)
            partial = any(c.get("basis") == "house_partial" for c in values)
            dem, rep = (None, None) if proxy else (sum(c["dem"] for c in values), sum(c["rep"] for c in values))
            current = dict(
                dem=dem,
                rep=rep,
                total=None if proxy else dem + rep,
                basis="house_district_proxy" if proxy else "house_partial" if partial else "local",
                district_count=sum(c.get("district_count", 0) for c in values),
                margin=margin,
                dem_share=(100 - margin) / 2,
                rep_share=(100 + margin) / 2,
                contest_count=len(values),
                contests=[c["label"] for c in values],
                final=all(c["final"] for c in values),
                updated_at=max(c["updated_at"] for c in values),
                providers=sorted({p for c in values for p in c["providers"]}),
            )
            swing = round(margin - old["margin"], 6)
        rows.append(dict(id=key, name=name, baseline=old if old and old.get("valid") else None, current=current, swing_pp=swing, reason=reason))
    return dict(
        state_fips=fips,
        baseline_label="2024 President",
        comparison_label="2026 general trend",
        units=rows,
        comparable_count=sum(row["swing_pp"] is not None for row in rows),
        unit_count=len(rows),
        unit_label=unit_label(fips),
        house_indicator_count=sum(r["current"] is not None and r["current"]["basis"] != "local" for r in rows),
        version=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:20],
        method="Available 2026 partisan statewide contest margins versus 2024 President. House results fill units without usable local statewide results. Combined local House districts count once. Partial House reporting or overlapping House district margins provide a labeled regional indicator, not an exact local tally. No district votes are allocated to counties. Vote selections are not unique voters.",
    )


def comparison(db, fips, race_id):
    race = race_query(db, fips).filter(Race.id == race_id).one_or_none()
    if race is None:
        return None
    units = unit_rows(db, fips)
    base = baseline(db, fips, {key for key, _, _ in units})
    allowed, geography_note = _district_units(db, race, units)
    candidates = {c.id: c for c in db.query(Candidate).filter(Candidate.race_id == race_id).all()}
    sides = {party_side(c.party) for c in candidates.values() if not c.withdrawn}
    expected_ids = {c.id for c in candidates.values() if not c.withdrawn and party_side(c.party) in ("DEM", "REP")}
    major_party_contest = {"DEM", "REP"}.issubset(sides)
    grouped = defaultdict(list)
    for snapshot in _county_snapshots(db, race_id):
        grouped[snapshot.county_fips].append(snapshot)
    rows = []
    for key, name, _ in units:
        old = base.get(key)
        current = grouped.get(key, [])
        totals = {"DEM": 0, "REP": 0}
        seen = set()
        seen_ids = set()
        final = True
        timestamp = None
        providers = set()
        for snap in current:
            candidate = candidates.get(snap.candidate_id)
            if not candidate:
                continue
            side = party_side(candidate.party)
            if side not in totals or snap.votes is None or snap.votes < 0:
                continue
            totals[side] += snap.votes
            seen.add(side)
            seen_ids.add(candidate.id)
            final = final and bool(snap.is_final)
            stamp = snap.timestamp.isoformat()
            timestamp = max(timestamp or stamp, stamp)
            if snap.source_provider:
                providers.add(snap.source_provider)
        reason = None
        if not old or not old.get("valid"):
            reason = old.get("reason") if old else "No matching recorded 2024 presidential baseline"
        elif not major_party_contest:
            reason = "This race does not have both Democratic and Republican candidates; no two-party swing is inferred"
        elif key not in allowed:
            reason = geography_note
        elif not {"DEM", "REP"}.issubset(seen) or not expected_ids.issubset(seen_ids) or totals["DEM"] + totals["REP"] <= 0:
            reason = "Comparable recorded 2026 local votes have not been reported"
        now = None
        swing = None
        if reason is None:
            count = totals["DEM"] + totals["REP"]
            margin = 100 * (totals["REP"] - totals["DEM"]) / count
            swing = round(margin - old["margin"], 6)
            now = dict(dem=totals["DEM"], rep=totals["REP"], total=count, margin=margin, final=final, updated_at=timestamp, providers=sorted(providers))
        rows.append(dict(id=key, name=name, baseline=old if old and old.get("valid") else None, current=now, swing_pp=swing, reason=reason))
    version = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:20]
    return dict(
        state_fips=fips,
        baseline_label="2024 President",
        comparison_label=race_label(race),
        race_id=race_id,
        units=rows,
        comparable_count=sum(r["swing_pp"] is not None for r in rows),
        unit_count=len(rows),
        unit_label=unit_label(fips),
        version=version,
        method="Change in Republican minus Democratic two-party margin, in percentage points. Other parties are excluded; no party affiliation or votes are inferred.",
        house_note=geography_note,
    )
