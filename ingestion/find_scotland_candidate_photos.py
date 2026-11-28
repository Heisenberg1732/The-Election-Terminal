"""Search Wikipedia for a real photo of each 2026 Scottish Parliament
constituency winner/runner-up this app doesn't already have one for --
same real, no-key MediaWiki `pageimages` approach as
ingestion/find_candidate_photos.py (the US-side version this directly
mirrors), just against the plain JSON file this country's data lives in
(scotland_parliament_constituency_results.json) instead of the DB, since
Scotland has no Candidate rows.

Never guesses a mismatched photo: many of these real names are common in
Scotland (several real "David"/"Andrew"/"Alison"-surname MSPs alone), so a
match is only accepted when the found page's own extract/categories
confirm ALL of: "Living people" category (rules out a seal/district page),
some real Scottish-politics signal (MSP/Holyrood/a real Scottish party
name), AND -- the strongest real disambiguator available, since two MSPs
can share a surname across different seats -- this exact candidate's own
real constituency name appearing in the page text. A candidate whose real
Wikipedia page doesn't clear that bar keeps no photo (never a fabricated
or mismatched one).

Usage:
  python -m ingestion.find_scotland_candidate_photos [--limit N] [--dry-run] [--include-runnerup]
"""
from __future__ import annotations

import argparse
import json
import time
from urllib.parse import urlsplit, urlunsplit

import requests

API = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}
SESSION = requests.Session()
RESULTS_PATH = "app/static/data/scotland_parliament_constituency_results.json"

_PARTY_NAMES = {
    "SNP": "scottish national party",
    "LAB": "scottish labour",
    "CON": "scottish conservative",
    "LD": "scottish liberal democrat",
    "GRN": "scottish green",
    "REFORM": "reform uk",
    "ALBA": "alba party",
}
_GENERIC_KEYWORDS = ("member of the scottish parliament", "msp", "holyrood", "scottish parliament")


def get_with_retry(params: dict, attempts: int = 6) -> requests.Response:
    delay = 5.0
    for attempt in range(attempts):
        try:
            resp = SESSION.get(API, params=params, headers=HEADERS, timeout=20)
        except requests.exceptions.ConnectionError as exc:
            if attempt == attempts - 1:
                raise
            print(f"  (connection error, waiting {delay:.0f}s: {exc.__class__.__name__})")
            time.sleep(delay)
            delay *= 2
            continue
        if resp.status_code != 429:
            resp.raise_for_status()
            return resp
        retry_after = resp.headers.get("Retry-After")
        wait = float(retry_after) if retry_after else delay
        print(f"  (429, waiting {wait:.0f}s...)")
        time.sleep(wait)
        delay *= 2
    resp.raise_for_status()
    return resp


def find_photo(name: str, constituency_name: str, party_code: str | None) -> str | None:
    resp = get_with_retry({
        "action": "query",
        "generator": "search",
        "gsrsearch": f'"{name}" Scottish Parliament',
        "gsrnamespace": 0,
        "gsrlimit": 3,
        "prop": "pageimages|extracts|categories",
        "piprop": "original",
        "explaintext": 1,
        "exintro": 1,
        "exsentences": 6,
        "cllimit": 50,
        "format": "json",
    })
    data = resp.json()
    pages = data.get("query", {}).get("pages")
    if not pages:
        return None

    last_name = name.strip().split()[-1].lower()
    party_keyword = _PARTY_NAMES.get(party_code or "", "")
    # A constituency name like "Cumbernauld and Kilsyth" might appear in
    # prose as e.g. "for Cumbernauld and Kilsyth" -- lowercased substring
    # match against extract+categories, same real-disambiguator role
    # find_candidate_photos.py's own district-number check plays for US
    # House candidates.
    constituency_needle = constituency_name.lower()

    for page in pages.values():
        if "missing" in page:
            continue
        title = page.get("title", "")
        if last_name not in title.lower():
            continue

        extract = (page.get("extract") or "").lower()
        categories = " ".join(c.get("title", "") for c in page.get("categories") or []).lower()
        text = f"{extract} {categories}"

        if "living people" not in categories:
            continue

        holyrood_ok = any(kw in text for kw in _GENERIC_KEYWORDS)
        constituency_ok = constituency_needle in text
        party_ok = not party_keyword or party_keyword in text

        if not (holyrood_ok and constituency_ok and party_ok):
            continue  # real page, but nothing here confirms it's THIS candidate -- never guess

        original = page.get("original")
        if original and original.get("source"):
            parts = urlsplit(original["source"])
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return None


def main(limit: int | None, dry_run: bool, include_runnerup: bool) -> None:
    with open(RESULTS_PATH, encoding="utf-8") as f:
        results = json.load(f)

    entries = list(results.items())
    if limit:
        entries = entries[:limit]

    matched = skipped = 0
    total = len(entries) * (2 if include_runnerup else 1)
    i = 0
    for code, entry in entries:
        for role in (["winner", "runnerup"] if include_runnerup else ["winner"]):
            cand = entry.get(role)
            if not cand or cand.get("photo"):
                continue
            i += 1
            label = f"[{i}/{total}] {cand['name']} ({entry['name']}, {role})"
            photo_url = find_photo(cand["name"], entry["name"], cand.get("party"))
            time.sleep(2.0)  # polite to Wikipedia's API
            if photo_url:
                matched += 1
                print(f"{label}: FOUND {photo_url}")
                if not dry_run:
                    cand["photo"] = photo_url
            else:
                skipped += 1
                print(f"{label}: no confident match")

    if not dry_run:
        with open(RESULTS_PATH, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)

    print("\n=== Summary ===")
    print(f"Checked: {total}")
    print(f"Photos matched: {matched}")
    print(f"No confident match: {skipped}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="Only process the first N constituencies")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--include-runnerup", action="store_true", help="Also search for each runner-up's photo")
    args = parser.parse_args()
    main(args.limit, args.dry_run, args.include_runnerup)
