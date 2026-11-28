"""Builds app/static/data/early_vote_2022_base.json: how much of the 2022 general-election vote was cast early, from the U.S. Election Assistance Commission's 2022 Election Administration and
Voting Survey (EAVS) -- the official, free, per-jurisdiction count of ballots counted by how they were cast (https://www.eac.gov/research-and-data/studies-and-reports).

Per jurisdiction (a county, or a town/municipality in the New England states, Michigan and a few others; Wisconsin's municipalities carry no county code, so Wisconsin is statewide-only): F1a = all ballots counted; F1c absentee UOCAVA + F1d mail + F1f in-person early
+ F1g mail in all-mail jurisdictions = early ballots; F1b Election Day in person, F1e provisional and F1h other make up the rest. EAVS marks missing data with negative codes, so a jurisdiction
is accepted only when it reported at least one early column and its parts add up to 95-105% of F1a (a jurisdiction that left a column blank would otherwise understate its early share); otherwise it is stored as [ballots, null] so a county made
of several jurisdictions is published only when the unusable ones are under 5% of its ballots. Nothing is estimated: the app shows this as "what 2022 looked like", the closest official guide to the early share of a 2026 midterm.

Run: python -m ingestion.build_eavs_2022
"""
from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import requests

from ingestion.atomic_write import atomic_write_json

URL = "https://www.eac.gov/sites/default/files/2023-06/2022_EAVS_for_Public_Release_nolabel_V1_CSV.zip"
OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "early_vote_2022_base.json"
TOLERANCE = 0.05
PARTS = ("F1b", "F1c", "F1d", "F1e", "F1f", "F1g", "F1h")
EARLY = ("F1c", "F1d", "F1f", "F1g")


def _num(value: str | None) -> float | None:
    """A reported count, or None for blank/negative missing-data codes."""
    try:
        number = float((value or "").replace(",", "").strip())
    except ValueError:
        return None
    return number if number >= 0 else None


def parse(raw: str) -> dict:
    """{ABBR: {"total": ballots, "early": early ballots, "valid_total": ..., "jurisdictions": {fips: [total, early | None]}}} from the EAVS CSV text."""
    out: dict[str, dict] = {}
    for row in csv.DictReader(io.StringIO(raw)):
        state = (row.get("State_Abbr") or "").strip()
        total = _num(row.get("F1a"))
        if not state or not total:
            continue
        entry = out.setdefault(state, {"total": 0, "early": 0, "valid_total": 0, "jurisdictions": {}})
        entry["total"] += int(total)
        parts = sum(_num(row.get(c)) or 0 for c in PARTS)
        fips = (row.get("FIPSCode") or "").strip()
        # The early columns (mail, in-person early, all-mail) all marked missing means the jurisdiction did not report how its ballots were cast: its early share is unknown, not zero.
        early_reported = any(_num(row.get(c)) is not None for c in ("F1d", "F1f", "F1g"))
        if not early_reported or not (1 - TOLERANCE <= parts / total <= 1 + TOLERANCE):
            if len(fips) == 10:
                entry["jurisdictions"][fips] = [int(total), None]
            continue
        early = int(sum(_num(row.get(c)) or 0 for c in EARLY))
        entry["early"] += early
        entry["valid_total"] += int(total)
        if len(fips) == 10:
            entry["jurisdictions"][fips] = [int(total), early]
    return out


def fetch(get=requests.get) -> str:
    response = get(URL, headers={"User-Agent": "TheElectionTerminal/1.0 (public election map; EAVS 2022 early-vote base)"}, timeout=(10, 120))
    response.raise_for_status()
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    return archive.read(archive.namelist()[0]).decode("latin-1")


def main() -> dict:
    states = parse(fetch())
    data = {
        "source": "U.S. Election Assistance Commission, 2022 Election Administration and Voting Survey (EAVS), Section F",
        "source_url": "https://www.eac.gov/research-and-data/studies-and-reports",
        "definition": "early ballots = UOCAVA absentee + mail + in-person early + mail in all-mail jurisdictions, as a share of all ballots counted (F1a)",
        "states": states,
    }
    atomic_write_json(OUT, data)
    print(f"wrote {OUT} ({len(states)} states)")
    return data


if __name__ == "__main__":
    main()
