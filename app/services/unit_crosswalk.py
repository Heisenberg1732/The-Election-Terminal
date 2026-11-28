"""Reviewed crosswalks from a source's reporting units to the app's map keys (improvements.txt 2026-10-22 plan, Stage B / Section 6).

A source unit id is only meaningful together with who published it, for which election, what kind of unit it is, its parent, and the boundary vintage. This module keeps
that whole context in the key and refuses the shortcuts the plan forbids: no integer ids (leading zeros), no resolving by name, no assuming a numeric id is a FIPS code, no
treating D.C.'s citywide total as Ward 1 because both are written "11001", and no pushing an Alaska election district into a borough it does not nest in.
`suggest` may propose candidates for a human reviewer; nothing in `resolve` ever consults it.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Iterable

MAP_KINDS = ("county", "town", "ward", "district", "state", "unallocated", "retained_official_unit")
DC_FIPS = "11001"


class CrosswalkError(ValueError):
    pass


@dataclass(frozen=True)
class SourceUnit:
    authority: str
    election_id: str
    unit_type: str              # as the SOURCE describes it: county, town, ward, precinct, alaska_district, citywide, ...
    parent: str | None          # the source's parent unit (county id, state code) -- distinguishes same-name towns in different counties
    source_unit_id: str
    boundary_vintage: str


@dataclass(frozen=True)
class MapUnit:
    kind: str                   # one of MAP_KINDS
    key: str | None             # the app's existing geographic key as a string (None only for retained_official_unit / unallocated)
    note: str = ""


class Crosswalk:
    def __init__(self, version: str):
        self.version = version
        self._entries: dict[SourceUnit, MapUnit] = {}
        self._labels: dict[SourceUnit, str] = {}

    # ---- building (human-reviewed entries) -------------------------------------------------------------------------------------------------------------
    def add(self, unit: SourceUnit, target: MapUnit, *, source_label: str = "") -> None:
        for name, value in (("authority", unit.authority), ("election_id", unit.election_id), ("source_unit_id", unit.source_unit_id), ("boundary_vintage", unit.boundary_vintage)):
            if not isinstance(value, str) or not value:
                raise CrosswalkError(f"{name} must be a non-empty string (ids are strings; leading zeros matter), got {value!r}")
        if unit.parent is not None and not isinstance(unit.parent, str):
            raise CrosswalkError(f"parent must be a string or None, got {unit.parent!r}")
        if target.kind not in MAP_KINDS:
            raise CrosswalkError(f"unknown map kind {target.kind!r}")
        if target.kind not in ("unallocated", "retained_official_unit") and (not isinstance(target.key, str) or not target.key):
            raise CrosswalkError("a map target needs a string key")
        if target.kind in ("retained_official_unit", "unallocated") and target.key is not None:
            raise CrosswalkError(f"{target.kind} entries must not claim a map key (no allocation without an official mapping)")
        self._check_dc(unit, target, source_label)
        existing = self._entries.get(unit)
        if existing is not None and existing != target:
            raise CrosswalkError(f"{unit} is already mapped to {existing}; refusing a conflicting mapping")
        self._entries[unit] = target
        self._labels[unit] = source_label

    @staticmethod
    def _check_dc(unit: SourceUnit, target: MapUnit, source_label: str) -> None:
        """The app uses 11001 for Ward 1, a string that also identifies D.C. as a county-equivalent. Context decides what 11001 means."""
        if target.key != DC_FIPS:
            return
        citywide = unit.unit_type in ("county", "citywide", "statewide", "district_total")
        if target.kind == "ward" and citywide:
            raise CrosswalkError("a citywide/county-level D.C. total must not be mapped to the Ward 1 key 11001")
        if target.kind == "county" and unit.unit_type == "ward":
            raise CrosswalkError("a D.C. ward must not be mapped to the county-equivalent key 11001")
        if target.kind == "ward" and not re.search(r"\bward\s*0?1\b|^1$", f"{source_label} {unit.source_unit_id}", re.IGNORECASE):
            raise CrosswalkError("only the source unit explicitly identified as Ward 1 may map to 11001 as a ward")

    # ---- using ------------------------------------------------------------------------------------------------------------------------------------------
    def resolve(self, unit: SourceUnit) -> MapUnit | None:
        """Exact, reviewed mapping only. Absence means 'not mapped' (the caller records an unmatched unit); there is no fuzzy fallback."""
        return self._entries.get(unit)

    def coverage(self, authority: str, election_id: str, expected_map_keys: Iterable[str], seen_units: Iterable[SourceUnit]) -> dict[str, list]:
        """Which expected map keys received a mapped source unit, which source units had no mapping, and which mapped keys were not expected for this contest."""
        expected = set(expected_map_keys)
        mapped_keys: set[str] = set()
        unmapped: list[SourceUnit] = []
        for unit in seen_units:
            target = self.resolve(unit)
            if target is None:
                unmapped.append(unit)
            elif target.key is not None:
                mapped_keys.add(target.key)
        return {
            "missing_map_keys": sorted(expected - mapped_keys),
            "unmapped_source_units": [u.source_unit_id for u in unmapped],
            "unexpected_map_keys": sorted(mapped_keys - expected),
        }

    @staticmethod
    def suggest(source_name: str, candidates: dict[str, str], limit: int = 3) -> list[tuple[str, str, float]]:
        """For a REVIEWER only: likely map keys for an unmapped source name as (key, name, similarity). Never used by resolve()."""
        scored = [(key, name, difflib.SequenceMatcher(None, source_name.lower(), name.lower()).ratio()) for key, name in candidates.items()]
        return sorted(scored, key=lambda item: -item[2])[:limit]
