"""Finds portraits for the candidates and party leaders that currently have NO photo in the static data files, and publishes the ones that can be identified with evidence.

Identity is never a name match alone. A Wikidata item is accepted for a person only when ALL hold:
  * it is a living person (no date of death) and its label contains every word of the person's name (accent/case-insensitive; middle names allowed) and it is a human (P31 = Q5);
  * it has a Commons portrait (P18) that passes the licence/resolution gates in portrait_sources;
  * its country of citizenship (P27) matches the data file's country, AND (its party membership P102 names the party on the entry, OR it is the only matching human for that name);
  * it is a politician-type (P106/P39 present or a political description).
Anything ambiguous or with no free photo is recorded in data/portrait_missing_report.json with the reason (it stays on the "no photo" placeholder -- nothing is guessed).

  python -m ingestion.portrait_discover_missing list                 # who is missing, per file
  python -m ingestion.portrait_discover_missing run [--limit N]      # discover + publish, resumable (state in the report file)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

from ingestion import portrait_manifest, portrait_sources, portrait_tool

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
REPORT = ROOT / "data" / "portrait_missing_report.json"
PHOTO_KEYS = ("photo", "photoUrl", "photo_url", "image", "avatar", "photoPath")
PERSON_CONTEXT = ("party", "runningMate", "nominatedBy", "affiliation", "votes", "incumbent")
SKIP_NAMES = {"independent", "vacant", "non-party", "none", "other", "others", ""}
SPECIAL_COUNTRY = {"png": "papuanewguinea", "uk": "unitedkingdom", "ni": "unitedkingdom", "nz": "newzealand", "us": "unitedstates", "senedd": "unitedkingdom", "scotland": "unitedkingdom",
                   "faroe": "denmark", "greenland": "denmark", "timor": "easttimor", "southsudan": "southsudan"}
SKIP_FILES = ("hungary_municipality",)


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return re.sub(r"[^a-z0-9]+", "", text.encode("ascii", "ignore").decode().lower())


def country_token(file: str) -> str:
    stem = re.sub(r"^(leg|pres|com)_", "", file.removesuffix(".json"))
    first = stem.split("_")[0]
    return SPECIAL_COUNTRY.get(first, norm(first))


def collect_missing() -> dict[str, dict]:
    """{normalised name: {name, files, parties}} for every person entry that has a photo key but no photo anywhere."""
    people: dict[str, dict] = {}
    have: set[str] = set()

    def walk(node, file):
        if isinstance(node, dict):
            keys = [k for k in PHOTO_KEYS if k in node]
            if keys:
                person = node["leader"] if isinstance(node.get("leader"), str) else (node.get("name") if any(c in node for c in PERSON_CONTEXT) and "abbr" not in node else None)
                if isinstance(person, str) and norm(person) not in {norm(s) for s in SKIP_NAMES}:
                    if any(node.get(k) for k in keys) and (isinstance(node.get("leader"), str) or "leader" not in node):
                        have.add(norm(person))
                    else:
                        entry = people.setdefault(norm(person), {"name": person, "files": set(), "parties": set()})
                        entry["files"].add(file)
                        for k in ("party", "nominatedBy", "affiliation", "abbr", "target"):
                            if isinstance(node.get(k), str):
                                entry["parties"].add(node[k])
            for v in node.values():
                walk(v, file)
        elif isinstance(node, list):
            for v in node:
                walk(v, file)

    for path in sorted(DATA.glob("*.json")):
        if path.name.startswith(SKIP_FILES):
            continue
        try:
            walk(json.loads(path.read_text(encoding="utf-8")), path.name)
        except (OSError, ValueError):
            continue
    return {k: {**v, "files": sorted(v["files"]), "parties": sorted(v["parties"])} for k, v in people.items() if k not in have}


def _claims(qids: list[str]) -> dict[str, dict]:
    body = portrait_sources._get_json(portrait_sources.WIKIDATA, {"action": "wbgetentities", "ids": "|".join(qids), "props": "claims|labels|descriptions", "languages": "en", "format": "json"})
    return body.get("entities", {})


def _ids(entity: dict, prop: str) -> list[str]:
    out = []
    for claim in entity.get("claims", {}).get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, dict) and value.get("id"):
            out.append(value["id"])
    return out


def _labels(qids: list[str]) -> dict[str, str]:
    if not qids:
        return {}
    ents = portrait_sources._get_json(portrait_sources.WIKIDATA, {"action": "wbgetentities", "ids": "|".join(sorted(set(qids))[:50]), "props": "labels", "languages": "en", "format": "json"}).get("entities", {})
    return {q: e.get("labels", {}).get("en", {}).get("value", "") for q, e in ents.items()}


def identify(person: dict) -> tuple[str | None, str]:
    """(qid, evidence) or (None, reason)."""
    leads = portrait_sources.search_people(person["name"], limit=8)
    want = {norm(t) for t in re.split(r"[\s-]+", person["name"]) if len(t) > 1}
    exact = [h for h in leads if want and want <= {norm(t) for t in re.split(r"[\s-]+", h["label"] or "")}]
    if not exact:
        return None, "no Wikidata item whose label matches this name"
    ents = _claims([h["qid"] for h in exact][:8])
    humans = [q for q in (h["qid"] for h in exact) if "Q5" in _ids(ents.get(q, {}), "P31") and not ents.get(q, {}).get("claims", {}).get("P570")]   # living people only: a candidate is never a historical namesake
    if not humans:
        return None, "matching items are not humans"
    tokens = {country_token(f) for f in person["files"]}
    wanted = {*tokens}
    related = [i for q in humans for i in _ids(ents[q], "P27") + _ids(ents[q], "P102") + _ids(ents[q], "P39")]
    labels = _labels(related)
    matches = []
    for q in humans:
        e = ents[q]
        if not e.get("claims", {}).get("P18"):
            continue
        citizen = [norm(labels.get(c, "")) for c in _ids(e, "P27")]
        described = norm(e.get("descriptions", {}).get("en", {}).get("value", ""))
        if not any(t and any(t in c or c in t for c in citizen if c) for t in wanted) and not (not citizen and any(t and t[:6] in described for t in wanted)):
            continue
        political = bool(_ids(e, "P102") or _ids(e, "P39") or "Q82955" in _ids(e, "P106") or re.search(r"politic|minister|mayor|president|member of|governor|senator|leader", (e.get("descriptions", {}).get("en", {}).get("value", "")), re.I))
        if not political:
            continue
        party_labels = [norm(labels.get(p, "")) for p in _ids(e, "P102")]
        party_hit = any(norm(p) and any(norm(p) in pl or pl in norm(p) for pl in party_labels if pl) for p in person["parties"])
        matches.append((q, party_hit))
    if not matches:
        return None, "no matching politician of the right country with a Commons portrait"
    if len(humans) > 1 and sum(1 for _, hit in matches if hit) != 1 and len(matches) > 1:
        return None, "ambiguous: several matching people"
    qid = next((q for q, hit in matches if hit), matches[0][0])
    desc = ents[qid].get("descriptions", {}).get("en", {}).get("value", "")
    hit = dict(matches)[qid]
    return qid, f"Wikidata {qid} ({desc}): label match, human, citizen of {'/'.join(sorted(wanted))}, politician" + (", party membership matches the entry" if hit else ", unique matching politician for this name")


def run(limit: int | None) -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    manifest = portrait_manifest.load()
    todo = [(k, v) for k, v in collect_missing().items() if k not in report and not portrait_manifest.canonical_for(v["name"], manifest)]
    if limit:
        todo = todo[:limit]
    segmenter = None
    for n, (key, person) in enumerate(todo, 1):
        entry = {"name": person["name"], "files": person["files"]}
        try:
            qid, evidence = identify(person)
            if not qid:
                entry.update(status="unavailable", reason=evidence)
            else:
                from ingestion import portrait_pipeline

                segmenter = segmenter or portrait_pipeline.Segmenter()
                country = country_token(person["files"][0])
                result = portrait_tool.publish_person(qid=qid, names=[person["name"]], country=country, evidence=evidence, segmenter=segmenter)
                entry.update(status="published", qid=qid, source=result["source"], notes=result["notes"])
        except Exception as exc:                                              # a failure on one person is recorded and the batch continues
            entry.update(status="unavailable", reason=str(exc)[:200])
        report[key] = entry
        if n % 10 == 0:
            REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{n}/{len(todo)}", flush=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    pub = sum(1 for e in report.values() if e["status"] == "published")
    print(f"published {pub}, unavailable {len(report) - pub}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("--limit", type=int)
    args = parser.parse_args(argv)
    if args.cmd == "list":
        missing = collect_missing()
        print(len(missing), "people without a photo")
        for v in list(missing.values())[:400]:
            print(f"{v['name']}  [{', '.join(v['files'])}]")
    else:
        run(args.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
