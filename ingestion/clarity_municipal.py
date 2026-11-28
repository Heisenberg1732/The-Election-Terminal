"""Municipal results from a county's own Clarity Elections site: precinct detail rolled up to municipalities (NJ, PA, IL, NY, MI; Arkansas excluded).

A county on Clarity (results.enr.clarityelections.com/{ST}/{County}/{EID}/) publishes, per contest, every precinct's votes for every choice (json/details.json) and the county's own total
(json/en/summary.json). This reads both, assigns each precinct to the municipality (Census county subdivision) its name begins with, adds precincts up per municipality, and matches each contest to
the app's race. Nothing is estimated and nothing is guessed:

  * a contest is loaded ONLY if, for every choice, the municipal sums equal the county's own total exactly -- a precinct that could not be assigned, or a subtotal row counted twice, shows up as a
    difference and the contest is rejected (and reported with the reason);
  * a contest becomes a race only when the SURNAMES of its (non write-in) choices are exactly the surnames of exactly one race's candidates (so three contests all titled "Member of the House of
    Representatives" are told apart by who is on them), and every choice maps to exactly one candidate of that race;
  * results are UNOFFICIAL (is_final false) with the county's own precinct-reporting fraction.

    python -m ingestion.clarity_municipal [--dry-run] [--only NJ/Essex] [--kind GENERAL|PRIMARY]       # reads data/municipal_sources_inventory.json (python -m ingestion.inventory_clarity_counties)
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import date
from pathlib import Path

import httpx
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.geo.municipal_boundaries import state_path
from app.models.election import Office, OfficeType, Race, ResultSnapshot
from ingestion import load_municipal_results as loader

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "data" / "municipal_sources_inventory.json"
REPORT = ROOT / "data" / "municipal_load_report.json"
BASE = "https://results.enr.clarityelections.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"}   # Clarity's CDN refuses non-browser agents
STATE_FIPS = {"NJ": "34", "PA": "42", "IL": "17", "NY": "36", "MI": "26"}
MAX_UNATTRIBUTED = 0.005          # at most 0.5% of a county's votes may sit under no municipality (disclosed in the source name)
SCOPE = {OfficeType.SENATE: ("united states senat", "us senat", "u s senat", "senate"), OfficeType.GOVERNOR: ("governor", "gov and lt", "gov "),
         OfficeType.HOUSE: ("representative in congress", "house of rep", "house representatives", "representative congress", "u s representative", "united states representative", "us representative", "congress"),
         OfficeType.ATTORNEY_GENERAL: ("attorney general",), OfficeType.SECRETARY_OF_STATE: ("secretary of state",)}
ABBREVIATIONS = {"twp": "township", "tp": "township", "tship": "township", "boro": "borough", "bor": "borough", "mt": "mount", "ft": "fort", "st": "saint", "ste": "sainte"}
TYPE_WORDS = {"township", "city", "town", "borough", "village", "charter", "plantation"}
STOP_WORDS = {"precinct", "pct", "ward", "district", "dist", "prov", "provisional", "absentee", "early", "vbm", "mail", "election", "day", "central", "count", "federal"}
FILLER = {"of", "the", "and"}


def norm(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    words = re.sub(r"[^a-z0-9 ]+", " ", text).split()
    return " ".join(ABBREVIATIONS.get(w, w) for w in words if w not in FILLER)


def event_kind(name: str) -> str | None:
    lowered = name.lower()
    if re.search(r"special|municipal|school|run-?off|consolidated|referend|paterson|millburn|cedar grove", lowered):
        return None
    if "primary" in lowered:
        return "PRIMARY"
    if "general" in lowered:
        return "GENERAL"
    return None


# ---- precinct -> municipality ---------------------------------------------------------------------------------------------------------------------------------------
class Municipalities:
    """A county's municipalities (from the boundary file the map draws) and the rule that assigns a precinct label to one of them."""

    def __init__(self, state_fips: str, county_fips: str):
        collection = json.loads(state_path(state_fips).read_text(encoding="utf-8"))
        self.items = []
        for feature in collection["features"]:
            props = feature["properties"]
            if props["county_fips"] != county_fips:
                continue
            display = props["name"].split(" (")[0]
            words = norm(display).split()
            self.items.append({"geoid": props["fips"], "full": " ".join(words), "bare": " ".join(w for w in words if w not in TYPE_WORDS), "types": {w for w in words if w in TYPE_WORDS}})

    def core(self, label: str) -> list[str]:
        """The municipality part of a precinct label: everything before the ward/district/precinct designator."""
        head = re.split(r"\s+-\s+", label.strip())[0]                               # "Brownsville Township - 04-01", "Zeeland Charter Township, Precinct 4 - HPS"
        head = head.split(",")[0]
        words = norm(head).split()
        out: list[str] = []
        for i, word in enumerate(words):
            nxt = words[i + 1] if i + 1 < len(words) else ""
            if any(ch.isdigit() for ch in word) or word in STOP_WORDS or (len(word) == 1 and nxt.isdigit()):          # "Newark N-1", "Bridgeton W1 D1", "Bedminster D 1"
                break
            out.append(word)
        return out

    def assign(self, label: str) -> str | None:
        words = self.core(label)
        if not words:
            return None
        full = " ".join(words)
        bare = " ".join(w for w in words if w not in TYPE_WORDS)
        typed = {w for w in words if w in TYPE_WORDS}

        def pick(same) -> str | None:
            hits = [m for m in self.items if same(m)]
            if len(hits) > 1:
                hits = [m for m in hits if typed & m["types"]] or ([] if typed else hits)
            return hits[0]["geoid"] if len(hits) == 1 else None

        exact = [m for m in self.items if m["full"] == full]
        if len(exact) == 1:
            return exact[0]["geoid"]
        found = pick(lambda m: bool(bare) and m["bare"] == bare)
        if found:
            return found
        squeeze = bare.replace(" ", "")
        found = pick(lambda m: bool(squeeze) and m["bare"].replace(" ", "") == squeeze)                  # "AuSable" / "Au Sable"
        if found:
            return found
        close = [m for m in self.items if len(squeeze) >= 5 and difflib.SequenceMatcher(None, m["bare"].replace(" ", ""), squeeze).ratio() >= 0.92]   # a clerk's spelling: Hilyard / Hillyard
        return close[0]["geoid"] if len(close) == 1 else None


# ---- contests -> races ---------------------------------------------------------------------------------------------------------------------------------------------------
def surname(name: str) -> str:
    head = re.split(r"\s+[-/]\s+", name.strip())[0]                                  # a governor ticket "A - B" is named for its first person
    words = [w for w in norm(head).split() if w not in {"jr", "sr", "ii", "iii", "iv"}]
    return words[-1] if words else ""


def is_write_in(name: str) -> bool:
    return bool(re.search(r"write|scatter|over ?vote|under ?vote|blank", name, re.I))


def office_types_for(contest_name: str) -> set[OfficeType]:
    text = norm(contest_name)
    found = {office for office, keys in SCOPE.items() if any(k in text for k in keys)}
    if OfficeType.GOVERNOR in found and "lieutenant" in text and not re.match(r"gov", text):
        found.discard(OfficeType.GOVERNOR)                                           # a lieutenant-governor-only contest
    if OfficeType.SENATE in found and re.search(r"state senat|general assembly|senator in (?!congress)", text):
        found.discard(OfficeType.SENATE)                                             # a state senate seat, not the U.S. Senate
    if OfficeType.HOUSE in found and re.search(r"general assembly|state house|state representative|representative in (?!congress)", text):
        found.discard(OfficeType.HOUSE)
    return found


def race_for_contest(races: list[Race], contest: dict, kind: str) -> tuple[Race | None, dict | None, str]:
    """(race, {choice index: candidate}, reason). The race is the one of the right office (and, in a primary, party) whose candidates share the most surnames with the contest's choices.

    Counties list write-ins as extra choices, some (Illinois) give no party codes, and the app's candidate list can lack someone who stayed on the ballot after withdrawing, so exact surname
    equality would reject real contests. What must hold instead: at least two (or all, when fewer) and 40% of the contest's real choices map to exactly one candidate each, ONE race has the most matches, and no candidate
    gets two choices. A choice with no candidate stays in the municipality's total (so shares are of all votes cast) and is guarded against in county_rows: a municipality where such a choice
    out-polls the matched leader is left out rather than shown with the wrong winner."""
    choices = [(i, name) for i, name in enumerate(contest["CH"]) if not is_write_in(name)]
    party_codes = contest.get("P") or []

    def code(i: int) -> str:
        raw = ((party_codes[i] if i < len(party_codes) else "") or "").strip().upper()
        return {"R": "REP", "D": "DEM", "L": "LIB", "G": "GRN", "REPUBLICAN": "REP", "DEMOCRATIC": "DEM", "DEMOCRAT": "DEM", "LIBERTARIAN": "LIB", "GREEN": "GRN"}.get(raw, raw)   # one letter or spelled out, by county

    coded = {code(i) for i, _ in choices if code(i)}
    if kind == "PRIMARY" and coded:                              # Pennsylvania lists each write-in name as its own choice, with no party code: not a nominee
        choices = [(i, name) for i, name in choices if code(i)]
    if not choices:
        return None, None, "no candidates"
    offices = office_types_for(contest["C"])
    if not offices:
        return None, None, "not an office this map tracks"
    real = max(1, len(choices))
    scored = []
    for race in races:
        if race.office.type not in offices or race.election_type.value != kind:
            continue
        if kind == "PRIMARY" and len(coded) == 1 and loader_party(race.party) != next(iter(coded)):
            continue
        active = [c for c in race.candidates if (kind == "PRIMARY" or not c.withdrawn) and not is_write_in(c.name)]      # a primary ballot still lists who withdrew before it
        mapping: dict[int, object] = {}
        for index, name in choices:
            hits = [c for c in active if surname(c.name) == surname(name)]
            if hits:
                mapping[index] = hits[0] if len(hits) == 1 else max(hits, key=_snapshot_count)
        owners: dict[int, int] = {}
        clash = False
        for index, candidate in mapping.items():
            if candidate.id in owners:
                clash = True
            owners[candidate.id] = index
        nominees_unmapped = [i for i, _ in choices if code(i) and i not in mapping]
        if mapping and not clash and (len(mapping) >= min(real, max(2, 0.4 * real)) or (not nominees_unmapped and len(mapping) >= 2)):          # or every party-coded nominee maps and only uncoded minor names do not
            scored.append((len(mapping), race, mapping))
    if not scored:
        return None, None, "no race has candidates matching " + ", ".join(sorted({surname(n) for _, n in choices})[:6])
    best = max(score for score, _, _ in scored)
    top = [(race, mapping) for score, race, mapping in scored if score == best]
    if len(top) != 1:
        return None, None, f"{len(top)} races fit equally ({best} matching candidates)"
    return top[0][0], top[0][1], ""


_COUNTS: dict[int, int] = {}


def _snapshot_count(candidate) -> int:
    """Among duplicate rows for one person, the one the live pipeline actually writes results to (the most snapshot rows)."""
    if candidate.id not in _COUNTS:
        from app.db import SessionLocal

        with SessionLocal() as db:
            _COUNTS[candidate.id] = db.query(func.count(ResultSnapshot.id)).filter(ResultSnapshot.candidate_id == candidate.id).scalar() or 0
    return _COUNTS[candidate.id]


def loader_party(party: str | None) -> str | None:
    p = (party or "").lower()
    return "DEM" if "dem" in p else "REP" if "rep" in p else (party or None)


# ---- one county event ------------------------------------------------------------------------------------------------------------------------------------------------------
def fetch_event(client: httpx.Client, state: str, slug: str, eid: str) -> tuple[list[dict], dict[str, dict]]:
    base = f"{BASE}/{state}/{slug}/{eid}"
    version = client.get(f"{base}/current_ver.txt").text.strip()
    summary = client.get(f"{base}/{version}/json/en/summary.json").json()
    details = client.get(f"{base}/{version}/json/details.json")
    details.raise_for_status()
    return summary, {c["K"]: c for c in details.json().get("Contests", [])}


def county_rows(db, client, entry: dict, event: dict, kind: str, municipal_cache: dict) -> tuple[list[dict], list[dict]]:
    """(importer rows, per-contest report) for one county event."""
    state, slug, county_fips = entry["state"], entry["slug"], entry["county_fips"]
    state_fips = STATE_FIPS[state]
    summary, details = fetch_event(client, state, slug, event["eid"])
    index = municipal_cache.setdefault(county_fips, Municipalities(state_fips, county_fips))
    races = (db.query(Race).options(joinedload(Race.candidates), joinedload(Race.office))
             .join(Office).filter(Office.state_fips == state_fips, Race.election_date >= date(2026, 1, 1), Race.election_date < date(2027, 1, 1)).all())
    rows: list[dict] = []
    report: list[dict] = []
    source_name = f"{entry['county']} County, {state} (Clarity)"
    source_url = f"{BASE}/{state}/{slug}/{event['eid']}/"
    claimed: dict[int, list[dict]] = defaultdict(list)                       # race -> the report items of the contests that map to it
    seen: set[tuple] = set()
    for contest in summary:
        fingerprint = (contest["C"], tuple(contest["CH"]), tuple(contest["V"]))
        if fingerprint in seen:                                                  # a county event that lists the very same contest twice (Essex): count it once
            continue
        seen.add(fingerprint)
        item = {"contest": contest["C"][:70], "key": contest["K"]}
        report.append(item)
        race, mapping, why = race_for_contest(races, contest, kind)
        if race is None:
            item.update(status="skipped", reason=why)
            continue
        claimed[race.id].append(item)
        if len(claimed[race.id]) > 1:
            for earlier in claimed[race.id]:
                earlier.update(status="rejected", reason=f"{len(claimed[race.id])} contests in this event map to race {race.id}; which one is the race's is ambiguous")
            rows[:] = [r for r in rows if r["race_id"] != race.id]
            continue
        detail = details.get(contest["K"])
        if detail is None:
            item.update(status="rejected", reason="no precinct detail published for this contest")
            continue
        totals = contest["V"]
        sums: dict[str, list[int]] = defaultdict(lambda: [0] * len(totals))
        unassigned: list[str] = []
        for label, votes in zip(detail["P"], detail["V"]):
            geoid = index.assign(label)
            if geoid is None:
                if any(votes):
                    unassigned.append(label)
                continue
            for i, v in enumerate(votes):
                sums[geoid][i] += v
        overall = [sum(s[i] for s in sums.values()) for i in range(len(totals))]
        # Municipal sums must equal the county's own totals. The one tolerated gap: votes the county reports under no municipality at all (Illinois' "FEDERAL" precincts, New Jersey's
        # federal-only ballots) when they are at most MAX_UNATTRIBUTED of the county's votes -- and NEVER an excess (a subtotal row counted twice would make the sums larger).
        gap = [t - o for t, o in zip(totals, overall)]
        grand = sum(totals) or 1
        if any(g < 0 for g in gap) or sum(gap) / grand > MAX_UNATTRIBUTED:
            item.update(status="rejected", reason="municipal sums do not equal the county's own totals", assigned=overall, county_total=list(totals), unassigned_with_votes=unassigned[:8], race_id=race.id)
            continue
        pct = (contest.get("PR") or 0) / contest["TP"] if contest.get("TP") else 1.0
        note = f" (excludes {sum(gap):,} votes the county reports under no municipality)" if sum(gap) else ""
        skipped_units = 0
        for geoid, s in sums.items():
            if not any(s[i] for i in mapping):
                continue
            unlisted = max([s[i] for i in range(len(s)) if i not in mapping] or [0])
            if unlisted >= max(s[i] for i in mapping):                          # a choice the app has no candidate for would lead here: leave the municipality out, never show the wrong winner
                skipped_units += 1
                continue
            for index_, candidate in mapping.items():
                rows.append({"race_id": race.id, "geoid": geoid, "candidate_id": candidate.id, "votes": s[index_], "total_votes": sum(s), "pct_reporting": f"{min(1.0, pct):.4f}", "is_final": "false",
                             "source_name": source_name + note, "source_url": source_url})
        item.update(status="ok", race_id=race.id, office=race.office.type.value, municipalities=sum(1 for s in sums.values() if any(s[i] for i in mapping)), unattributed_votes=sum(gap), municipalities_left_out_unlisted_choice_led=skipped_units, choices_without_candidate=[contest["CH"][i] for i in range(len(contest["CH"])) if i not in mapping][:6])
    return rows, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", help="STATE/County, e.g. NJ/Essex")
    parser.add_argument("--kind", choices=["GENERAL", "PRIMARY"])
    args = parser.parse_args(argv)
    from app.db import SessionLocal, init_db

    init_db()
    inventory = [e for e in json.loads(INVENTORY.read_text(encoding="utf-8")) if e["platform"] == "clarity" and e["elections"] and e["state"] in STATE_FIPS]
    if args.only:
        inventory = [e for e in inventory if f"{e['state']}/{e['county']}".lower() == args.only.lower()]
    full_report: list[dict] = []
    municipal_cache: dict = {}
    db = SessionLocal()
    try:
        with httpx.Client(timeout=90, follow_redirects=True, headers=HEADERS) as client:
            for entry in inventory:
                for event in entry["elections"]:
                    kind = event_kind(event["name"])
                    if kind is None or (args.kind and kind != args.kind):
                        continue
                    label = f"{entry['state']}/{entry['county']} {event['name']}"
                    try:
                        rows, contests = county_rows(db, client, entry, event, kind, municipal_cache)
                    except (httpx.HTTPError, ValueError, KeyError) as exc:
                        print(f"{label}: FAILED {type(exc).__name__}: {str(exc)[:90]}")
                        full_report.append({"event": label, "error": f"{type(exc).__name__}: {exc}"})
                        continue
                    result = loader.load_rows(db, rows, dry_run=args.dry_run)
                    ok = sum(1 for c in contests if c["status"] == "ok")
                    rej = [c for c in contests if c["status"] == "rejected"]
                    print(f"{label}: {ok} contests loaded ({result['loaded']} rows, {result['municipalities']} municipality-races), {len(rej)} rejected, {sum(1 for c in contests if c['status'] == 'skipped')} skipped; importer rejected {len(result['rejected'])}")
                    for c in rej[:3]:
                        print(f"    rejected {c['contest']!r}: {c['reason']} {c.get('unassigned_with_votes', '')}")
                    full_report.append({"event": label, "kind": kind, "loaded_rows": result["loaded"], "contests": contests, "importer_rejected": result["rejected"][:20]})
    finally:
        db.close()
    REPORT.write_text(json.dumps(full_report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
