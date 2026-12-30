"""Import Michigan's official county precinct returns, without estimating local votes.

Public sources and their election dates live in data/michigan_municipal_sources.json.
Wayne's two complementary workbooks are processed together. Clarity feeds reconcile
every choice against the county summary. Unsupported/ambiguous contests stay out.
Run: python -m ingestion.michigan_municipal [--dry-run] [--county Wayne] [--force]
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timezone
import hashlib
import itertools
import json
from pathlib import Path
import re

import httpx
import openpyxl
from sqlalchemy.orm import joinedload

from app.models.election import Office, OfficeType, Race
from ingestion import load_municipal_results as loader
from ingestion.clarity_municipal import Municipalities, fetch_event, norm

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "data/michigan_municipal_sources.json"
CACHE = ROOT / "data/michigan_municipal_cache"
REPORT = ROOT / "data/michigan_municipal_report.json"


class SourceUnavailable(ValueError):
    """The official site explicitly says public precinct detail is unavailable."""


def integer(value):
    if isinstance(value, bool) or value is None or str(value).strip() == "":
        raise ValueError("missing vote count")
    number = float(str(value).replace(",", ""))
    if number < 0 or not number.is_integer():
        raise ValueError(f"invalid vote count {value!r}")
    return int(number)


# Michigan's statewide education boards and Supreme Court, worded differently by every county.
# The key is what the app's office title says (after norm()), so a match is checked against it.
BOARD_TITLES = (
    ("state board education", r"state board education"),
    ("michigan state university", r"trustee.*michigan state university|michigan state university.*trustee|^msu trustee"),
    ("university michigan", r"regent.*university michigan|university michigan.*regent|^u m regent"),
    ("wayne state university", r"governor.*wayne state|wayne state.*governor"),
    ("supreme court", r"justice.*supreme court|supreme court justice"),
)
BOARD_QUALIFIERS = {key for key, _ in BOARD_TITLES}


def office_scope(title):
    """Recognise explicit office/district labels, never treat local questions as state ones."""
    text = norm(title)
    # Before the university / "vote for 2" exclusions, which are for local boards.
    for qualifier, pattern in BOARD_TITLES:
        if re.search(pattern, text):
            return OfficeType.OTHER_STATEWIDE, qualifier
    if "university" in text or re.search(r"vote for\s+[2-9]", text):
        return None
    for pattern, office in [
        (r"^governor(?:\s|$)|^dem governor|^rep governor", OfficeType.GOVERNOR),
        (r"secretary of state", OfficeType.SECRETARY_OF_STATE),
        (r"attorney general", OfficeType.ATTORNEY_GENERAL),
        (r"united states senat|u s senat|us senat", OfficeType.SENATE),
    ]:
        if re.search(pattern, text):
            return office, None
    for pattern, office in [
        (r"representative in congress|u s representative|united states representative", OfficeType.HOUSE),
        (r"state senator|state senate", OfficeType.STATE_LEG_UPPER),
        (r"state representative|state house|representative in state legislature", OfficeType.STATE_LEG_LOWER),
    ]:
        if re.search(pattern, text):
            district = re.search(r"(?:district|dist)\s*0*(\d+)", text)
            if not district:
                district = re.search(r"\b(\d+)(?:st|nd|rd|th)\b", text)
            return (office, str(int(district[1]))) if district else None
    proposal = re.search(r"^(?:(?:state|statewide|michigan)\s+(?:michigan\s+)?proposal\s*(?:(?:2026|26)\s*)?|proposal\s+(?:2026|26)\s+)(\d+)\b", text)
    return (OfficeType.BALLOT_MEASURE, proposal[1]) if proposal else None


def choice(value):
    text = str(value).strip()
    party = re.search(r"\(([A-Z]{1,4})\)\s*$", text)
    return {"name": re.sub(r"\s*\([A-Z]{1,4}\)\s*$", "", text).strip(), "party": party[1] if party else ""}


def workbook_contests(path):
    """Read only precinct Total rows; verify mode sums and both published footer totals."""
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            iterator = sheet.iter_rows(values_only=True)
            head = list(itertools.islice(iterator, 7))
            title = next((str(r[0]).strip() for r in head if r and r[0] and "(Vote" in str(r[0])), "")
            if not title or not office_scope(title):
                continue
            header = next((r for r in head if r and r[0] == "Precinct" and "Total Votes" in r), None)
            if header is None:
                raise ValueError(f"{sheet.title}: no candidate header")
            end = header.index("Total Votes")
            columns = [i for i in range(5, end) if str(header[i] or "").strip()]
            choices = [choice(header[i]) for i in columns]
            if not choices:
                raise ValueError(f"{title}: no choices")
            precincts, footers, seen = [], [], set()
            current, modes, consumed = None, [], True
            for row in itertools.chain(head[head.index(header) + 1 :], iterator):
                label = " ".join(str(row[0] or "").split()) if row else ""
                if not label:
                    continue
                if re.search(r",.*\b(?:Precinct|CB)\b", label, re.I):
                    if current and not consumed:
                        raise ValueError(f"{title}: missing total for {current}")
                    if label in seen:
                        raise ValueError(f"{title}: duplicate precinct {label}")
                    seen.add(label)
                    current, modes, consumed = label, [], False
                elif label == "Total" or label.endswith("County - Total"):
                    values = [integer(row[i]) for i in columns]
                    if sum(values) != integer(row[end]):
                        raise ValueError(f"{title}: candidate sum differs from Total Votes: {label}")
                    if label == "Total":
                        if not current or consumed:
                            raise ValueError(f"{title}: duplicate/orphan Total")
                        if not modes or [sum(v[i] for v in modes) for i in range(len(choices))] != values:
                            raise ValueError(f"{title}: voting modes do not reconcile for {current}")
                        precincts.append((current, values))
                        consumed = True
                    else:
                        footers.append(values)
                elif current and not consumed:
                    # These are the published mode rows, not registrations or ballots cast.
                    if norm(label) not in {"early voting", "election day", "absentee", "pre process absentee"}:
                        raise ValueError(f"{title}: unknown voting mode {label}")
                    modes.append([integer(row[i]) for i in columns])
            overall = [sum(v[i] for _, v in precincts) for i in range(len(choices))]
            if not consumed or not precincts or not footers or any(v != overall for v in footers):
                raise ValueError(f"{title}: precinct totals differ from county footer")
            yield {"title": title, "choices": choices, "precincts": precincts, "totals": overall, "progress": 1.0}
    finally:
        workbook.close()


def clarity_contests(client, source, version=None):
    if version is None:
        summary, details = fetch_event(client, "MI", source["slug"], source["event_id"])
    else:
        base = f"https://results.enr.clarityelections.com/MI/{source['slug']}/{source['event_id']}/{version}"
        response = client.get(base + "/json/en/summary.json")
        response.raise_for_status()
        summary = response.json()
        response = client.get(base + "/json/details.json")
        response.raise_for_status()
        details = {v["K"]: v for v in response.json().get("Contests", [])}
    for contest in summary:
        if not office_scope(contest["C"]):
            continue
        detail = details.get(contest["K"])
        if not detail:
            continue
        choices = [{"name": n, "party": (contest.get("P") or [""] * len(contest["CH"]))[i]} for i, n in enumerate(contest["CH"])]
        precincts = list(zip(detail["P"], detail["V"], strict=True))
        totals = [integer(v) for v in contest["V"]]
        if len({p for p, _ in precincts}) != len(precincts):
            raise ValueError(f"{contest['C']}: duplicate precincts")
        if any(len(v) != len(totals) for _, v in precincts):
            raise ValueError(f"{contest['C']}: malformed vote columns")
        precincts = [(p, [integer(n) for n in v]) for p, v in precincts]
        if [sum(v[i] for _, v in precincts) for i in range(len(totals))] != totals:
            raise ValueError(f"{contest['C']}: precinct and county summary disagree")
        progress = min(1.0, contest["PR"] / contest["TP"]) if contest.get("TP") else 0.0
        yield {"title": contest["C"], "choices": choices, "precincts": precincts, "totals": totals, "progress": progress}


def english(values):
    return next((v["text"] for v in values or [] if v.get("languageId") == "en"), "")


def enhanced_contest(payload):
    """Use published option IDs/counts, not ordering or geographic overlap estimates."""
    detail = payload["ballotItemWithBreakdown"]
    choices = detail["summaryResults"]["ballotOptions"]
    keys = [c["id"] for c in choices]
    precincts = []
    seen = set()
    breakdown = detail["breakdownResults"]
    if len(breakdown) != detail["breakdownResultCount"]:
        raise ValueError("truncated precinct breakdown")
    for row in breakdown:
        precinct = row["precinct"]
        if precinct["id"] in seen:
            raise ValueError("duplicate precinct breakdown")
        seen.add(precinct["id"])
        options = {c["id"]: c for c in row["ballotOptions"]}
        if set(options) != set(keys) or len(options) != len(row["ballotOptions"]):
            raise ValueError("precinct candidate IDs differ from summary")
        votes = [integer(options[k]["voteCount"]) for k in keys]
        if sum(votes) != integer(row["voteTotal"]):
            raise ValueError("precinct candidate votes differ from published total")
        for c in options.values():
            if c.get("groupResults") and sum(integer(g["voteCount"]) for g in c["groupResults"]) != integer(c["voteCount"]):
                raise ValueError("precinct voting-mode counts do not reconcile")
        precincts.append((english(precinct["name"]), votes))
    totals = [integer(c["voteCount"]) for c in choices]
    if [sum(v[i] for _, v in precincts) for i in range(len(keys))] != totals or sum(totals) != integer(detail["voteTotal"]):
        raise ValueError("precinct counts differ from county contest total")
    progress = detail["reportingStatus"]
    return {
        "title": english(detail["name"]),
        "choices": [{"name": english(c["name"]), "party": (c.get("party") or {}).get("abbreviation", "")} for c in choices],
        "precincts": precincts,
        "totals": totals,
        "progress": min(1.0, progress["reportingUnits"] / progress["totalUnits"]) if progress.get("totalUnits") else 0.0,
    }


def enhanced_contests(client, base, data):
    for contest in data["ballotItems"]:
        title = english(contest["name"])
        if not office_scope(title):
            continue
        response = client.get(base + "/data/ballot-item/" + contest["id"])
        response.raise_for_status()
        yield enhanced_contest(response.json())


class ExactMunicipalities(Municipalities):
    """Use exact published names/types only; no spelling-distance guesses."""

    def __init__(self, state_fips, county_fips, aliases=None):
        super().__init__(state_fips, county_fips)
        self.aliases = aliases or {}
        if any(v["geoid"] not in {m["geoid"] for m in self.items} or not v.get("source_url") for v in self.aliases.values()):
            raise ValueError("municipality aliases must have county-matched GEOIDs and public evidence")

    def assign(self, label):
        words = self.core(label)
        full = " ".join(words)
        if full in self.aliases:
            return self.aliases[full]["geoid"]
        types = {"township", "city", "town", "village", "borough", "charter"}
        bare = " ".join(w for w in words if w not in types)
        typed = set(words) & types - {"charter"}
        exact = [m for m in self.items if m["full"] == full]
        if len(exact) == 1:
            return exact[0]["geoid"]
        hits = [m for m in self.items if m["bare"] == bare and (not typed or typed <= m["types"])]
        if not hits:
            hits = [m for m in self.items if m["bare"].replace(" ", "") == bare.replace(" ", "") and (not typed or typed <= m["types"])]
        return hits[0]["geoid"] if len(hits) == 1 else None


def person_key(name):
    # Tickets are attached to the governor, not to a new lieutenant-governor race.
    name = re.split(r"\s*/\s*", name)[0]
    name = re.sub(r"^(?:DEM|REP|LIB|UST|GRN|NLP|WCP|NON)\s+(?:-\s*)?", "", name, flags=re.I)
    return [w for w in loader.fold(name).split() if len(w) > 1 and w not in {"jr", "sr", "ii", "iii", "iv"}]


def candidate_match(race, printed):
    name, party = printed["name"], printed["party"].upper()
    if party:  # Macomb prints "WC Mary Anne Hering"
        name = re.sub(r"^" + re.escape(party) + r"\s+", "", name, flags=re.I)
    if race.office.type == OfficeType.GOVERNOR:
        name = re.split(r"\s+(?:and|&|-)\s+", name, flags=re.I)[0]
    if loader.fold(name) in {"yes", "no"}:
        return loader.candidate_for(race, name)
    want = person_key(name)
    if not want:
        return None
    aliases = {"D": "DEM", "DEMOCRATIC": "DEM", "DEMOCRAT": "DEM", "R": "REP", "REPUBLICAN": "REP", "U.S. TAXPAYERS": "UST", "NATURAL LAW": "NLP", "NL": "NLP", "WORKING CLASS": "WCP", "WC": "WCP", "GREEN": "GRN", "LIBERTARIAN": "LIB", "NON": "NP"}
    party = aliases.get(party, party)
    eligible = [c for c in race.candidates if not c.withdrawn and (not party or aliases.get(c.party.upper(), c.party.upper()) == party)]
    exact = [c for c in eligible if person_key(c.name) == want]
    if len(exact) == 1:
        return exact[0]
    # A missing middle name/initial is accepted only when first+last identify ONE candidate.
    hits = [c for c in eligible if person_key(c.name) and (person_key(c.name)[0], person_key(c.name)[-1]) == (want[0], want[-1])]
    return hits[0] if len(hits) == 1 else None


def race_for(races, source, contest):
    office, district = office_scope(contest["title"])
    party = source.get("party")
    if source["kind"] == "PRIMARY" and not party:
        m = re.search(r"\b(DEM|REP)\b", contest["title"], re.I)
        coded = {c["party"].upper() for c in contest["choices"] if c["party"] and "write" not in c["name"].lower()}
        party = m[1].upper() if m else (next(iter(coded)) if len(coded) == 1 else None)
    hits = []
    for race in races:
        if race.office.type != office or race.election_type.value != source["kind"] or str(race.election_date) != source["election_date"]:
            continue
        if source["kind"] == "PRIMARY" and (not party or race.party != party):
            continue
        if district in BOARD_QUALIFIERS:
            # Two Supreme Court terms share a title: the whole named roster decides.
            if district not in norm(race.office.title) or not all(
                    candidate_match(race, c) for c in contest["choices"]
                    if "write" not in c["name"].lower() and not c["name"].startswith("(W)")):
                continue
        elif district:
            digits = re.findall(r"\d+", race.office.district or "")
            if not digits or int(digits[-1]) != int(district):
                continue
        hits.append(race)
    return hits[0] if len(hits) == 1 else None


def normalized_rows(races, source, contests, municipalities):
    rows, report, claimed = [], [], set()
    for contest in contests:
        item = {"contest": contest["title"]}
        report.append(item)
        race = race_for(races, source, contest)
        if race is None:
            item.update(status="skipped", reason="no unique race for this date, office, district and party")
            continue
        if race.id in claimed:
            raise ValueError(f"duplicate source contests for race {race.id}")
        claimed.add(race.id)
        mapping = {i: candidate_match(race, c) for i, c in enumerate(contest["choices"])}
        ids = [c.id for c in mapping.values() if c is not None]
        if not ids or len(set(ids)) != len(ids):
            item.update(status="rejected", reason="ambiguous candidate mapping", race_id=race.id)
            continue
        sums = defaultdict(lambda: [0] * len(mapping))
        unassigned = []
        for label, values in contest["precincts"]:
            geoid = municipalities.assign(label)
            if geoid is None:
                if any(values):
                    unassigned.append(label)
                continue
            sums[geoid] = [a + b for a, b in zip(sums[geoid], values, strict=True)]
        if unassigned:
            item.update(status="rejected", reason="nonzero precincts lack exact municipal identity", examples=unassigned[:8], race_id=race.id)
            continue
        omitted = 0
        for geoid, values in sums.items():
            total = sum(values)
            mapped_leader = max((values[i] for i, c in mapping.items() if c is not None), default=0)
            unknown_leader = max((values[i] for i, c in mapping.items() if c is None), default=-1)
            if not total or unknown_leader >= mapped_leader:
                omitted += 1
                continue
            for i, candidate in mapping.items():
                if candidate is not None:
                    rows.append(
                        {
                            "race_id": race.id,
                            "candidate_id": candidate.id,
                            "geoid": geoid,
                            "votes": values[i],
                            "total_votes": total,
                            "pct_reporting": str(contest["progress"]),
                            "is_final": "false",
                            "source_name": source["source_name"],
                            "source_url": source["source_url"],
                        }
                    )
        item.update(
            status="ok",
            race_id=race.id,
            municipalities=len(sums) - omitted,
            county_choice_totals=contest["totals"],
            omitted_units=omitted,
            unmapped_choices=[c["name"] for i, c in enumerate(contest["choices"]) if mapping[i] is None],
        )
    return rows, report


def cached_download(client, url, path):
    metadata_path = path.with_suffix(".http.json")
    metadata = json.loads(metadata_path.read_text()) if metadata_path.exists() else {}
    headers = {}
    if path.exists():
        if metadata.get("etag"):
            headers["If-None-Match"] = metadata["etag"]
        if metadata.get("last_modified"):
            headers["If-Modified-Since"] = metadata["last_modified"]
    response = client.get(url, headers=headers)
    if response.status_code == 304 and path.exists():
        return False, hashlib.sha256(path.read_bytes()).hexdigest()
    response.raise_for_status()
    content = response.content
    if not content.startswith(b"PK"):
        raise ValueError("official workbook response is not XLSX")
    digest = hashlib.sha256(content).hexdigest()
    changed = not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != digest
    if changed:
        temp = path.with_suffix(".tmp")
        temp.write_bytes(content)
        temp.replace(path)
    metadata_path.write_text(json.dumps({"etag": response.headers.get("etag"), "last_modified": response.headers.get("last-modified")}), encoding="utf-8")
    return changed, digest


def refresh(*, dry_run=False, county=None, force=False):
    from app.services.poll_score_refresh import single_writer

    with single_writer(CACHE / "refresh.lock") as acquired:
        if not acquired:
            print("already_running", flush=True)
            return {"sources": [], "races": [], "loaded": 0, "status": "already_running"}
        return _refresh(dry_run=dry_run, county=county, force=force)


def _refresh(*, dry_run=False, county=None, force=False):
    from app.db import SessionLocal

    CACHE.mkdir(parents=True, exist_ok=True)
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    previous = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    checked_at = datetime.now(timezone.utc).isoformat()
    report = {"checkedAt": checked_at, "dry_run": dry_run, "sources": [], "loaded": 0, "races": [], "coverageComplete": False}
    with httpx.Client(timeout=60, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as client:
        for source in config["sources"]:
            if county and source["county"].lower() != county.lower():
                continue
            result = {"id": source["id"], "county": source["county"], "kind": source["kind"], "checkedAt": checked_at}
            report["sources"].append(result)
            if date.fromisoformat(source["election_date"]) > date.today():
                result.update(status="upcoming")
                continue
            try:
                fingerprints = []
                old = next((s for s in previous.get("sources", []) if s["id"] == source["id"]), {})
                if source["format"] == "wayne_xlsx":
                    paths = []
                    for i, url in enumerate(source["workbooks"]):
                        path = CACHE / f"{source['id']}_{i}.xlsx"
                        _, digest = cached_download(client, url, path)
                        fingerprints.append(digest)
                        paths.append(path)
                    if not force and not dry_run and old.get("fingerprints") == fingerprints and old.get("status") in {"loaded", "unchanged"}:
                        result.update(old, status="unchanged", checkedAt=checked_at)
                        continue
                    # Materialise both files before a transaction; either file failing preserves both old portions.
                    contests_by_title = {}
                    for path in paths:
                        for contest in workbook_contests(path):
                            key = contest["title"]
                            if key not in contests_by_title:
                                contests_by_title[key] = contest
                            else:
                                target = contests_by_title[key]
                                if target["choices"] != contest["choices"]:
                                    raise ValueError(f"{key}: complementary workbooks have different choices")
                                if set(p for p, _ in target["precincts"]) & set(p for p, _ in contest["precincts"]):
                                    raise ValueError(f"{key}: overlapping complementary workbooks")
                                target["precincts"] += contest["precincts"]
                                target["totals"] = [a + b for a, b in zip(target["totals"], contest["totals"], strict=True)]
                    contests = list(contests_by_title.values())
                elif source["format"] == "enhanced":
                    base = f"https://app.enhancedvoting.com/results/public/api/elections/{source['jurisdiction']}/{source['event_id']}"
                    response = client.get(base + "/data")
                    response.raise_for_status()
                    data = response.json()
                    election = data["election"]
                    if election["electionDate"] != source["election_date"] or bool(election["isPrimary"]) != (source["kind"] == "PRIMARY") or not election.get("isProduction"):
                        raise ValueError("official election date or stage differs from configured source")
                    if election.get("precinctResultsProtected") or not election.get("includePrecinctResults"):
                        raise SourceUnavailable("source has not published public precinct results; county PDF canvass still needs an adapter")
                    fingerprints = [election["publishVersionId"]]
                    if not force and not dry_run and old.get("fingerprints") == fingerprints and old.get("status") in {"loaded", "unchanged"}:
                        result.update(old, status="unchanged", checkedAt=checked_at)
                        continue
                    contests = list(enhanced_contests(client, base, data))
                else:
                    version_response = client.get(source["source_url"].rstrip("/") + "/current_ver.txt")
                    version_response.raise_for_status()
                    version = version_response.text.strip()
                    if not version.isdigit():
                        raise ValueError("invalid Clarity version")
                    fingerprints = [version]
                    if not force and not dry_run and old.get("fingerprints") == fingerprints and old.get("status") in {"loaded", "unchanged"}:
                        result.update(old, status="unchanged", checkedAt=checked_at)
                        continue
                    contests = list(clarity_contests(client, source, version))
                municipalities = ExactMunicipalities("26", source["county_fips"], source.get("municipality_aliases"))
                with SessionLocal() as db:
                    races = (
                        db.query(Race)
                        .join(Office)
                        .options(joinedload(Race.office), joinedload(Race.candidates))
                        .filter(Office.state_fips == "26", Race.election_date == date.fromisoformat(source["election_date"]))
                        .all()
                    )
                    rows, details = normalized_rows(races, source, contests, municipalities)
                    loaded = loader.load_rows(db, rows, dry_run=True)
                    if loaded["rejected"]:
                        raise ValueError("loader validation: " + "; ".join(loaded["rejected"][:3]))
                    if not dry_run:
                        loaded = loader.load_rows(db, rows)
                    result.update(status="loaded", loaded=loaded["loaded"], municipalities=loaded["municipalities"], races=loaded["races"], contests=details, fingerprints=fingerprints)
                    report["loaded"] += loaded["loaded"]
                    report["races"] += loaded["races"]
            except SourceUnavailable as exc:
                result.update(status="unavailable", reason=str(exc))
            except Exception as exc:
                result.update(status="failed", error=f"{type(exc).__name__}: {exc}")
            print(f"{source['id']}: {result['status']} {result.get('loaded', '')} {result.get('error', '')}", flush=True)
    report["races"] = sorted(set(report["races"]))
    if county:
        report["sources"] += [s for s in previous.get("sources", []) if s["county"].lower() != county.lower()]
    # Dry-runs cannot advance the successful-import checkpoint.
    path = REPORT.with_name("michigan_municipal_dry_run.json") if dry_run else REPORT
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    temp.replace(path)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--county")
    args = parser.parse_args()
    result = refresh(dry_run=args.dry_run, county=args.county, force=args.force)
    return 1 if any(s["status"] == "failed" for s in result["sources"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
