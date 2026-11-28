"""Import researched official county feeds into the existing municipality maps.

Dry-run unless --apply. Precinct counts are aggregated by exact municipality;
uncertain identities, masked counts and unrepresented leaders remain unshaded.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import httpx

from app.models.election import OfficeType
from ingestion import municipal_county_import as common
from ingestion import municipal_expansion as expansion
from ingestion.atomic_write import atomic_write_json
from ingestion.clarity_municipal import HEADERS, is_write_in

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "ingestion/municipal_verified_sources.json"
CACHE = ROOT / "data/municipal_verified_feeds"
AUDIT = ROOT / "output/audits/municipal_verified_feeds"


class VerifiedMunicipalities(common.CountyMunicipalities):
    def resolve(self, county, name, kind=None):
        # Allegheny's own report labels boroughs "Br" and townships "Tp".
        # This expands a legal-type token, never a fuzzy place-name match.
        if county == "42003":
            for short, full in {"Br": "Borough", "Hl": "Hills", "Hts": "Heights",
                                "Pk": "Park", "Vill": "Village", "Up": "Upper"}.items():
                name = re.sub(r"\b" + short + r"\b", full, name, flags=re.I)
        if county == "34005":
            name = re.sub(r"\s+Election District:\s*", " ", name, flags=re.I)
            name = re.sub(r"\s+(?:Fire District|Wards)\s+\d.*$", "", name, flags=re.I)
        if county == "34029":
            name = re.sub(r"^Pt\s+", "Point ", name, flags=re.I)
        return super().resolve(county, name, kind)


def display_name(name):
    return re.sub(r"^(?:REP|DEM|IND|LIB|GRN|CON|WOR|ACP|AME|NOC|NOD)\s+", "", name.strip(), flags=re.I)


def source_scope(title):
    # Public Lake County titles spell district ordinals out. Convert only
    # an ordinal explicitly followed by a district designation.
    units = dict(zip('first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth'.split(), range(1, 20)))
    tens = dict(zip('twenty thirty forty fifty sixty seventy eighty ninety'.split(), range(20, 100, 10)))
    ordinal_tens = dict(zip('twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth'.split(), range(20, 100, 10)))
    pattern = r'\b((?:(?:' + '|'.join(tens) + r')[ -])?(?:' + '|'.join(units) + ')|' + '|'.join(ordinal_tens) + r')\b(?=\s+(?:(?:Congressional|Legislative|Representative)\s+)?District\b)'
    def numbered(match):
        text = match[1].lower()
        if text in ordinal_tens:
            number = ordinal_tens[text]
        else:
            words = text.replace('-', ' ').split()
            number = sum(tens.get(w, units.get(w, 0)) for w in words)
        suffix = 'th' if 11 <= number % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')
        return str(number) + suffix
    title = re.sub(pattern, numbered, title, flags=re.I)
    expanded = re.sub(r"^Sec of State$", "Secretary of State", title, flags=re.I)
    expanded = re.sub(r"^US Congress\b", "Representative in Congress", expanded, flags=re.I)
    expanded = re.sub(r"^State Rep\b", "State Representative", expanded, flags=re.I)
    proposal = re.match(r"^Prop 2026-(\d+)\b", title, re.I)
    for pattern, qualifier in [
        (r'^State Board of Ed(?:ucation)?$|^Member of (?:the )?State Board of Education$', 'state board education'),
        (r'^MSU Trustee$|^Trustee.*Michigan State University', 'michigan state university'),
        (r'^U of M Regent$|^Regent.*University of Michigan', 'university michigan'),
        (r'^Wayne State Governor$|^Governor.*Wayne State University', 'wayne state university'),
        (r'^MI Supreme Court Justices$|^Justice.*Supreme Court', 'supreme court'),
    ]:
        if re.search(pattern, title, re.I):
            return OfficeType.OTHER_STATEWIDE, qualifier
    return (OfficeType.BALLOT_MEASURE, str(int(proposal[1]))) if proposal else common.contest_scope(expanded)


def match_columns(matcher, scope, choices):
    office, district = scope
    hits = []
    for race in matcher.races:
        if race.office.type != office or race.election_type.value != "GENERAL":
            continue
        if office == OfficeType.BALLOT_MEASURE:
            number = re.search(r"proposal\s+(?:(?:2026|26)\s+)?(\d+)\b",
                               expansion.norm(race.office.district or race.office.title))
            if not number or expansion.district_key(number[1]) != expansion.district_key(district):
                continue
        elif district and office != OfficeType.OTHER_STATEWIDE and expansion.district_key(race.office.district) != expansion.district_key(district):
            continue
        if office == OfficeType.OTHER_STATEWIDE and district not in expansion.norm(race.office.title):
            continue
        columns = defaultdict(list)
        unmatched_coded = []
        for i, choice in enumerate(choices):
            if choice.get("write_in") or choice.get("no_candidate"):
                continue
            name = display_name(choice["name"])
            candidate = matcher.candidate(race, name, ticket=office == OfficeType.GOVERNOR)
            if candidate is not None and not candidate.withdrawn:
                columns[candidate.id].append(i)
            elif choice.get("party"):
                unmatched_coded.append(choice["name"])
        if unmatched_coded:
            continue
        ambiguous = False
        for cid, indices in list(columns.items()):
            if len(indices) > 1:
                coded = [i for i in indices if choices[i].get("party")]
                # Named write-ins for a ballot candidate remain OTHER votes,
                # not an extra tally added to that candidate's ballot line.
                if len(coded) == 1:
                    columns[cid] = coded
                else:
                    ambiguous = True
        active = {tuple(expansion.person(c.name)) for c in race.candidates if not c.withdrawn and not is_write_in(c.name)}
        if not ambiguous and len(columns) >= min(2, len(active)) and active:
            hits.append((race, dict(columns)))
    return hits[0] if len(hits) == 1 else (None, {})


def parse_clarity(summary, details):
    result = []
    lookup = {str(item["K"]): item for item in details["Contests"]}
    seen = set()
    for item in summary:
        if not source_scope(item["C"]):
            continue
        fingerprint = (item["C"], tuple(item["CH"]), tuple(item["V"]))
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        detail = lookup.get(str(item["K"]))
        if detail is None:
            raise ValueError(f'Missing precinct detail for {item["C"]}')
        totals = [expansion.vote_integer(v) for v in item["V"]]
        if item.get("T") and sum(totals) != sum(expansion.vote_integer(v) for v in item["T"]):
            raise ValueError("Choice votes differ from source contest total")
        choices = [{"name": name, "party": (item.get("P") or [""] * len(totals))[i] or "",
                    "write_in": is_write_in(name) or expansion.norm(name) in {"personal choice", "scattering", "scattered"},
                    "no_candidate": expansion.norm(name) in {"no candidate", "no candidate no candidato"}}
                   for i, name in enumerate(item["CH"])]
        if any(c["no_candidate"] and totals[i] for i, c in enumerate(choices)):
            raise ValueError("Nonzero votes recorded for a No Candidate placeholder")
        if len(choices) != len(totals) or len(detail["P"]) != len(detail["V"]):
            raise ValueError("Malformed source candidate/precinct vectors")
        precincts, withheld = [], []
        for label, values in zip(detail["P"], detail["V"]):
            if len(values) != len(totals):
                raise ValueError("Candidate vector width differs from summary")
            if any(str(v).lower() == "protected" for v in values):
                withheld.append(label)
            else:
                precincts.append((label, [expansion.vote_integer(v) for v in values]))
        progress = min(1, int(item.get("PR") or 0) / int(item["TP"])) if item.get("TP") else 0
        result.append({"title": item["C"], "choices": choices, "totals": totals,
                       "precincts": precincts, "withheld": withheld, "progress": progress})
    return result


def parse_washtenaw(body, title):
    soup = BeautifulSoup(body, "html.parser")
    tables = [t for t in soup.select("table") if t.find("th", string=re.compile("PRECINCT NAME", re.I))]
    if len(tables) != 1:
        raise ValueError("Expected one precinct results table")
    table = tables[0]
    header = table.select("tr")[0].select("th")[1:]
    choices = []
    for cell in header:
        text = cell.get_text("\n", strip=True)
        party = re.search(r"\(([A-Z]+)\)", text)
        name = next((line.strip() for line in text.splitlines() if line.strip()), "")
        choices.append({"name": name, "party": party[1] if party else "", "write_in": is_write_in(name)})
    precincts, totals = [], None
    for row in table.select("tr")[1:]:
        cells = row.find_all("td", recursive=False)
        if not cells:
            continue
        if len(cells) != len(choices) + 1:
            raise ValueError("Unexpected precinct table width")
        label = cells[0].get_text(" ", strip=True)
        values = [expansion.vote_integer(c.get_text(" ", strip=True).split()[0]) for c in cells[1:]]
        if label.lower() == "totals":
            if totals is not None:
                raise ValueError("Duplicate county total row")
            totals = values
        else:
            precincts.append((label, values))
    if totals is None:
        raise ValueError("No county totals for reconciliation")
    text = soup.get_text(" ", strip=True)
    full = re.search(r"Precincts Fully Counted:\s*([\d,]+)", text)
    total = re.search(r"Precincts Total:\s*([\d,]+)", text)
    if not full or not total or not int(total[1].replace(",", "")):
        raise ValueError("Missing source reporting progress")
    progress = min(1, int(full[1].replace(",", "")) / int(total[1].replace(",", "")))
    return {"title": title, "choices": choices, "totals": totals,
            "precincts": precincts, "withheld": [], "progress": progress}


def fetch(source):
    source = dict(source)
    folder = CACHE / source["county_fips"]
    folder.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=30, follow_redirects=True, headers=HEADERS) as client:
        if source["kind"] == "clarity":
            base = source["url"]
            marker = client.get(base + "current_ver.txt")
            marker.raise_for_status()
            version = marker.text.strip()
            if not version.isdigit():
                raise ValueError("Invalid public feed version")
            data = []
            for name in ("en/summary", "details"):
                response = client.get(base + version + "/json/" + name + ".json")
                response.raise_for_status()
                data.append(response.json())
            atomic_write_json(folder / (version + ".json"), data)
            source["version"] = version
            source["contests"] = parse_clarity(*data)
        elif source["kind"] == "precinct_pdf":
            from ingestion.municipal_canvass_pdf import parse_pdf
            response = client.get(source["url"])
            response.raise_for_status()
            (folder / "precinct_results.pdf").write_bytes(response.content)
            source["contests"] = parse_pdf(response.content, source_scope)
        else:
            response = client.get(source["url"])
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            if "November 3, 2026 General Election" not in soup.get_text(" ", strip=True):
                raise ValueError("Washtenaw source election date/stage differs")
            (folder / "index.html").write_bytes(response.content)
            source["contests"] = []
            for anchor in soup.select('a[href^="canvassreport"]'):
                title = anchor.find_parent("tr").find("td").get_text(" ", strip=True)
                if not source_scope(title):
                    continue
                url = urljoin(source["url"], anchor["href"])
                response = client.get(url)
                response.raise_for_status()
                (folder / anchor["href"]).write_bytes(response.content)
                contest = parse_washtenaw(response.text, title)
                contest["url"] = url
                source["contests"].append(contest)
        source["source_digest"] = hashlib.sha256(json.dumps(source["contests"], sort_keys=True).encode()).hexdigest()
    return source


def import_source(db, source, apply=False):
    matcher = expansion.RaceMatcher(db, source["county_fips"][:2], date(2026, 11, 3))
    aliases = json.loads((ROOT / "ingestion/municipal_verified_aliases.json").read_bytes())
    for alias in aliases.get(source["state"], []):
        if not alias.get("evidence_urls"):
            raise ValueError("A candidate alias requires official identity evidence")
        matcher.aliases[" ".join(expansion.person(alias["source_name"]))] = alias["app_name"]
    geography = VerifiedMunicipalities(source["county_fips"][:2])
    rows, reports, claimed = [], [], set()
    for contest in source["contests"]:
        report = {"title": contest["title"]}
        reports.append(report)
        race, columns = match_columns(matcher, source_scope(contest["title"]), contest["choices"])
        if not race:
            report["status"] = "unmatched_race_or_roster"
            continue
        if race.id in claimed:
            raise ValueError("Multiple source contests resolve to one race")
        claimed.add(race.id)
        name = f'{source["county"]} County {source["state"]} 2026 verified municipal returns'
        added, detail = common.municipal_rows(race.id, columns, contest, geography,
            source["county_fips"], name, contest.get("url", source["url"]))
        rows.extend(added)
        report.update(detail, race_id=race.id,
                      represented_choices=len(columns), source_choices=len(contest["choices"]))
    report = {k: v for k, v in source.items() if k != "contests"}
    report["contests"] = reports
    expansion.load_verified(db, rows, report, apply)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--county", action="append")
    args = parser.parse_args(argv)
    sources = json.loads(SOURCES.read_bytes())
    sources = [s for s in sources if not args.county or s["county_fips"] in args.county]
    if not sources:
        parser.error("No configured counties selected")
    AUDIT.mkdir(parents=True, exist_ok=True)
    # Small, recoverable backup of only the municipal table's affected counties.
    # Never copy/replace the live database or modify county/headline results.
    if args.apply:
        with sqlite3.connect(f'file:{ROOT / "data/election.db"}?mode=ro', uri=True) as connection:
            connection.row_factory = sqlite3.Row
            backup = [dict(r) for s in sources for r in connection.execute(
                "SELECT * FROM municipal_snapshots WHERE municipality_geoid LIKE ?", (s["county_fips"] + "%",))]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        atomic_write_json(ROOT / "output/backups" / ("municipal_verified_" + stamp) / "municipal_rows_before.json", backup)
    def safely_fetch(source):
        try:
            return fetch(source)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            return {**source, "error": str(exc)[:400]}
    # All network traffic ends before a database write transaction begins.
    with ThreadPoolExecutor(max_workers=3) as pool:
        fetched = list(pool.map(safely_fetch, sources))
    from app.db import SessionLocal
    report_path = AUDIT / ("applied.json" if args.apply else "dry_run.json")
    previous = json.loads(report_path.read_bytes()).get("sources", []) if report_path.exists() else []
    reports = {r["county_fips"]: r for r in previous}
    for source in fetched:
        if source.get("error"):
            report = source
        else:
            try:
                with SessionLocal() as db:
                    report = import_source(db, source, args.apply)
            except (ValueError, KeyError, TypeError) as exc:
                report = {k: v for k, v in source.items() if k != "contests"}
                report["error"] = str(exc)[:500]
        report["checked_at"] = datetime.now(timezone.utc).isoformat()
        reports[source["county_fips"]] = report
        print(source["county"], json.dumps(report.get("loader", report.get("error"))), flush=True)
        atomic_write_json(report_path,
            {"checked_at": datetime.now(timezone.utc).isoformat(), "applied": args.apply, "sources": list(reports.values())})


if __name__ == "__main__":
    main()
