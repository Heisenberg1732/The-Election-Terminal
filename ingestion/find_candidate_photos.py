"""Search Wikipedia for a real photo of each candidate this app doesn't
already have one for (see Candidate.photo_url) — a free, no-key follow-up
to the NBC News headshot feed and hand-matched Wikimedia photos already
loaded, for the ~1,100 remaining candidates the frontend currently renders
with the generic "missing avatar" placeholder (see NO_PHOTO_AVATAR_URL in
map_app.js).

MediaWiki's own `pageimages` prop extracts a page's infobox/lead image
algorithmically — no wikitext scraping needed, unlike load_wikipedia_polls.py.

Never guesses a mismatched photo: a candidate's own name is a common
string (many "John Smith"s exist on Wikipedia who are not this candidate),
so this searches for `"{name}" {state}` and only accepts a result whose own
extract/categories actually mention BOTH this candidate's state AND a
real office/politician signal (see _OFFICE_KEYWORDS) — confirming the page
found is really about this specific person's candidacy, not a same-named
unrelated one. A result that doesn't clear that bar, or a candidate with
no real Wikipedia page at all, leaves photo_url exactly as it was (still
null) — never a fabricated or mismatched photo. `--dry-run` shows what
would be matched without writing anything.

Uses generator=search (search + pageimages/extracts/categories in a single
request per candidate) rather than list=search followed by a separate
lookup, to keep the request count for ~1,100 candidates as low as
possible under Wikipedia's rate limits.

Usage:
  python -m ingestion.find_candidate_photos [--state AK] [--office SENATE] [--limit N] [--dry-run]
"""
from __future__ import annotations

import argparse
import time
from urllib.parse import urlsplit, urlunsplit

import requests

from app.db import SessionLocal, init_db
from app.models.election import Candidate, Office, OfficeType, Race, State

API = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}
SESSION = requests.Session()

_OFFICE_KEYWORDS: dict[OfficeType, tuple[str, ...]] = {
    OfficeType.SENATE: ("united states senate", "u.s. senate", "senator"),
    OfficeType.HOUSE: ("house of representatives", "u.s. representative", "congressional district"),
    OfficeType.HOUSE_SPECIAL: ("house of representatives", "u.s. representative", "congressional district"),
    OfficeType.GOVERNOR: ("governor",),
    OfficeType.LIEUTENANT_GOVERNOR: ("lieutenant governor",),
    OfficeType.ATTORNEY_GENERAL: ("attorney general",),
    OfficeType.SECRETARY_OF_STATE: ("secretary of state",),
}
_GENERIC_KEYWORDS = ("politician", "candidate")
_AT_LARGE_DISTRICT_VALUES = {None, "", "0", "00"}


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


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


def find_candidate_photo(name: str, state_name: str, office_type: OfficeType, district: str | None = None) -> str | None:
    """Returns a direct upload.wikimedia.org image URL, or None if no
    Wikipedia page could be confidently matched to this specific candidate.
    """
    resp = get_with_retry({
        "action": "query",
        "generator": "search",
        "gsrsearch": f'"{name}" {state_name}',
        "gsrnamespace": 0,
        "gsrlimit": 3,
        "prop": "pageimages|extracts|categories",
        "piprop": "original",
        "explaintext": 1,
        "exintro": 1,
        "exsentences": 5,
        "cllimit": 50,
        "format": "json",
    })
    data = resp.json()
    pages = data.get("query", {}).get("pages")
    if not pages:
        return None

    last_name = name.strip().split()[-1].lower()
    keywords = _OFFICE_KEYWORDS.get(office_type, ()) + _GENERIC_KEYWORDS

    for page in pages.values():
        if "missing" in page:
            continue
        title = page.get("title", "")
        if last_name not in title.lower():
            continue  # a search hit whose title doesn't even contain this candidate's surname -- not a real match

        extract = (page.get("extract") or "").lower()
        categories = " ".join(c.get("title", "") for c in page.get("categories") or []).lower()
        text = f"{extract} {categories}"

        # "Category:Living people" is one of the most consistently-applied
        # maintenance categories on English Wikipedia -- present on
        # essentially every real biography of a living person, absent from
        # a district/office/seal/list page. Confirmed necessary live: without
        # this, "Jay Feely IV" (AZ House) matched a page whose own page image
        # turned out to be the State Seal of Arizona, not a photo of anyone --
        # a real, non-hypothetical false positive this catches.
        if "living people" not in categories:
            continue

        state_ok = state_name.lower() in text
        office_ok = any(kw in text for kw in keywords)

        # Same-state, different-district House candidates can share a
        # surname (Georgia alone has real Kingstons/Joneses in multiple
        # districts) -- a state-only check can't tell them apart, so a real
        # district number requires its own confirmation in the text too,
        # checked both as a bare number ("district 6") and the ordinal form
        # Wikipedia's own prose actually uses ("6th congressional district").
        district_ok = True
        if office_type in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL) and district not in _AT_LARGE_DISTRICT_VALUES:
            d = int(district)
            district_ok = f"district {d}" in text or f"{_ordinal(d)} district" in text or f"{_ordinal(d)} congressional" in text

        if not (state_ok and office_ok and district_ok):
            continue  # real page, but nothing here confirms it's THIS candidate -- never guess

        original = page.get("original")
        if original and original.get("source"):
            # MediaWiki's imageinfo now appends its own ?utm_source=...
            # tracking params to the file URL -- stripped so this matches
            # the plain upload.wikimedia.org/... form every other Wikimedia
            # photo_url in this app already uses.
            parts = urlsplit(original["source"])
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return None


def main(state_filter: list[str] | None, office_filter: list[str] | None, limit: int | None, dry_run: bool) -> None:
    init_db()
    db = SessionLocal()
    try:
        offices = [OfficeType[o] for o in office_filter] if office_filter else None
        query = (
            db.query(Candidate)
            .join(Race, Race.id == Candidate.race_id)
            .join(Office, Office.id == Race.office_id)
            .filter(Candidate.photo_url.is_(None), Candidate.withdrawn.is_(False))
        )
        # A Wikipedia image link alone does not establish reuse rights or a
        # reviewed indoor cutout. These offices use the public portrait queue.
        from app.services.us_portrait_policy import OFFICES
        query = query.filter(Office.type.notin_([OfficeType[k] for k in OFFICES if k in OfficeType.__members__]))
        if offices:
            query = query.filter(Office.type.in_(offices))
        candidates = query.all()

        states_by_fips = {s.fips: s for s in db.query(State).all()}
        if state_filter:
            candidates = [c for c in candidates if states_by_fips.get(c.race.office.state_fips) and states_by_fips[c.race.office.state_fips].abbr in state_filter]
        if limit:
            candidates = candidates[:limit]

        # Two candidates can share one real person across duplicate rows
        # (a known, pre-existing data-quality gap -- e.g. "Graham Platner"/
        # "Graham C Platner") -- caching by (name, state_fips, office_type,
        # district) avoids re-searching Wikipedia for the exact same
        # real-world lookup twice in the same run.
        cache: dict[tuple[str, str, OfficeType, str | None], str | None] = {}

        matched = skipped = 0
        for i, c in enumerate(candidates, 1):
            office = c.race.office
            state = states_by_fips.get(office.state_fips)
            state_name = state.name if state else None
            if state_name is None:
                skipped += 1
                continue

            cache_key = (c.name, office.state_fips, office.type, office.district)
            if cache_key in cache:
                photo_url = cache[cache_key]
            else:
                photo_url = find_candidate_photo(c.name, state_name, office.type, office.district)
                cache[cache_key] = photo_url
                time.sleep(2.0)  # polite to Wikipedia's API

            label = f"[{i}/{len(candidates)}] {c.name} ({state.abbr} {office.type.value})"
            if photo_url:
                matched += 1
                print(f"{label}: FOUND {photo_url}")
                if not dry_run:
                    c.photo_url = photo_url
                    db.commit()  # per-candidate, so a later rate-limit abort keeps prior progress
            else:
                skipped += 1
                print(f"{label}: no confident match")

        print("\n=== Summary ===")
        print(f"Candidates checked: {len(candidates)}")
        print(f"Photos matched: {matched}")
        print(f"No confident match: {skipped}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", action="append", dest="states", help="Limit to specific state abbr(s)")
    parser.add_argument(
        "--office", action="append", dest="offices",
        choices=["SENATE", "HOUSE", "HOUSE_SPECIAL", "GOVERNOR", "LIEUTENANT_GOVERNOR", "ATTORNEY_GENERAL", "SECRETARY_OF_STATE"],
        help="Limit to specific office type(s)",
    )
    parser.add_argument("--limit", type=int, help="Only process the first N matching candidates")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    main(args.states, args.offices, args.limit, args.dry_run)
