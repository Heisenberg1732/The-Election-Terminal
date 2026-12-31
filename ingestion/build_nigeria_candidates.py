"""Builds app/static/data/nigeria_candidates.json: who is on the ballot on 16 January 2027 for President, the 109 Senate districts and the 360 House constituencies, from the
Independent National Electoral Commission's (INEC) own final lists.

INEC publishes one PDF a state for each chamber (updated after court orders, so newer than its two national PDFs). Its House page has no file for Niger State, so Niger's House
candidates alone come from the national House PDF. Candidates' names are kept in INEC's order (surname first), written normally. Nothing is written unless all 109 districts and
360 constituencies are found, with one candidate a party, and every name on the presidential ballot this file lists is in INEC's presidential PDF.

Usage:  python -m ingestion.build_nigeria_candidates --work DIR      (the PDFs are kept in DIR and not fetched twice)
"""
from __future__ import annotations

import argparse
import collections
import re
import time
from pathlib import Path
from urllib.parse import quote, urljoin

import pdfplumber
import requests

from ingestion import nigeria_common as ng
from ingestion.atomic_write import atomic_write_json
from ingestion.portrait_manifest import canonical_for

OUT_PATH = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "nigeria_candidates.json"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
PAGES = {
    "president": f"{ng.INEC}/press/updated-list-of-candidates-for-2027-presidential-election",
    "senate": f"{ng.INEC}/press/updated-list-of-candidates-for-2027-senatorial-district-elections",
    "house": f"{ng.INEC}/press/updated-list-of-candidates-for-jan-2027-national-assembly-elections",
}
NATIONAL_HOUSE_PDF = f"{ng.INEC}/documents/press/" + quote("2027 REPS FINAL LIST OF CANDIDATES.pdf")


def get(url: str) -> requests.Response:
    last = None
    for attempt in range(3):
        try:
            response = requests.get(url, headers=HEADERS, timeout=120)
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last = exc
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{url} did not answer: {last}")


def pdf_links(page_url: str) -> list[str]:
    found = re.findall(r'href="([^"]+\.pdf)"', get(page_url).text)
    return sorted({urljoin(page_url, link.replace("&amp;", "&")) for link in found})


def cached_pdf(url: str, work: Path) -> Path:
    path = work / url.rsplit("/", 1)[-1].replace("%20", "_")
    if not path.exists():
        content = get(url).content
        if not content.startswith(b"%PDF"):
            raise RuntimeError(f"{url} is not a PDF")
        path.write_bytes(content)
    return path


def table_rows(path: Path) -> list[list[str]]:
    """The numbered rows of INEC's candidate table: serial, state, constituency, name, party, disability, age, gender, qualifications, remarks."""
    rows = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            # the large diagonal watermark is made of letters too
            clean = page.filter(lambda o: not (o.get("object_type") == "char" and o.get("size", 0) > 50))
            for table in clean.extract_tables():
                rows += [[(cell or "").strip() for cell in row] for row in table if row and row[0] and row[0].strip().isdigit()]
    if rows and any(len(row) != 10 for row in rows):
        raise RuntimeError(f"{path.name}: the table's columns have changed")
    return rows


def one_line(text: str) -> str:
    return re.sub(r"\s*/\s*", "/", " ".join(text.split()))


def seats(rows: list[list[str]], expected: int) -> dict[str, dict]:
    grouped: dict[tuple[str, str], list[list[str]]] = collections.defaultdict(list)
    for row in rows:
        grouped[(ng.state_code(one_line(row[1])), ng.fold(one_line(row[2])))].append(row)
    if len(grouped) != expected:
        raise RuntimeError(f"{len(grouped)} seats read, {expected} expected")
    out = {}
    for (code, _), members in grouped.items():
        spellings = collections.Counter(one_line(row[2]) for row in members)
        name = spellings.most_common(1)[0][0]
        if name.isupper():
            name = ng.title_name(name)
        name = re.sub(r"\s+-\s+", "-", name)
        candidates = {}
        for row in members:
            party, person = one_line(row[4]).upper(), ng.title_name(one_line(row[3]))
            if party not in ng.PARTIES:
                raise RuntimeError(f"unknown party {party!r} in {name}")
            if party in candidates or not person:
                raise RuntimeError(f"{name}: two or no names for {party}")
            candidates[party] = {"party": party, "name": person}
        ident = ng.seat_key(code, name)
        if ident in out:
            raise RuntimeError(f"two seats with the id {ident}")
        out[ident] = {"name": name, "state": ng.state_id(code), "candidates": [candidates[p] for p in sorted(candidates)]}
    return dict(sorted(out.items()))


def presidential(path: Path) -> list[dict]:
    with pdfplumber.open(path) as pdf:
        text = " ".join(page.filter(lambda o: not (o.get("object_type") == "char" and o.get("size", 0) > 50)).extract_text() or "" for page in pdf.pages)
    flat = ng.fold(text)
    out = []
    for party, name, mate, surname, incumbent in ng.PRESIDENTIAL:
        if ng.fold(surname) not in flat:
            raise RuntimeError(f"{name}: {surname} is not in INEC's presidential list any more")
        out.append({"id": party, "name": name, "party": party, "runningMate": mate, "incumbent": incumbent, "photo": canonical_for(name)})
    return out


def parties() -> list[dict]:
    return [{"id": abbr, "abbr": abbr, "name": name, "leader": leader, "color": color, "photo": canonical_for(leader)}
            for abbr, (name, leader, color) in ng.PARTIES.items()]


def build(work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    links = {key: pdf_links(url) for key, url in PAGES.items()}
    senate_files = [u for u in links["senate"] if "senatorial" in u]
    house_files = [u for u in links["house"] if "house-of-representatives" in u]
    president_files = [u for u in links["president"] if "presidential" in u]
    if len(senate_files) != 37 or len(house_files) < 36 or len(president_files) != 1:
        raise RuntimeError(f"INEC's pages list {len(senate_files)} Senate, {len(house_files)} House and {len(president_files)} presidential files")
    senate_rows = [row for url in senate_files for row in table_rows(cached_pdf(url, work))]
    house_rows = [row for url in house_files for row in table_rows(cached_pdf(url, work))]
    states_read = {ng.state_code(one_line(row[1])) for row in house_rows}
    missing = set(ng.STATES) - states_read
    if missing:
        national = table_rows(cached_pdf(NATIONAL_HOUSE_PDF, work))
        house_rows += [row for row in national if ng.state_code(one_line(row[1])) in missing]
    return {
        "electionDate": ng.ELECTION_DATE, "pollsOpen": ng.POLLS_OPEN, "pollsClose": ng.POLLS_CLOSE,
        "source": "Independent National Electoral Commission (INEC): final lists of candidates",
        "statesFromNationalList": sorted(ng.STATES[c] for c in missing),
        "parties": parties(),
        "president": presidential(cached_pdf(president_files[0], work)),
        "senate": seats(senate_rows, 109),
        "house": seats(house_rows, 360),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, required=True)
    data = build(parser.parse_args().work)
    atomic_write_json(OUT_PATH, data)
    print(f"{OUT_PATH}: {len(data['president'])} for President, {sum(len(s['candidates']) for s in data['senate'].values())} Senate and "
          f"{sum(len(s['candidates']) for s in data['house'].values())} House candidates; from the national list: {data['statesFromNationalList']}")


if __name__ == "__main__":
    main()
