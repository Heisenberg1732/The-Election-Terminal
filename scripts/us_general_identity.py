"""Strict identity joins for sourced 2026 U.S. general-election contests."""
from __future__ import annotations

import json
from pathlib import Path
import re
import unicodedata

DATE = "2026-11-03"
ROOT = Path(__file__).resolve().parents[1]
DIRECT_TYPES = {"US Senate": "SENATE", "Senate": "SENATE", "House of Representatives": "HOUSE",
                "Delegate": "HOUSE", "Governor": "GOVERNOR", "Lieutenant Governor": "LIEUTENANT_GOVERNOR",
                "Attorney General": "ATTORNEY_GENERAL", "Secretary of State": "SECRETARY_OF_STATE"}
OTHER_TYPES = frozenset({"Commissioner of Agriculture and Industries", "State Auditor", "State Treasurer",
    "Commissioner of State Lands", "Corporation Commissioner", "Corporation Commission", "State Mine Inspector",
    "Insurance Commissioner", "Controller", "Superintendent of Public Instruction", "Comptroller",
    "Commissioner of Agriculture", "Chief Financial Officer", "Agriculture Commissioner", "Labor Commissioner",
    "State Superintendent", "Secretary of Agriculture", "State Comptroller", "Commissioner of Public Lands",
    "State Controller", "Land Commissioner", "Railroad Commissioner", "Public Service Commissioner",
    "Public Service Commission", "Superintendent", "Treasurer", "Auditor"})
MEASURE_TYPES = frozenset({"Referendum", "Proposition", "Ballot Measure"})


def key(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value))
    value = "".join(c for c in value if not unicodedata.combining(c)).upper()
    ordinal_words = ["FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH", "EIGHTH", "NINTH", "TENTH",
        "ELEVENTH", "TWELFTH", "THIRTEENTH", "FOURTEENTH", "FIFTEENTH", "SIXTEENTH", "SEVENTEENTH", "EIGHTEENTH", "NINETEENTH"]
    ordinals = {word: str(n) for n, word in enumerate(ordinal_words, 1)}
    ordinals.update({"TWENTIETH": "20", "THIRTIETH": "30", "FORTIETH": "40"})
    for tens, number in (("TWENTY", 20), ("THIRTY", 30)):
        for unit, word in enumerate(ordinal_words[:9], 1):
            value = re.sub(r"\b" + tens + r"[ -]+" + word + r"\b", str(number + unit), value)
    for word, number in ordinals.items():
        value = re.sub(r"\b" + word + r"\b", number, value)
    value = re.sub(r"(\d)(?:ST|ND|RD|TH)\b", r"\1", value)
    value = value.replace("&", " AND ")
    value = re.sub(r"\b(?:STATE|HOUSE|SENATE|ASSEMBLY|SENATORIAL|REPRESENTATIVE|DISTRICT|COUNTY|UNICAMERAL|LEGISLATURE|AND)\b", "", value)
    value = re.sub(r"[^A-Z0-9]", "", value)
    value = re.sub(r"\d+", lambda m: str(int(m[0])), value)
    return re.sub(r"^0+(?=[A-Z])", "", value)


def name_key(value: str) -> str:
    """Case/punctuation only: no surname-only, fuzzy or partisan inference."""
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold())


def legislative_lookup(fips: str, chamber: str) -> dict[str, str]:
    path = ROOT / "app/static/data/legislative" / f"{fips}_{chamber}.geojson"
    if not path.exists():
        return {}
    result, ambiguous = {}, set()
    for feature in json.loads(path.read_text(encoding="utf-8"))["features"]:
        for value in [str(feature["id"]), str(feature["properties"].get("name", ""))]:
            normalized = key(value)
            if not normalized:
                continue
            if normalized in result and result[normalized] != str(feature["id"]):
                ambiguous.add(normalized)
            else:
                result[normalized] = str(feature["id"])
    return {k: v for k, v in result.items() if k not in ambiguous}


def classify(row: dict, state: dict, geometries: dict) -> tuple[dict | None, str]:
    if row.get("country") != "US" or row.get("province") != state["abbr"] or not str(row.get("election_date", "")).startswith(DATE):
        return None, "wrong_election_identity"
    source_type, scope = row.get("type"), row.get("election_type")
    if scope == "Primary" or re.search(r"\b(test|mock|simulation)\b", row.get("election_name", ""), re.I) or (
        source_type not in MEASURE_TYPES and re.search(r"\b(primary|runoff)\b", row.get("election_name", ""), re.I)):
        return None, "excluded_stage_or_test"
    if source_type in ("State House", "State Senate"):
        if scope == "Statewide" and not row.get("district"):
            return None, "chamber_aggregate_not_district"
        chamber = "legislature" if state["abbr"] == "NE" else "lower" if source_type == "State House" else "upper"
        cache_key = (state["fips"], chamber)
        if cache_key not in geometries:
            geometries[cache_key] = legislative_lookup(state["fips"], chamber)
        lookup = geometries[cache_key]
        native = row.get("district")
        if native:
            native = re.sub(r"^[A-Z]{2}-(?:HD|SD|AD|UL)-", "", native)
        else:
            native = re.sub(r"^" + re.escape(state["name"]) + r"\s+", "", row.get("election_name", ""), flags=re.I)
        normalized = key(native)
        if not normalized:
            return None, "chamber_aggregate_not_district"
        district = lookup.get(normalized)
        if district is None:
            return None, "legislative_district_unresolved"
        office = "STATE_HOUSE" if state["abbr"] == "AK" and chamber == "lower" else "STATE_LEG_LOWER" if chamber == "lower" else "STATE_LEG_UPPER"
        return {"office_type": office, "district": str(int(district)) if office == "STATE_HOUSE" else district,
                "chamber": chamber, "source_id": row["id"]}, "mapped_identity"
    if source_type in MEASURE_TYPES and scope == "Statewide" and not row.get("municipality"):
        return {"office_type": "BALLOT_MEASURE", "district": None, "title": row["election_name"], "source_id": row["id"]}, "mapped_identity"
    if source_type in OTHER_TYPES and scope == "Statewide" and not row.get("municipality"):
        return {"office_type": "OTHER_STATEWIDE", "district": None, "title": row["election_name"], "source_id": row["id"]}, "mapped_identity"
    office = DIRECT_TYPES.get(source_type)
    if state["abbr"] == "DC" and source_type == "Mayor" and not row.get("district"):
        office = "GOVERNOR"  # existing app alias for the D.C. mayor
    if not office or scope not in ("General", "Statewide", "Local"):
        return None, "outside_requested_scope"
    if office == "HOUSE":
        raw = row.get("district") or ("DC-AL" if state["abbr"] == "DC" else "")
        match = re.fullmatch(re.escape(state["abbr"]) + r"-(AL|\d{1,2})", raw)
        if not match:
            return None, "federal_district_unresolved"
        district = "00" if match[1] == "AL" else match[1].zfill(2)
        if re.search(r"\b(?:special|unexpired)\b", row.get("election_name", ""), re.I):
            office = "HOUSE_SPECIAL"
    else:
        if row.get("district") not in (None, "", state["abbr"]) or row.get("municipality"):
            return None, "not_statewide_contest"
        district = None
    return {"office_type": office, "district": district, "source_id": row["id"]}, "mapped_identity"
