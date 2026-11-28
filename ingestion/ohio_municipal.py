"""Official Ohio county precinct exports -> exact municipality/township totals.

python -m ingestion.ohio_municipal [--apply] [--cached]
Only municipality snapshots are written. No precinct map, new candidate, race,
county total, modeled allocation, or statewide call is created.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import httpx
import openpyxl

from app.models.election import OfficeType
from ingestion import municipal_expansion as expansion
from ingestion import municipal_county_import as common
from ingestion.atomic_write import atomic_write_json
from ingestion.clarity_municipal import norm, is_write_in

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "ingestion/ohio_municipal_sources.json"
CACHE = ROOT / "data/ohio_municipal_sources"
AUDIT = ROOT / "output/audits/ohio_municipal"


class OhioMunicipalities(expansion.MunicipalityIndex):
    def __init__(self, state):
        super().__init__(state)
        self.aliases = json.loads((ROOT / "ingestion/ohio_municipal_geography.json").read_bytes()).get("aliases", {})

    def resolve(self, county, name, kind=None):
        # BOE ward/precinct codes are suffixes: COLUMBUS 01-A, BLENDON-A.
        # Only exact legal names plus that explicit suffix are accepted.
        label = norm(name)
        for short, reviewed in self.aliases.get(county, {}).items():
            if not reviewed.get("authority_url"):
                raise ValueError("Municipal alias has no official evidence")
            label = re.sub("^" + re.escape(short) + r"(?=\s+(?:\d{1,3}\s*)?[a-z]{1,2}$|$)", norm(reviewed["name"]), label)
        hits = set()
        for gid, bare, legal_kind in self.items[county]:
            for base in {bare, bare + " " + legal_kind}:
                if re.fullmatch(re.escape(base) + r"(?:\s+(?:\d{1,3}\s*)?[a-z]{1,2})?", label):
                    hits.add(gid)
        return next(iter(hits)) if len(hits) == 1 else None


def office_scope(title):
    text = " ".join(re.sub(r"[^a-z0-9 ]+", " ", title.lower()).split())
    text = re.sub(r"^(?:dem|rep|lib)\s+", "", text)
    text = re.sub(r"^for\s+", "", text)
    district = re.search(r"\b(\d+)(?:st|nd|rd|th)?\s+district\b", text)
    if text.startswith("state issue "):
        return OfficeType.BALLOT_MEASURE, re.search(r"\d+", text)[0]
    if text.startswith("governor"):
        return OfficeType.GOVERNOR, None
    if text.startswith("attorney general"):
        return OfficeType.ATTORNEY_GENERAL, None
    if text.startswith("secretary of state"):
        return OfficeType.SECRETARY_OF_STATE, None
    if text.startswith("u s senator") or text.startswith("united states senator"):
        return OfficeType.SENATE, None
    if district:
        if text.startswith(("representative to congress", "representative in congress")):
            return OfficeType.HOUSE, district[1]
        if text.startswith("state senator"):
            return OfficeType.STATE_LEG_UPPER, district[1]
        if text.startswith("state representative"):
            return OfficeType.STATE_LEG_LOWER, district[1]
    if text.startswith("auditor of state"):
        return OfficeType.OTHER_STATEWIDE, "auditor"
    if text.startswith("treasurer of state"):
        return OfficeType.OTHER_STATEWIDE, "treasurer"
    if text.startswith("justice of the supreme court"):
        return OfficeType.OTHER_STATEWIDE, "supreme court"
    return None


def integer(value):
    if value is None:
        return 0
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return expansion.vote_integer(value)


def parse_export(body, source):
    workbook = openpyxl.load_workbook(io.BytesIO(body), read_only=True, data_only=True)
    try:
        if len(workbook.sheetnames) != 1:
            raise ValueError("Unexpected Ohio workbook sheets")
        rows = list(workbook.active.iter_rows(values_only=True))
    finally:
        workbook.close()
    if len(rows) < 5 or tuple(rows[0][:3]) != ("COUNTY NUMBER", "PRECINCT CODE", "PRECINCT NAME"):
        raise ValueError("Unexpected Ohio export headers")
    footer = [r for r in rows[3:] if r[1] == "ZZZ" and r[2] == "COUNTY TOTALS"]
    outside = [r for r in rows[3:] if str(r[2]).endswith(" County") and r[1] != "ZZZ"]
    precincts = [r for r in rows[3:] if r[1] is not None and r[1] != "ZZZ" and not str(r[2]).endswith(" County")]
    if len(footer) != 1 or not precincts:
        raise ValueError("Missing precincts or unique county total")
    if len({r[1] for r in precincts}) != len(precincts) or len({r[2] for r in precincts}) != len(precincts):
        raise ValueError("Duplicate source precinct identities")
    if any(r[0] != source["county_number"] for r in rows[3:]):
        raise ValueError("Wrong source county")
    if any(r[2] not in source.get("external_counties", []) for r in outside):
        raise ValueError("Unreviewed external county in the source export")
    if len(precincts) + len(outside) + len(footer) != len(rows) - 3:
        raise ValueError("Unclassified source row")
    columns = defaultdict(list)
    for i, title in enumerate(rows[0]):
        if i < 5 or not title or not office_scope(str(title)):
            continue
        name = str(rows[2][i] or "").strip()
        if not name or norm(name) in {"under votes", "over votes", "undervotes", "overvotes", "voters"}:
            continue
        party = str(rows[1][i] or "").strip().upper()
        party = {"DEM": "DEM", "REP": "REP", "LIB": "LIB", "NON": "", "NPC": "", "OPC": "IND"}.get(party, party)
        name = re.sub(r"^(?:Dem|Rep|Lib|Opc|Npc|Non)\s+", "", name, flags=re.I)
        columns[str(title)].append((i, dict(name=name, party=party, write_in=is_write_in(name))))
    contests = []
    for title, choices in columns.items():
        indices = [i for i, _ in choices]
        for i in indices:
            if sum(integer(r[i]) for r in precincts + outside) != integer(footer[0][i]):
                raise ValueError(f"Precinct column does not reconcile to county total: {title}, {rows[2][i]}")
        vectors = [(str(r[2]), [integer(r[i]) for i in indices]) for r in precincts]
        # Zero/blank columns outside a district do not establish that a town is
        # in that district. Do not add phantom all-zero district municipalities.
        if office_scope(title)[0] in {OfficeType.HOUSE, OfficeType.STATE_LEG_LOWER, OfficeType.STATE_LEG_UPPER}:
            vectors = [(label, v) for label, v in vectors if any(v)]
        party = re.match(r"^(Dem|Rep|Lib)\b", title, re.I)
        contests.append(
            dict(
                title=title,
                choices=[c for _, c in choices],
                totals=[sum(integer(r[i]) for r in precincts) for i in indices],
                externalCountyVotes=[sum(integer(r[i]) for r in outside) for i in indices],
                sourceFooterTotals=[integer(footer[0][i]) for i in indices],
                precincts=vectors,
                withheld=[],
                progress=1.0,
                primary_party=expansion.party_key(party[1]) if party else None,
            )
        )
    return contests


def match_contest(matcher, contest, stage):
    office, district = office_scope(contest["title"])
    original = matcher.races
    try:
        if office == OfficeType.OTHER_STATEWIDE:
            matcher.races = [r for r in original if district in norm(r.office.title or "")]
            district = None
        elif office == OfficeType.BALLOT_MEASURE:
            matcher.races = [r for r in original if re.search(r"\bissue\s+" + district + r"\b", norm(r.office.district or r.office.title or ""))]
            district = None
        names = {i: c["name"] for i, c in enumerate(contest["choices"]) if not c["write_in"]}
        return matcher.match(office, district, stage, contest["primary_party"], names, ticket=office == OfficeType.GOVERNOR)
    finally:
        matcher.races = original


def fetch(source, cached=False):
    path = CACHE / (source["county_fips"] + "_" + source["stage"].lower() + ".xlsx")
    if cached:
        return path.read_bytes()
    with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "ElectionTerminal/1.0 (official municipal results)"}) as client:
        index = client.get(source["authority_url"])
        index.raise_for_status()
        soup = BeautifulSoup(index.text, "html.parser")
        anchor = next((a for a in soup.find_all("a", href=True) if urljoin(source["authority_url"], a["href"]) == source["url"]), None)
        heading = anchor.find_previous("h2") if anchor else None
        expected = "General Election" if source["stage"] == "GENERAL" else "Primary Election"
        if not heading or heading.get_text(" ", strip=True) != expected or "2026" not in soup.get_text(" ", strip=True):
            raise ValueError("Official county index no longer identifies this election export")
        response = client.get(source["url"])
        response.raise_for_status()
        if len(response.content) > 15_000_000:
            raise ValueError("Oversized county export")
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
        return response.content


def import_source(db, source, body, apply=False):
    contests = parse_export(body, source)
    matcher = expansion.RaceMatcher(db, "39", date.fromisoformat(source["election_date"]))
    geography = OhioMunicipalities("39")
    rows = []
    reports = []
    claimed = set()
    for contest in contests:
        race, mapping = match_contest(matcher, contest, source["stage"])
        info = dict(title=contest["title"])
        reports.append(info)
        if not race:
            info["status"] = "unmatched_existing_race_or_roster"
            continue
        if race.id in claimed:
            raise ValueError("Multiple source contests resolve to one race")
        claimed.add(race.id)
        source_name = f"{source['county']} County Ohio {source['election_date']} official municipal returns"
        columns = {c.id: [i] for i, c in mapping.items()}
        added, detail = common.municipal_rows(race.id, columns, contest, geography, source["county_fips"], source_name, source["url"])
        rows.extend(added)
        info.update(detail, race_id=race.id)
    report = {**source, "sha256": hashlib.sha256(body).hexdigest(), "contests": reports}
    expansion.load_verified(db, rows, report, apply)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--cached", action="store_true")
    args = parser.parse_args(argv)
    sources = json.loads(SOURCES.read_bytes())
    fetched = [(s, fetch(s, args.cached)) for s in sources]
    if args.apply:
        from ingestion.prepare_navigation_geometry import publish_municipal_state

        publish_municipal_state("39")
        with sqlite3.connect(f"file:{ROOT / 'data/election.db'}?mode=ro", uri=True) as con:
            con.row_factory = sqlite3.Row
            saved = [dict(r) for r in con.execute("SELECT * FROM municipal_snapshots WHERE municipality_geoid LIKE '39%'")]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        atomic_write_json(ROOT / "output/backups" / ("ohio_municipal_" + stamp) / "rows_before.json", saved)
    from app.db import SessionLocal

    reports = []
    for source, body in fetched:
        with SessionLocal() as db:
            report = import_source(db, source, body, args.apply)
        reports.append(report)
        print(source["stage"], json.dumps(report.get("loader")), flush=True)
    atomic_write_json(AUDIT / ("applied.json" if args.apply else "dry_run.json"), dict(sources=reports, checkedAt=datetime.now(timezone.utc).isoformat()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
