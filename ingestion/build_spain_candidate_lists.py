"""Every Congress candidate list for 29 November 2026, in ballot order, from the official proclamation (BOE-A-2026-23103, "Candidaturas proclamadas", 3 November 2026).

Spain's Congress lists are closed: a list that wins N seats in a province elects its first N candidates. So the lists, with each province's seats per list from the results feed, name the winners.
Each list is matched, province by province, to the feed's row for that list (by the initials the proclamation and the feed both print), so the page never has to guess which list a row is.
Substitutes ("Suplentes") are not candidates for a seat and are left out. Nothing is written unless every list holding a seat in the results is matched.

Usage: python -m ingestion.build_spain_candidate_lists [results.json]   (default: the app's own Spain results file)
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import requests

from ingestion.atomic_write import atomic_write_json

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"
OUT = DATA / "spain_candidate_lists.json"
SOURCE = "https://www.boe.es/diario_boe/xml.php?id=BOE-A-2026-23103"
HEADERS = {"User-Agent": "TheElectionTerminal/1.0 (public election results)"}
# The proclamation names some provinces differently from the boundary file the results are keyed to.
PROVINCES = {"alava": "arabaalava", "baleares": "illesbalears", "illesbalears": "illesbalears", "vizcaya": "bizkaia", "guipuzcoa": "gipuzkoa", "alicante": "alacantalicante",
             "castellon": "castellocastellon", "valencia": "valenciavalencia", "lacoruna": "acoruna", "coruna": "acoruna", "orense": "ourense", "gerona": "girona", "lerida": "lleida",
             "larioja": "larioja", "rioja": "larioja"}


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if c.isalnum())


def split_heading(text: str) -> tuple[str, str]:
    """"3. SENADO DE PROGRESO (SDP (PSOE-IU-MS))" -> ("SENADO DE PROGRESO", "SDP (PSOE-IU-MS)"): the last bracketed group, however it nests."""
    text = re.sub(r"^\d+\.\s*", "", " ".join(text.split())).rstrip(".")
    if not text.endswith(")"):
        return text, text
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(text[index], 0)
        if depth == 0:
            return text[:index].strip(), text[index + 1:-1].strip()
    return text, text


def parse(xml: bytes) -> dict[str, list[dict]]:
    """{province heading: [{"name", "siglas", "candidates"}]} for the Congress lists."""
    text = ET.fromstring(xml).find("texto")
    result: dict[str, list[dict]] = {}
    province, congress, current = None, False, None
    for paragraph in text.iter("p"):
        style = paragraph.get("class")
        content = " ".join("".join(paragraph.itertext()).split())
        if style == "centro_negrita" and content.upper().startswith("JUNTA ELECTORAL"):
            province = re.sub(r"^JUNTA ELECTORAL (PROVINCIAL )?(DE ZONA )?(DE )?", "", content.upper()).strip()
            congress, current = False, None
        elif style == "centro_cursiva":
            congress, current = "CONGRESO" in content.upper(), None
        elif congress and province and style == "centro_redonda" and re.match(r"^\d+\.", content):
            name, siglas = split_heading(content)
            current = {"name": name, "siglas": siglas, "candidates": [], "open": True}
            result.setdefault(province, []).append(current)
        elif current and content.lower().startswith("suplente"):
            current["open"] = False
        elif current and current["open"]:
            found = re.match(r"^(\d+)\.\s*(.+)$", content)
            if found and int(found.group(1)) == len(current["candidates"]) + 1:
                person = re.sub(r"\s*\([^()]*(\([^()]*\))?[^()]*\)\s*\.?$", "", found.group(2)).strip(" .")
                current["candidates"].append(person)
    return {p: [{k: v for k, v in entry.items() if k != "open"} for entry in entries] for p, entries in result.items()}


def match(row: dict, entries: list[dict]) -> dict | None:
    """The proclaimed list a results row stands for, or None when it cannot be told apart for certain."""
    keys = [fold(row.get("sourceName")), fold(row.get("abbrev"))]
    tests = (lambda e, k: fold(e["siglas"]) == k, lambda e, k: fold(e["name"]) == k,
             lambda e, k: len(k) >= 3 and (fold(e["siglas"]).startswith(k) or k.startswith(fold(e["siglas"])) and len(fold(e["siglas"])) >= 3))
    for test in tests:
        for key in keys:
            found = [e for e in entries if key and test(e, key)]
            if len(found) == 1:
                return found[0]
    return None


def build(xml: bytes, provinces: dict) -> tuple[dict, list[str]]:
    lists = parse(xml)
    by_name = {}
    for ident, province in provinces.items():
        for name in [province["name"], *province["name"].split("/"), province.get("sourceName") or ""]:
            if name:
                by_name[fold(name)] = ident
    result, problems = {}, []
    for heading, entries in lists.items():
        key = fold(heading)
        ident = by_name.get(PROVINCES.get(key, key)) or by_name.get(key)
        if not ident:
            problems.append(f"unknown province heading {heading}")
            continue
        matched = {}
        for row in provinces[ident]["parties"]:
            entry = match(row, entries)
            if entry:
                matched[row["id"]] = entry
            if row.get("seats") and (not entry or len(entry["candidates"]) < row["seats"]):
                problems.append(f"{heading}: no complete list for {row.get('sourceName')} ({row['seats']} seats); proclaimed: {[e['siglas'] for e in entries]}")
        result[ident] = {"matched": matched, "lists": entries}
    missing = [provinces[i]["name"] for i in provinces if i not in result]
    if missing:
        problems.append(f"no lists for {missing}")
    return result, problems


def main(argv: list[str]) -> None:
    results = json.loads((Path(argv[0]) if argv else DATA / "spain_election_results.json").read_text(encoding="utf-8"))
    response = requests.get(SOURCE, headers=HEADERS, timeout=90)
    response.raise_for_status()
    provinces, problems = build(response.content, results["congress"]["provinces"])
    for problem in problems:
        print("PROBLEM", problem)
    if problems:
        raise SystemExit("Nothing written")
    people = sum(len(e["candidates"]) for p in provinces.values() for e in p["lists"])
    atomic_write_json(OUT, {"source": SOURCE, "published": "3 November 2026", "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"), "congress": {
        ident: {"parties": {row_id: {"name": e["name"], "siglas": e["siglas"], "candidates": e["candidates"]} for row_id, e in p["matched"].items()}} for ident, p in provinces.items()}})
    rows = sum(len(p["parties"]) for p in results["congress"]["provinces"].values())
    print(f"{len(provinces)} provinces, {sum(len(p['lists']) for p in provinces.values())} lists, {people} candidates; {sum(len(p['matched']) for p in provinces.values())} of {rows} results rows matched")


if __name__ == "__main__":
    main(sys.argv[1:])
