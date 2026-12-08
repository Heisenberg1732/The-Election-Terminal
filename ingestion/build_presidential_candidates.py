"""Builds app/static/data/pres_<key>_candidates.json: the people SOURCES say are running in an upcoming presidential election (Burundi, Kyrgyzstan,
Timor-Leste). Only what a source states is listed, each with the status the source supports -- incumbency never implies a nomination:

  kyrgyzstan  English Wikipedia's "2027 Kyrgyz presidential election", "Announced" list (a candidate who has publicly announced; nobody is registered yet).
              "Potential" and "Declined" people are NOT listed.
  timor       English Wikipedia's "2027 East Timorese presidential election", "Declared candidates" list (announced intentions; STAE has approved no
              candidates yet). "Potential" people and parties that will not nominate are NOT listed.
  burundi     No candidate list exists on Wikipedia; the one sourced fact is that the ruling CNDD-FDD's extraordinary national congress designated President
              Evariste Ndayishimiye as its candidate (eNCA, EWN, Le360, 2026). That is a PARTY designation -- CENI has not yet received/approved
              candidacies (the CENI calendar puts the filing and approval stage after the November 2026 convocation decree).

Each person's own Wikipedia article image is saved under app/static/images/pres_<key>_candidates/ (none -> the app's placeholder). A candidate's colour is the
neutral grey (no party colours are invented). Nothing here is a vote, a poll or a nomination approved by an electoral authority.

Usage: python -m ingestion.build_presidential_candidates [key ...]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, leader_photos
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def plain(text: str) -> str:
    text = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>|\{\{[^{}]*\}\}", "", text, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|'''|''", lambda m: m.group(1) or "", text)).strip()


def section(text: str, heading: str) -> str:
    m = re.search(rf"^(=+)\s*{re.escape(heading)}\s*\1\s*$", text, re.M)
    if not m:
        return ""
    nxt = re.search(r"^={2,4}[^=\n]+={2,4}\s*$", text[m.end():], re.M)
    return text[m.end(): m.end() + nxt.start()] if nxt else text[m.end():]


def kyrgyzstan() -> list[dict]:
    body = section(fetch_wikitext("2027 Kyrgyz presidential election") or "", "Announced")
    out = []
    for line in re.findall(r"^\*\s*(.+)$", body, re.M):
        m = LINK.search(line)
        if not m:
            continue
        name = (m.group(2) or m.group(1)).strip()
        note = plain(line.split("—", 1)[1]) if "—" in line else ""
        out.append({"name": name, "title": m.group(1).strip(), "affiliation": None, "status": "announced candidacy",
                    "note": re.sub(r"\s*\.$", "", note), "source": "https://en.wikipedia.org/wiki/2027_Kyrgyz_presidential_election"})
    return out


def timor() -> list[dict]:
    body = section(fetch_wikitext("2027 East Timorese presidential election") or "", "Declared candidates")
    out = []
    for line in re.findall(r"^\*\s*(.+)$", body, re.M):
        title_m = re.match(r"\s*\[\[([^\]|]+)", line)
        ill = re.match(r"\s*\{\{ill\|([^|}]*)\|lt=([^|}]*)", line)
        if ill:
            name, title = plain(ill.group(2)).strip('"') or ill.group(1), None
            name = re.sub(r'\s*"[^"]*"', "", ill.group(1)) if not plain(ill.group(2)) else ill.group(2)
        elif title_m:
            title = title_m.group(1).strip()
            name = title
        else:
            continue
        affil = re.search(r"\(\s*(?:\[\[)?([^\])]+?)(?:\|[^\]]+)?(?:\]\])?\s*\)", line)
        rest = plain(line.split("):", 1)[1]) if "):" in line else ""
        out.append({"name": re.sub(r'\s*\(.*', "", plain(name)), "title": title, "affiliation": plain(affil.group(1)) if affil else None,
                    "status": "announced candidacy", "note": rest.strip(), "source": "https://en.wikipedia.org/wiki/2027_East_Timorese_presidential_election"})
    return out


def burundi() -> list[dict]:
    return [{"name": "Évariste Ndayishimiye", "title": "Évariste Ndayishimiye", "affiliation": "CNDD-FDD",
             "status": "designated by his party; candidacy not yet filed with CENI",
             "note": "Incumbent president, designated as the CNDD-FDD's candidate by its extraordinary national congress",
             "source": "https://www.enca.com/news/burundi-president-named-ruling-party-candidate-2027-election"}]


def argentina() -> list[dict]:
    """English Wikipedia's "2027 Argentine general election", "Declared" list of presidential candidates (people who have publicly declared)."""
    body = section(fetch_wikitext("2027 Argentine general election") or "", "Declared")
    out = []
    for line in re.findall(r"^\*\s*(.+)$", body, re.M):
        m = LINK.search(line)
        if not m:
            continue
        note = plain(line[m.end():]).lstrip(", ").strip()
        out.append({"name": (m.group(2) or m.group(1)).strip(), "title": m.group(1).strip(), "affiliation": None, "status": "declared candidacy",
                    "note": re.sub(r"\s*\.$", "", note), "source": "https://en.wikipedia.org/wiki/2027_Argentine_general_election"})
    return out


def guatemala() -> list[dict]:
    """English Wikipedia's "2027 Guatemalan general election", "Expressed interest" list: pre-candidates only -- TSE has registered no candidate."""
    body = section(fetch_wikitext("2027 Guatemalan general election") or "", "Expressed interest")
    out = []
    for line in re.findall(r"^\*(?!\*)\s*(.+)$", body, re.M):
        line = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>", "", line, flags=re.S)
        line = line.split("<ref")[0]            # a citation whose closing tag is on a later line
        m = LINK.match(line.strip())
        head = plain(line)
        name = (m.group(2) or m.group(1)).strip() if m else re.split(r",|;", head)[0].strip()
        affil = re.search(r";\s*\(([^)]+)\)\s*$", plain(line)) or re.search(r"\(([^)]+)\)\s*$", head)
        note = re.sub(r"\s*;?\s*\([^)]*\)\s*$", "", head.split(",", 1)[1] if "," in head else "").strip()
        out.append({"name": name, "title": m.group(1).strip() if m else None, "affiliation": affil.group(1).strip() if affil else None,
                    "status": "expressed interest (no candidacy registered)", "note": note,
                    "source": "https://en.wikipedia.org/wiki/2027_Guatemalan_general_election"})
    return out


def southsudan() -> list[dict]:
    """English Wikipedia's "2027 South Sudanese general election", "Announced" presidential candidates: a party heading bullet then the person under it.
    These are announced candidacies; the National Elections Commission has not published a list of nominated candidates."""
    body = section(fetch_wikitext("2027 South Sudanese general election") or "", "Announced")
    out, party = [], None
    for line in body.splitlines():
        head = re.match(r"^\*\s*'''(.+?)'''", line)
        if head:
            party = re.sub(r"\s*\(([A-Z]+)\)\s*$", "", plain(head.group(1))).strip()
            continue
        person = re.match(r"^\*\*\s*(.+)$", line)
        if not person:
            continue
        text = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>", "", person.group(1), flags=re.S).split("<ref")[0]
        m = LINK.match(text.strip())
        name = (m.group(2) or m.group(1)).strip() if m else plain(text).split(",")[0].strip()
        note = plain(text.split(",", 1)[1]) if "," in text else ""
        out.append({"name": name, "title": m.group(1).strip() if m else None, "affiliation": party,
                    "status": "announced candidacy", "note": note, "source": "https://en.wikipedia.org/wiki/2027_South_Sudanese_general_election"})
    return out


BUILDERS = {"southsudan": southsudan, "kyrgyzstan": kyrgyzstan, "timor": timor, "burundi": burundi, "argentina": argentina, "guatemala": guatemala}
COMBINED_OUT = {"argentina": "com_argentina_president_candidates.json", "guatemala": "com_guatemala_president_candidates.json"}


def build(key: str) -> None:
    people = BUILDERS[key]()
    if not people and key != "kyrgyzstan":
        raise RuntimeError(f"{key}: no candidates found; keeping the existing file")
    titled = {p["title"]: p["name"] for p in people if p["title"]}
    folder = f"com_{key}_president_candidates" if key in COMBINED_OUT else f"pres_{key}_candidates"
    photos = leader_photos(titled, photo_dir=ROOT / "app" / "static" / "images" / folder, url_prefix=f"/static/images/{folder}") if titled else {}
    atomic_write_json(DATA / COMBINED_OUT.get(key, f"pres_{key}_candidates.json"), {"candidates": [{
        "name": p["name"], "affiliation": p["affiliation"], "status": p["status"], "note": p["note"], "source": p["source"],
        "photo": photos.get(p["title"]) if p["title"] else None, "color": NEUTRAL} for p in people]})
    print(f"{key}: {len(people)} people, {sum(1 for p in people if p['title'] and photos.get(p['title']))} portraits", flush=True)


if __name__ == "__main__":
    for k in (sys.argv[1:] or list(BUILDERS)):
        try:
            build(k)
        except Exception as exc:
            print(f"{k}: FAILED {exc}", flush=True)
