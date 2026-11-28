"""Career-first portrait research; never assigns photos or grants reuse rights.

Look through current AND retired state officeholders and congressional history,
including former parties. These are research leads: an official image, name
match, missing Wikidata claim or missing image is not a rights/identity decision.
Run ``inventory`` with cached data; ``fetch`` downloads the public YAML records
for those leads, with a bounded worker pool and a persistent cache.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
from pathlib import Path
import re
import zipfile
from urllib.parse import urlparse, urlencode

import requests
import yaml

from app.services.us_portrait_policy import OFFICES
from ingestion.us_portrait_backfill import clean_name, tokens
from ingestion.us_studio_portraits import ROOT, WORK as STUDIO, candidate_rows, read, write
from ingestion import portrait_manifest as pm

WORK = ROOT / "data/us_office_portraits"
REPOSITORY = "https://raw.githubusercontent.com/openstates/people/main/"
TREE_PATH = re.compile(r"^data/([a-z]{2})/(legislature|executive|retired)/([^/]+)\.yml$")
UUID_TAIL = re.compile(r"-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
NICKNAMES = {"matt": "matthew", "bob": "robert", "bobby": "robert", "jim": "james",
             "dave": "david", "tom": "thomas", "bill": "william", "joe": "joseph"}


def load_record(text: str):
    # Historical Congress YAML is large; the safe C parser avoids a long CPU
    # stall in this offline maintenance command. Never use an unsafe loader.
    return yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))


def name_key(name: str) -> tuple[str, str] | None:
    parts = tokens(clean_name(name))
    parts = [p for p in parts if p not in {"jr", "sr", "ii", "iii", "iv"}]
    if len(parts) < 2:
        return None
    return NICKNAMES.get(parts[0], parts[0]), parts[-1]


def state_file_leads(rows: list[dict], tree: dict, *, offices=None) -> list[dict]:
    offices = OFFICES if offices is None else offices
    index: dict[tuple, list] = {}
    for row in rows:
        if row["office"] in offices and name_key(row["name"]):
            index.setdefault((row["state"], name_key(row["name"])), []).append(row)
    leads = []
    for record in tree.get("tree", []):
        path = record.get("path", "")
        match = TREE_PATH.fullmatch(path)
        if not match or record.get("type", "blob") != "blob":
            continue
        state, collection, filename = match.groups()
        name = UUID_TAIL.sub("", filename).replace("-", " ")
        matches = index.get((state.upper(), name_key(name)), [])
        if matches:
            leads.append({"path": path, "state": state.upper(), "collection": collection,
                          "filename_name": name, "rows": matches,
                          "status": "career_lead_requires_identity_and_source_review"})
    return leads


def public_urls(items: list[dict]) -> list[str]:
    return sorted({item["url"] for item in items if isinstance(item, dict)
                   and urlparse(item.get("url", "")).scheme in {"http", "https"}
                   and urlparse(item["url"]).hostname})


def career_record(lead: dict, person: dict, as_of: date) -> dict:
    jurisdiction = f"ocd-jurisdiction/country:us/state:{lead['state'].lower()}/government"
    roles = [{k: v.isoformat() if isinstance(v, date) else v for k, v in r.items()}
             for r in person.get("roles", []) if r.get("jurisdiction") == jurisdiction]
    roles = [{**r, "not_started_as_of_review": bool(r.get("start_date") and r["start_date"] > as_of.isoformat())}
             for r in roles]
    roles.sort(key=lambda r: (not r["not_started_as_of_review"], r.get("end_date", "9999")), reverse=True)
    parties = [p.get("name", "") for p in person.get("party", [])]
    return {**lead, "record_name": person.get("name"), "government_person_id": person.get("id"),
            "role_history": roles, "party_history": parties,
            "identity_status": "manual_review_required_even_when_names_match",
            "official_source_leads": public_urls(person.get("links", []) + person.get("sources", [])),
            "portrait_url_lead": person.get("image"),
            "image_status": "image_located_rights_and_quality_unreviewed" if person.get("image") else "record_has_no_image_continue_office_search",
            "rights_status": "unreviewed_not_permission_to_publish",
            "review_as_of": as_of.isoformat(), "record_source": REPOSITORY + lead["path"]}


def congressional_leads(rows: list[dict], members: list[dict], *, offices=None) -> list[dict]:
    """A party change must surface for review instead of hiding former service."""
    offices = OFFICES if offices is None else offices
    index: dict[tuple, list] = {}
    for member in members:
        name = member.get("name", {})
        labels = {name.get("official_full", ""), " ".join(filter(None, [name.get("first"), name.get("last")])),
                  " ".join(filter(None, [name.get("nickname"), name.get("last")]))}
        for state in {term.get("state") for term in member.get("terms", [])}:
            for key in {name_key(label) for label in labels} - {None}:
                index.setdefault((state, key), []).append(member)
    leads = []
    for row in rows:
        if row["office"] not in offices:
            continue
        seen = set()
        for member in index.get((row["state"], name_key(row["name"])), []):
            identity = member.get("id", {}).get("bioguide")
            if not identity or identity in seen:
                continue
            seen.add(identity)
            leads.append({"candidate": row, "government_ids": member["id"], "record_name": member["name"],
                          "role_history": member.get("terms", []),
                          "status": "identity_and_latest_office_review_required",
                          "note": "Past party may differ; no automatic assignment from this lead."})
    return leads


def military_portrait_leads(rows: list[dict], manifest: dict, entities: dict) -> list[dict]:
    """Service/rank claims open a research queue, never a photo or license grant."""
    by_id = {r['id']: r for r in rows if r['office'] in OFFICES}
    leads = []
    for person in manifest.get('people', {}).values():
        qid = person.get('wikidata')
        if person.get('country') != 'USA' or not qid:
            continue
        entity = entities.get(qid, {})
        claims = {key: [c for c in entity.get('claims', {}).get(key, [])
                        if c.get('rank') != 'deprecated' and c.get('mainsnak', {}).get('snaktype') == 'value']
                  for key in ['P241', 'P410']}
        if not any(claims.values()):
            continue
        candidates = [by_id[cid] for cid in person.get('candidate_ids', []) if cid in by_id]
        if not candidates:
            continue
        # Candidate IDs are provenance leads from earlier reviewed sources;
        # office/identity, namesakes and current role still need human review.
        name = entity.get('labels', {}).get('en', {}).get('value') or candidates[0]['name']
        leads.append({'name': name, 'wikidata': qid, 'rows': candidates, 'service_claims': claims,
                      'identity_source': 'https://www.wikidata.org/wiki/' + qid,
                      'dvids_search': 'https://www.dvidshub.net/search?' + urlencode({'q': '"' + name + '"', 'type': 'image'}),
                      'source_catalogs': ['https://www.army.mil/', 'https://www.navy.mil/',
                                          'https://www.af.mil/About-Us/Biographies/', 'https://www.marines.mil/',
                                          'https://www.nasa.gov/humans-in-space/astronauts/'],
                      'status': 'military_source_identity_date_lighting_and_rights_review_required',
                      'selection_rule': 'Prefer the newest suitable verified portrait across government, military and released campaign sources; do not replace a newer civilian portrait merely because an older uniformed image exists.',
                      'rights_rule': 'Check the specific image photographer, public-domain/reuse notice and credit. Agency hosting, a military uniform or military service alone does not establish reuse rights. Do not imply endorsement.'})
    return leads


def military_inventory() -> dict:
    cached = read(WORK / 'military/veteran_entities.json', {})
    leads = military_portrait_leads(candidate_rows(), pm.load(), cached.get('entities', {}))
    write(WORK / 'military/portrait_leads.json', leads)
    summary = {'identities_with_metadata': len(cached.get('entities', {})), 'deferred_identities': len(cached.get('deferred', [])),
               'service_or_rank_leads': len(leads), 'candidate_entries_with_leads': len({r['id'] for g in leads for r in g['rows']}),
               'photos_automatically_published': 0,
               'limitations': 'An incomplete research queue, not an exhaustive list of veterans. Missing claims are not evidence of no military service. Each actual photo still needs individual review.'}
    write(WORK / 'military/inventory.json', summary)
    return summary


def cache_path(path: str, directory: Path) -> Path:
    if not TREE_PATH.fullmatch(path):
        raise ValueError("Unexpected repository path")
    return directory / Path(path).name


def fetch_record(lead: dict, directory: Path) -> dict:
    path = cache_path(lead["path"], directory)
    if path.is_file():
        return {"path": lead["path"], "status": "cached"}
    try:
        response = requests.get(REPOSITORY + lead["path"], timeout=(8, 25),
                                headers={"User-Agent": "ElectionTerminalPortraitResearch/1.0"})
        if response.status_code != 200:
            return {"path": lead["path"], "status": "deferred", "http_status": response.status_code,
                    "retry_after": response.headers.get("Retry-After")}
        person = load_record(response.text)
        if not isinstance(person, dict) or not str(person.get("id", "")).startswith("ocd-person/"):
            raise ValueError("Not a person record")
        path.write_text(response.text, encoding="utf-8")
        return {"path": lead["path"], "status": "downloaded", "sha256": hashlib.sha256(response.content).hexdigest()}
    except (requests.RequestException, ValueError, yaml.YAMLError) as exc:
        return {"path": lead["path"], "status": "deferred", "error": type(exc).__name__}


def archive_records(archive: Path, leads: list[dict], directory: Path) -> list[dict]:
    """Read only requested, validated person records; never extract ZIP paths."""
    directory.mkdir(parents=True, exist_ok=True)
    wanted = {lead["path"]: lead for lead in leads if TREE_PATH.fullmatch(lead["path"])}
    results = []
    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            _, _, path = entry.filename.partition("/")
            if path not in wanted or not TREE_PATH.fullmatch(path):
                continue
            if entry.file_size > 1_000_000:
                raise ValueError("Unexpectedly large person record")
            raw = bundle.read(entry)
            person = load_record(raw.decode("utf-8"))
            if not isinstance(person, dict) or not str(person.get("id", "")).startswith("ocd-person/"):
                raise ValueError("Archive member is not a person record")
            file = cache_path(path, directory)
            digest = hashlib.sha256(raw).hexdigest()
            if file.exists() and file.read_bytes() != raw:
                history = directory / "history"
                history.mkdir(exist_ok=True)
                previous = file.read_bytes()
                (history / (hashlib.sha256(previous).hexdigest() + ".yml")).write_bytes(previous)
            file.write_bytes(raw)
            results.append({"path": path, "status": "downloaded", "sha256": digest})
    found = {r["path"] for r in results}
    results.extend({"path": path, "status": "deferred", "error": "Missing from archive"}
                   for path in wanted if path not in found)
    return results


def inventory(*, fetch: bool, as_of: date, all_us_offices: bool = False, archive: bool = False) -> dict:
    rows = candidate_rows()
    offices = ({r["office"] for r in rows} - {"BALLOT_MEASURE", "HYPOTHETICAL_MARGIN"}) if all_us_offices else OFFICES
    output = WORK / "all_us" if all_us_offices else WORK
    tree = read(WORK / "openstates_people_tree.json", {})
    archive_path = output / "people-main.zip"
    if archive:
        output.mkdir(parents=True, exist_ok=True)
        url = "https://codeload.github.com/openstates/people/zip/refs/heads/main"
        response = requests.get(url, stream=True, timeout=(8, 45),
                                headers={"User-Agent": "ElectionTerminalPortraitResearch/1.0"})
        response.raise_for_status()
        temporary = archive_path.with_suffix(".part")
        size = 0
        try:
            with temporary.open("wb") as file:
                for chunk in response.iter_content(262144):
                    size += len(chunk)
                    if size > 100_000_000:
                        raise ValueError("Person archive exceeds the download limit")
                    file.write(chunk)
            temporary.replace(archive_path)
        finally:
            response.close()
            temporary.unlink(missing_ok=True)
        with zipfile.ZipFile(archive_path) as bundle:
            tree = {"tree": [{"path": entry.filename.partition("/")[2], "type": "blob"}
                             for entry in bundle.infolist()
                             if TREE_PATH.fullmatch(entry.filename.partition("/")[2])],
                    "source": url, "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest()}
        write(output / "archive_tree.json", tree)
    leads = state_file_leads(rows, tree, offices=offices)
    write(output / "openstates_career_file_leads.json", leads)
    directory = output / "openstates_cache"
    directory.mkdir(parents=True, exist_ok=True)
    if archive:
        write(output / "career_fetch_status.json", archive_records(archive_path, leads, directory))
    elif fetch:
        with ThreadPoolExecutor(max_workers=3) as pool:
            fetched = list(pool.map(lambda lead: fetch_record(lead, directory), leads))
        write(output / "career_fetch_status.json", fetched)
    records = []
    for lead in leads:
        path = cache_path(lead["path"], directory)
        if path.is_file():
            record = career_record(lead, load_record(path.read_text(encoding="utf-8")), as_of)
            record["cached_record_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            records.append(record)
    write(output / "state_office_career_leads.json", records)
    members = []
    for name in ["legislators-current.yaml", "legislators-historical.yaml"]:
        path = STUDIO / "sources" / name
        if path.is_file():
            members.extend(load_record(path.read_text(encoding="utf-8")))
    congress = congressional_leads(rows, members, offices=offices)
    write(output / "congress_career_leads.json", congress)
    summary = {"review_as_of": as_of.isoformat(), "state_file_leads": len(leads), "state_records_reviewable": len(records),
               "state_candidate_entries_with_leads": len({r["id"] for g in leads for r in g["rows"]}),
               "state_records_with_portrait_url": sum(bool(r["portrait_url_lead"]) for r in records),
               "congress_candidate_entries_with_leads": len({g["candidate"]["id"] for g in congress}),
               "photos_automatically_published": 0, "all_us_offices": all_us_offices,
               "limits": "Research leads only. Incomplete historical rosters; executive/judicial biographies still need individual checks. Official publication does not itself grant reuse rights."}
    write(output / "career_inventory.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["inventory", "fetch", "archive", "military"])
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--all-us-offices", action="store_true", help="Include state legislatures and other U.S. candidate offices")
    arguments = parser.parse_args()
    print(military_inventory() if arguments.command == 'military' else inventory(
        fetch=arguments.command == "fetch", archive=arguments.command == "archive",
        as_of=arguments.as_of, all_us_offices=arguments.all_us_offices))
