"""Photos for U.S. candidates that have none (or only a hotlinked/placeholder one), published through the same verified portrait pipeline as the world elections.

A candidate's photo is the transparent 512x256 cutout in app/static/images/portraits/<QID>.png, made from a freely licensed Wikimedia Commons file, with the licence/author recorded in
ingestion/portrait_manifest.json (so it reaches the credits list). Nothing is hotlinked and nothing is guessed.

Identity is NEVER a name match alone (two U.S. portraits were once the wrong person: scripts/US_PORTRAIT_IDENTITY_CORRECTIONS.md). A Wikidata item is accepted for a candidate only when ALL hold:
  * it is a living human whose country of citizenship is the United States, and a politician (a position held, a party, or a political occupation/description);
  * its label carries the candidate's surname and a compatible first name (equal, a nickname such as Jack/John, or the same initial);
  * for a Democrat or Republican, its party membership (P102) is that party;
  * STATE EVIDENCE: the candidate's state appears in the item's description or in the labels of the offices it held / its residence / its birthplace;
  * it has a Commons portrait that passes the licence and resolution gates (portrait_sources), and exactly ONE item passes all of the above.
Anything else is written to data/us_portrait_backfill_report.json with the reason and keeps the "no photo" silhouette.

  python -m ingestion.us_portrait_backfill list [--state RI]
  python -m ingestion.us_portrait_backfill run [--state RI] [--limit N] [--dry-run]       # resumable: decisions are kept in the report
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from ingestion import portrait_manifest, portrait_sources, portrait_tool
from ingestion.portrait_discover_missing import _claims, _ids, _labels

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "election.db"
REPORT = ROOT / "data" / "us_portrait_backfill_report.json"
PUBLICATION = ROOT / "data" / "us_portrait_publication.json"
OFFICE_ORDER = ("SENATE", "SENATE_SPECIAL", "GOVERNOR", "HOUSE", "HOUSE_SPECIAL", "ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "LIEUTENANT_GOVERNOR", "OTHER_STATEWIDE")
SKIP_NAME = re.compile(r"write-?in|scattering|none of the above|^total|^yes$|^no$|generic", re.I)
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
NICKNAMES = {
    "jack": {"john"}, "john": {"jack", "johnny"}, "bill": {"william"}, "billy": {"william"}, "will": {"william"}, "william": {"bill", "billy", "will"}, "bob": {"robert"}, "bobby": {"robert"},
    "rob": {"robert"}, "robert": {"bob", "bobby", "rob"}, "dick": {"richard"}, "rick": {"richard", "frederick"}, "richard": {"dick", "rick"}, "jim": {"james"}, "jimmy": {"james"},
    "james": {"jim", "jimmy"}, "mike": {"michael"}, "michael": {"mike"}, "dan": {"daniel"}, "danny": {"daniel"}, "daniel": {"dan", "danny"}, "tom": {"thomas"}, "thomas": {"tom", "tommy"},
    "ted": {"edward", "theodore"}, "ed": {"edward"}, "edward": {"ed", "ted"}, "chuck": {"charles"}, "charles": {"chuck", "charlie"}, "charlie": {"charles"}, "steve": {"steven", "stephen"},
    "steven": {"steve"}, "stephen": {"steve"}, "joe": {"joseph"}, "joseph": {"joe"}, "tony": {"anthony"}, "anthony": {"tony"}, "ken": {"kenneth"}, "kenneth": {"ken"}, "matt": {"matthew"},
    "matthew": {"matt"}, "nick": {"nicholas"}, "nicholas": {"nick"}, "pat": {"patrick", "patricia"}, "patrick": {"pat"}, "gabe": {"gabriel"}, "gabriel": {"gabe"}, "mitch": {"mitchell"},
    "greg": {"gregory"}, "gregory": {"greg"}, "andy": {"andrew"}, "andrew": {"andy"}, "ben": {"benjamin"}, "benjamin": {"ben"}, "sam": {"samuel"}, "samuel": {"sam"}, "tim": {"timothy"},
    "timothy": {"tim"}, "jeff": {"jeffrey"}, "jeffrey": {"jeff"}, "liz": {"elizabeth"}, "beth": {"elizabeth"}, "elizabeth": {"liz", "beth", "betty"}, "kathy": {"katherine", "kathleen"},
    "kate": {"katherine", "catherine"}, "katie": {"katherine"}, "sue": {"susan"}, "susan": {"sue"}, "jen": {"jennifer"}, "jennifer": {"jen", "jenny"}, "becky": {"rebecca"}, "debbie": {"deborah"},
    "don": {"donald"}, "donald": {"don"}, "ron": {"ronald"}, "ronald": {"ron"}, "larry": {"lawrence"}, "lawrence": {"larry"}, "jerry": {"gerald", "jerome"}, "walt": {"walter"}, "fred": {"frederick"},
    "frank": {"francis"}, "francis": {"frank"}, "hank": {"henry"}, "henry": {"hank"}, "dave": {"david"}, "david": {"dave"}, "phil": {"philip", "phillip"}, "doug": {"douglas"}, "douglas": {"doug"},
}
STATE_NAMES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
               "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
               "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
               "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
               "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
               "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
               "GU": "Guam", "VI": "Virgin Islands", "MP": "Northern Mariana Islands", "PR": "Puerto Rico", "AS": "American Samoa"}      # the territories that elect governors (ingestion/load_territory_governors.py)


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in text if not unicodedata.combining(ch)).lower()


def clean_name(name: str) -> str:
    """The ballot name without a party tag ("John F. Reed (DEM)") and without a trailing suffix."""
    name = re.sub(r"\s*\([^)]*\)\s*$", "", name or "").strip()
    return re.sub(r",?\s+(jr|sr|ii|iii|iv)\.?$", "", name, flags=re.I).strip()


def tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z]+", fold(name)) if t and t not in SUFFIXES]


def party_family(party: str | None) -> str:
    p = (party or "").lower()
    return "DEM" if "dem" in p else "REP" if "rep" in p else "OTHER"


def first_compatible(a: str, b: str) -> bool:
    if a == b or (len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a))):
        return True
    return b in NICKNAMES.get(a, set()) or a in NICKNAMES.get(b, set())


def label_matches(label: str, variants: list[str]) -> bool:
    lt = tokens(label)
    if len(lt) < 2:
        return False
    for variant in variants:
        vt = tokens(variant)
        if len(vt) < 2:
            continue
        if vt[-1] != lt[-1]:
            continue
        if first_compatible(vt[0], lt[0]) or (len(vt[0]) == 1 and vt[0] == lt[0][:1]) or (len(lt[0]) == 1 and lt[0] == vt[0][:1]):
            return True
    return False


# ---- targets -------------------------------------------------------------------------------------------------------------------------------------------------------------
def needs_photo(url: str | None) -> bool:
    return not url or url.startswith("http") or url.endswith(".svg")


def load_targets(state: str | None = None) -> list[dict]:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    marks = ",".join("?" * len(OFFICE_ORDER))
    rows = db.execute(
        f"""select cd.id, cd.name, cd.party, cd.incumbent, cd.withdrawn, cd.photo_url, r.id, r.election_type, r.election_date, o.type, s.abbr
            from candidates cd join races r on r.id=cd.race_id join offices o on o.id=r.office_id join states s on s.fips=o.state_fips
            where r.election_date >= '2026-01-01' and o.type in ({marks})""", OFFICE_ORDER).fetchall()
    db.close()
    by_race: dict[int, list[dict]] = {}
    for cid, name, party, inc, wd, url, rid, etype, edate, otype, st in rows:
        by_race.setdefault(rid, []).append(dict(id=cid, name=name, party=party, incumbent=bool(inc), withdrawn=bool(wd), photo=url, race=rid, etype=etype, office=otype, state=st))
    groups: dict[tuple, dict] = {}
    for rid, members in by_race.items():
        for c in members:
            if c["withdrawn"] or SKIP_NAME.search(c["name"]) or not needs_photo(c["photo"]):
                continue
            if state and c["state"] != state:
                continue
            twins = [t["name"] for t in members if t is not c and t["withdrawn"] and tokens(t["name"])[-1:] == tokens(c["name"])[-1:] and party_family(t["party"]) == party_family(c["party"])]
            key = (c["state"], tokens(c["name"])[-1] if tokens(c["name"]) else "", party_family(c["party"]), tokens(c["name"])[0] if tokens(c["name"]) else "")
            g = groups.setdefault(key, dict(key="|".join(map(str, key)), state=c["state"], party=c["party"], family=party_family(c["party"]), names=set(), rows=[], incumbent=False, offices=set(), general=False))
            g["names"].add(clean_name(c["name"]))
            g["names"].update(clean_name(t) for t in twins)
            g["rows"].append(c["id"])
            g["incumbent"] = g["incumbent"] or c["incumbent"]
            g["offices"].add(c["office"])
            g["general"] = g["general"] or c["etype"] == "GENERAL"
    out = []
    for g in groups.values():
        g["names"] = sorted(g["names"], key=len, reverse=True)
        g["display"] = g["names"][0]
        out.append(g)
    out.sort(key=lambda g: (not g["general"], min(OFFICE_ORDER.index(o) for o in g["offices"]), g["family"] == "OTHER", g["state"], g["display"]))
    return out


# ---- identity ------------------------------------------------------------------------------------------------------------------------------------------------------------
def identify(person: dict) -> tuple[str | None, str]:
    """(qid, evidence) when ONE Wikidata item satisfies every identity condition, else (None, reason)."""
    state_name = STATE_NAMES.get(person["state"], "")
    leads: dict[str, dict] = {}
    queries: list[str] = []
    for name in person["names"][:3]:
        parts = tokens(name)
        for query in (name, f"{parts[0]} {parts[-1]}" if len(parts) > 2 else None):          # Wikidata's search does not match "Gregg M. Amore" to the label "Gregg Amore": also try first + last
            if query and query not in queries:
                queries.append(query)
    for query in queries[:4]:
        for hit in portrait_sources.search_people(query, limit=8):
            leads.setdefault(hit["qid"], hit)
    named = [h for h in leads.values() if label_matches(h["label"] or "", person["names"])]
    if not named:
        return None, "no Wikidata item whose label matches this name"
    ents = _claims([h["qid"] for h in named][:10])
    related: list[str] = []
    for q in [h["qid"] for h in named]:
        e = ents.get(q, {})
        related += _ids(e, "P27") + _ids(e, "P102") + _ids(e, "P39") + _ids(e, "P551") + _ids(e, "P19") + _ids(e, "P937")
        for claim in e.get("claims", {}).get("P39", []):
            for prop in ("P768", "P1001", "P2937"):
                for snak in (claim.get("qualifiers") or {}).get(prop, []):
                    value = (snak.get("datavalue") or {}).get("value")
                    if isinstance(value, dict) and value.get("id"):
                        related.append(value["id"])
    labels = _labels(related)
    passing = []
    for hit in named:
        q = hit["qid"]
        e = ents.get(q, {})
        claims = e.get("claims", {})
        if "Q5" not in _ids(e, "P31") or claims.get("P570") or "Q30" not in _ids(e, "P27") or not claims.get("P18"):
            continue
        description = (e.get("descriptions", {}).get("en", {}).get("value", "") or "")
        political = bool(_ids(e, "P102") or _ids(e, "P39") or "Q82955" in _ids(e, "P106") or re.search(r"politic|senator|representative|governor|mayor|legislator|attorney general|secretary of state|candidate", description, re.I))
        if not political:
            continue
        party_labels = [fold(labels.get(p, "")) for p in _ids(e, "P102")]
        if person["family"] == "DEM" and not any("democratic" in p for p in party_labels):
            continue
        if person["family"] == "REP" and not any("republican" in p for p in party_labels):
            continue
        state_pool = [description] + [labels.get(i, "") for i in _ids(e, "P39") + _ids(e, "P551") + _ids(e, "P19") + _ids(e, "P937")]
        for claim in claims.get("P39", []):
            for prop in ("P768", "P1001", "P2937"):
                for snak in (claim.get("qualifiers") or {}).get(prop, []):
                    value = (snak.get("datavalue") or {}).get("value")
                    if isinstance(value, dict) and value.get("id"):
                        state_pool.append(labels.get(value["id"], ""))
        state_hit = next((t for t in state_pool if state_name and re.search(rf"\b{re.escape(state_name)}\b", t, re.I)), None)
        if not state_hit:
            continue
        passing.append((q, description, state_hit, [labels.get(p, "") for p in _ids(e, "P102")]))
    if not passing:
        return None, "no item passes identity: living U.S. politician, party match, state evidence and a Commons portrait"
    if len(passing) > 1:
        return None, "ambiguous: several items pass identity (" + ", ".join(p[0] for p in passing) + ")"
    q, description, state_hit, parties = passing[0]
    return q, f"Wikidata {q} ({description}): living human, U.S. citizen, politician; label matches {person['names'][0]!r}; party {', '.join(parties) or 'n/a'}; state evidence {state_name!r} in {state_hit[:90]!r}"


# ---- publication -----------------------------------------------------------------------------------------------------------------------------------------------------------
def set_photo(rows: list[int], url: str) -> list[tuple[int, str | None]]:
    db = sqlite3.connect(DB_PATH, timeout=60)
    try:
        from app.services.us_portrait_policy import sqlite_public_photo
        if any(sqlite_public_photo(db, cid, url) != url for cid in rows):
            raise ValueError("A reviewed public-use indoor portrait is required for this U.S. race")
        old = [(cid, db.execute("select photo_url from candidates where id=?", (cid,)).fetchone()[0]) for cid in rows]
        db.executemany("update candidates set photo_url=? where id=?", [(url, cid) for cid in rows])
        db.commit()
    finally:
        db.close()
    return old


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def lower_priority() -> None:
    """A long batch of background removal must never slow the live server on the same machine (Windows: BELOW_NORMAL_PRIORITY_CLASS)."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)


def run(state: str | None, limit: int | None, dry_run: bool) -> None:
    lower_priority()
    report = load_json(REPORT, {})
    publication = load_json(PUBLICATION, [])
    todo = [g for g in load_targets(state) if g["key"] not in report]
    if limit:
        todo = todo[:limit]
    print(f"{len(todo)} people to process", flush=True)
    segmenter = None
    for n, person in enumerate(todo, 1):
        entry = {"name": person["display"], "state": person["state"], "party": person["party"], "rows": person["rows"], "offices": sorted(person["offices"]), "at": datetime.now(timezone.utc).isoformat()}
        try:
            qid, evidence = identify(person)
            if not qid:
                entry.update(status="unavailable", reason=evidence)
            else:
                existing = portrait_manifest.load()["people"].get(qid, {})
                reuse = existing.get("canonical") if (portrait_manifest.load()["assets"].get(existing.get("canonical") or "", {}).get("status") in portrait_manifest.APPROVED_STATUSES) else None
                if reuse and portrait_manifest.is_verified_studio_photo(reuse):
                    done = {"path": reuse, "source": (existing.get("source") or {}).get("file_page"), "license": (existing.get("rights") or {}).get("license"), "notes": ["reused the already published portrait"]}
                else:
                    raise ValueError("Verified indoor studio portrait review required; use ingestion.us_studio_portraits. An unreviewed P18/event photograph must not be published automatically.")
                entry.update(status="dry_run" if dry_run else "published", qid=qid, source=done["source"], license=done.get("license"), notes=done.get("notes"), evidence=evidence)
                if not dry_run:
                    url = done["path"]
                    old = set_photo(person["rows"], url)
                    publication.append({"qid": qid, "name": person["display"], "state": person["state"], "url": url, "candidates": [{"id": cid, "old": o} for cid, o in old], "at": entry["at"]})
        except Exception as exc:                                              # one person never stops the batch; the reason is kept
            entry.update(status="unavailable", reason=f"{type(exc).__name__}: {str(exc)[:200]}")
        if not dry_run or entry["status"] != "dry_run":
            report[person["key"]] = entry
        if n % 5 == 0 or n == len(todo):
            REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
            PUBLICATION.write_text(json.dumps(publication, ensure_ascii=False, indent=1), encoding="utf-8")
            pub = sum(1 for e in report.values() if e["status"] == "published")
            print(f"{n}/{len(todo)}  published so far {pub}, unavailable {sum(1 for e in report.values() if e['status'] == 'unavailable')}", flush=True)
    if not dry_run:
        portrait_tool.write_credits()


def revert(qid: str, reason: str) -> int:
    """Withdraws a published portrait found defective on review and puts every candidate row back to the photo_url it had before (recorded in the publication file)."""
    publication = load_json(PUBLICATION, [])
    kept, restored = [], 0
    db = sqlite3.connect(DB_PATH, timeout=60)
    try:
        for record in publication:
            if record.get("qid") == qid:
                for row in record["candidates"]:
                    from app.services.us_portrait_policy import sqlite_public_photo
                    restored_photo = sqlite_public_photo(db, row["id"], row["old"])
                    db.execute("update candidates set photo_url=? where id=?", (restored_photo, row["id"]))
                    restored += 1
            else:
                kept.append(record)
        db.commit()
    finally:
        db.close()
    try:
        portrait_tool.unpublish_person(qid, reason)
    except ValueError:
        pass                                                                    # already withdrawn
    report = load_json(REPORT, {})
    for entry in report.values():
        if entry.get("qid") == qid:
            entry.update(status="unavailable", reason=f"withdrawn after review: {reason}")
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    PUBLICATION.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
    return restored


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    rv = sub.add_parser("revert")
    rv.add_argument("--qid", required=True)
    rv.add_argument("--reason", required=True)
    for name in ("list", "run"):
        p = sub.add_parser(name)
        p.add_argument("--state")
        if name == "run":
            p.add_argument("--limit", type=int)
            p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.cmd == "revert":
        print(revert(args.qid, args.reason), "candidate row(s) restored")
        return 0
    if args.cmd == "list":
        targets = load_targets(args.state)
        print(len(targets), "people without a usable photo")
        for g in targets[:300]:
            print(f"{g['state']} {','.join(sorted(g['offices'])):<28} {g['display']}  [{g['party']}] rows={len(g['rows'])}")
    else:
        run(args.state, args.limit, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
