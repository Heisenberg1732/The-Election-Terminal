"""Bulgaria's presidential election results from the Central Election Commission (CIK), results.cik.bg/pvr202610 (first round 25 October 2026; a runoff on 1 November if nobody wins a
majority of the valid votes -- votes for "I do not support anyone" count as valid).

The collector reads public HTML with ordinary HTTP and falls back to Chrome if needed. Each results page has a header with the data time and the share of polling-station protocols processed,
then one row per candidate pair -- ballot number, the pair, the
nominating party or initiative committee, votes and the share of all valid votes -- and a last "I do not support anyone" row. Page `index` is the national total, `01`..`31` are the 31
multi-member constituencies (the same ids as the parliamentary map's), `32` is the vote abroad.

Pure parsers here; fetching lives in ingestion/build_bulgaria_president_results.py. Round-specific section protocols provide municipality totals, checked against constituency totals.
First-round and runoff pages live under /tur1 and /tur2 respectively. Runoff parsers require exactly two candidate pairs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

BASE_URL = "https://results.cik.bg/pvr202610"
ROOT_URL = "https://results.cik.bg/"
MMC_IDS = [f"{n:02d}" for n in range(1, 32)]
ABROAD_PAGE = "32"
NONE_LABEL = "Не подкрепям никого"

_HEADER = re.compile(r"Данни към\s+(\d{1,2}:\d{2})\s+на\s+(\d{1,2}\.\d{1,2}\.\d{4})\s+при обработени\s+([\d.]+)%")
_CANDIDATE = re.compile(r"^(\d{1,2})\t([^\n]+)\n([^\t\n]*)\t([\d\s ]+)\t([\d.]+)%", re.M)
_NONE = re.compile(r"^-\t" + NONE_LABEL + r"\s*\n\t([\d\s ]+)\t([\d.]+)%", re.M)


_FINAL_MARK = "FINAL RESULTS"                      # not the CIK's wording: written by final_pages() above a page of the certified layout
_FINAL = re.compile(r"\A" + _FINAL_MARK + r"(?: as of ([^\n]*))?$", re.M)
# The national protocol's lines B and V: polling-station commissions, and how many handed in their protocol.
_STATIONS = re.compile(r"^Б\.\s*Брой на СИК[ \t]+(\d[\d \xa0]*)$", re.M)
_STATIONS_REPORTED = re.compile(r"^В\.\s*Брой на СИК, предали протокол[ \t]+(\d[\d \xa0]*)$", re.M)


class CikFormatError(ValueError):
    """The page is not the layout the parser was written for; nothing is guessed from it."""


@dataclass(frozen=True)
class PageResult:
    as_of: str                       # "10:00 26.10.2026" (Sofia time, as the CIK prints it)
    processed_pct: float             # share of polling-station protocols processed
    candidates: dict[int, tuple[str, int, float]]       # ballot number -> (nominator, votes, share of valid votes)
    none_votes: int
    none_pct: float

    @property
    def total_valid(self) -> int:
        return sum(v for _, v, _ in self.candidates.values()) + self.none_votes


def _int(text: str) -> int:
    return int(re.sub(r"[\s ]", "", text))


def parse_page(text: str, *, round_number: int = 1) -> PageResult:
    header = _HEADER.search(text)
    final = None if header else _FINAL.match(text)
    if not header and not final:
        raise CikFormatError("no data-time / processed-protocols header")
    rows = list(_CANDIDATE.finditer(text))
    candidates = {int(m.group(1)): (m.group(3).strip(), _int(m.group(4)), float(m.group(5))) for m in rows}
    none = _NONE.search(text)
    expected = len(candidates) == 2 if round_number == 2 else len(candidates) >= 5
    if not expected or not none or len(rows) != len(candidates):
        raise CikFormatError(f"only {len(candidates)} candidate rows and {'a' if none else 'no'} none-of-the-above row parsed")
    as_of, processed = (f"{header.group(1)} {header.group(2)}", float(header.group(3))) if header else ((final.group(1) or "").strip(), 100.0)
    return PageResult(as_of, processed, candidates, _int(none.group(1)), float(none.group(2)))


def final_pages(pages: dict[str, str], *, round_number: int = 1, previous: dict | None = None) -> dict[str, str]:
    """Once the count is certified the CIK drops the data-time / processed-share header from every page and prints the commission's protocol on the
    national one. Pages in that layout are marked as complete -- only if the protocol says every polling-station commission handed in its own AND the 31
    constituencies plus the vote abroad add up to the national figures; otherwise nothing is accepted. Pages that carry the header are returned as given.

    The final pages state no data time, so the one saved with the same figures (`previous`, a published round) is kept; with different figures it is
    left empty rather than guessed."""
    index = pages["index"]
    if _HEADER.search(index) or _FINAL.match(index):
        return pages
    listed, reported = _STATIONS.search(index), _STATIONS_REPORTED.search(index)
    if not listed or not reported:
        raise CikFormatError("the national page has neither a processed-protocols header nor the final protocol")
    stations, handed_in = _int(listed.group(1)), _int(reported.group(1))
    if stations <= 0 or handed_in != stations:
        raise CikFormatError(f"final-layout page, but {handed_in} of {stations} polling-station commissions are in")
    marked = {name: f"{_FINAL_MARK}\n{text}" for name, text in pages.items()}
    parsed = {name: parse_page(marked[name], round_number=round_number) for name in ["index", *MMC_IDS, ABROAD_PAGE]}
    national, parts = parsed.pop("index"), list(parsed.values())
    if any(set(p.candidates) != set(national.candidates) for p in parts) \
            or any(sum(p.candidates[n][1] for p in parts) != votes for n, (_, votes, _) in national.candidates.items()) \
            or sum(p.none_votes for p in parts) != national.none_votes:
        raise CikFormatError("final-layout pages: the constituencies and the vote abroad do not add up to the national result")
    saved = previous or {}
    same = {c.get("number"): c.get("votes") for c in saved.get("candidates") or []} == {n: votes for n, (_, votes, _) in national.candidates.items()} \
        and (saved.get("none") or {}).get("votes") == national.none_votes
    as_of = saved.get("asOf") or "" if same else ""
    return {name: f"{_FINAL_MARK} as of {as_of}\n{text}" for name, text in pages.items()}


def discover_runoff_base(root_html: str) -> str | None:
    """The runoff's results base URL once the CIK links it from its root page: a results.cik.bg/pvr2026... link other than the first round's."""
    from urllib.parse import urljoin, urlparse

    links = re.findall(r'''href\s*=\s*["']([^"']+)["']''', root_html, re.I)
    urls = [urljoin(ROOT_URL, link) for link in links]
    runoff = sorted({f"https://results.cik.bg{urlparse(url).path.split('/tur2')[0]}/tur2" for url in urls
                     if urlparse(url).hostname == "results.cik.bg" and re.match(r"^/pvr2026[0-9a-z_]*/tur2(?:/|$)", urlparse(url).path)})
    if runoff:
        return runoff[0]
    bases = sorted({m.group(0) for m in re.finditer(r"https://results\.cik\.bg/pvr2026[0-9a-z_]*", root_html)})
    others = [b for b in bases if b != BASE_URL]
    return others[0] if others else None


def results_html_text(html: str) -> str:
    """Normalize official HTML tables to the same text format Chrome produces."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    body = soup.get_text(" ", strip=True)
    header = _HEADER.search(body)
    lines = [header.group(0)] if header else []                 # the certified layout has none: see final_pages()
    candidate_rows = 0
    for row in soup.select("tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) == 2 and cells[0].get_text(" ", strip=True).startswith(("Б. Брой на СИК", "В. Брой на СИК")):
            lines.append(f"{cells[0].get_text(' ', strip=True)}\t{cells[1].get_text(strip=True)}")
        if len(cells) != 4:
            continue
        number, votes, pct = cells[0].get_text(strip=True), cells[2].get_text(strip=True), cells[3].get_text(strip=True)
        names = list(cells[1].stripped_strings)
        if number.isdigit() and len(names) >= 2:
            candidate_rows += 1
            lines.append(f"{number}\t{names[0]}\n{' '.join(names[1:])}\t{votes}\t{pct}")
        elif number == "-" and cells[1].get_text(" ", strip=True) == NONE_LABEL:
            lines.append(f"-\t{NONE_LABEL}\n\t{votes}\t{pct}")
    if not header and not candidate_rows:
        raise CikFormatError("official HTML has neither a processed-protocols header nor a results table")
    return "\n".join(lines)


# ---- section-level protocols (the basis of the municipality results) -------------------------------------------------------------------------------------------------------------------
# The numeric protocol of every polling section is published at protokoli/256/<MMC>/<9-digit section>.<k>.html; which k exist (and which form each is) is listed in protokoli/data.js (HAS_PROTO).
# Forms used here: 24 = paper-only section protocol (candidate distribution in it); 37 = summary of the machine votes of a machine section (distribution in it; the section's whole count);
# 33 = the summary of a mixed section (its whole count, paper and machine -- the paper protocol 26 beside it is only a part of that, so they are never added). Any other combination is not read.
PAPER_FORM, MACHINE_SUMMARY_FORM, MIXED_PAPER_FORM, MIXED_MACHINE_FORM = 24, 37, 26, 33
PAPER_SUMMARY_FORM = 36
SOFIA_MMCS = ("23", "24", "25")
_ROW = re.compile(r"<tr><td>(\d{1,2})</td><td>[^<]*(?:<br\s*/?>[^<]*)*</td><td[^>]*>(\d+)</td></tr>")
_NONE_ROW = re.compile(r"Не подкрепям никого[“”\"]?</td><td[^>]*>(\d+)</td>")
_SECTION = re.compile(r'<span[^>]*>(\d{9})</span>')                 # a section's code in a constituency page's listing (some carry class="sikkp", some only data-el)


def parse_has_proto(js_text: str, election: str = "256") -> dict[str, dict[str, dict[str, int]]]:
    """{MMC: {section remainder: {k: form}}} from protokoli/data.js."""
    import json

    match = re.search(r"HAS_PROTO = (\{.*\});?\s*$", js_text, re.S)
    if not match:
        raise CikFormatError("HAS_PROTO not found in protokoli/data.js")
    return json.loads(match.group(1))[election]


def listed_sections(page_html: str) -> list[str]:
    """Every polling-section code a constituency page lists (processed or not)."""
    return _SECTION.findall(page_html)


def protocol_requests(code: str, forms: dict[str, int]) -> list[str] | None:
    """The `k` values to fetch for a section, from the forms it has; None for a combination this module does not read."""
    by_form = {forms[k]: k for k in sorted(forms, key=int)}
    if PAPER_FORM in by_form and len(by_form) == 1:
        return [by_form[PAPER_FORM]]
    if MACHINE_SUMMARY_FORM in by_form:
        return [by_form[MACHINE_SUMMARY_FORM]]
    if MIXED_MACHINE_FORM in by_form:
        return [by_form[MIXED_MACHINE_FORM]]                        # a mixed section's summary (33) is its whole count, paper and machine; the paper protocol (26) is a part of it
    if PAPER_SUMMARY_FORM in by_form:
        return [by_form[PAPER_SUMMARY_FORM]]
    if MIXED_PAPER_FORM in by_form and set(by_form) <= {MIXED_PAPER_FORM, 32}:
        return [by_form[MIXED_PAPER_FORM]]                          # no summary: the paper protocol is all of it
    return None


def parse_section_protocol(html: str, *, round_number: int = 1) -> tuple[dict[int, int], int]:
    """({ballot number: votes}, none-of-the-above votes) from one protocol page's candidate-distribution table."""
    start = html.find("РАЗПРЕДЕЛЕНИЕ НА ГЛАСОВЕТЕ")
    if start < 0:
        raise CikFormatError("no candidate distribution in the protocol")
    table = html[start:html.find("</table>", start)]
    votes = {int(n): int(v) for n, v in _ROW.findall(table)}
    none = _NONE_ROW.search(html)
    expected = len(votes) == 2 if round_number == 2 else len(votes) >= 20
    if not expected or not none:
        raise CikFormatError(f"{len(votes)} candidate rows and {'a' if none else 'no'} none-of-the-above row in the protocol")
    return votes, int(none.group(1))


def unit_of(code: str) -> str:
    """The municipality a section belongs to (Sofia's three constituencies are made of whole districts, so there: the district) -- the id of bulgaria_units.geojson."""
    return code[:6] if code[:2] in SOFIA_MMCS else code[:4]
