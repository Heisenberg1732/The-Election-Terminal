"""Latvia's 15th Saeima election (3 October 2026): parsers for the Central Election Commission's (CVK, cvk.lv) own
published results and for the party/leader table on Wikipedia.

Results: cvk.lv publishes the full count as static JSON (the same files its results page draws from):
  /data/rezultati/latest.json                                       national totals, per-party and per-constituency results
  /data/rezultati/apgabali/<constituency>/novadi.json               every municipality (novads / republic city) in a constituency,
                                                                    plus "Ārvalstis" (voters abroad, counted in Rīga)
  /data/rezultati/apgabali/<constituency>/kandidati.json            every candidate of every list with their individual votes
Per-municipality results exist for all 42 municipalities, so this map has the same three levels as the US one (country ->
constituency -> municipality); nothing here is statewide-only. Polling-station results (.../novadi/<code>/iecirkni.json) also
exist but are not used: no polling-station boundaries are published.

The 100 seats are elected by open-list proportional representation in five constituencies. A list's seats in a constituency go
to its candidates with the most votes (list votes + "for" marks - "against" marks, which is the `votes` figure in kandidati.json),
so the elected candidates are the top `seats` entries of each list -- checked against Wikipedia's elected-members table (exact
match for Latgale), and no candidate is elected twice.

Leaders: each party's label is its prime-ministerial candidate where it named one, otherwise its leader, as in Wikipedia's party
overview table (which also supplies the English name and the condensed abbreviation).
"""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass

import requests

BASE_URL = "https://www.cvk.lv/data/rezultati"
SOURCE_URL = "https://www.cvk.lv/saeima-2026-rezultati"
WIKIPEDIA_PAGE = "2026 Latvian parliamentary election"
WIKIPEDIA_2022_PAGE = "2022 Latvian parliamentary election"
# The 2022 table heads some lists with a shorter abbreviation than the 2026 article uses.
ABBR_2022 = {"S!": "ST!", "P": "PRO"}
WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/2026_Latvian_parliamentary_election"
CONSTITUENCIES = ("riga", "vidzeme", "latgale", "kurzeme", "zemgale")
ABROAD_UNIT_CODE = "0200"   # "Ārvalstis": voters abroad, counted in the Rīga constituency
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}


def fetch_json(path: str) -> dict:
    """GET BASE_URL + path as JSON (retrying a few times; the CVK site is occasionally slow)."""
    last: Exception | None = None
    for attempt in range(4):
        try:
            resp = requests.get(f"{BASE_URL}{path}", headers=HEADERS, timeout=90)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:   # noqa: BLE001 -- retried, then re-raised below
            last = exc
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"could not fetch {path}: {last}")


def norm(text: str) -> str:
    """Lower-case, diacritics and punctuation removed: how Latvian party names are compared."""
    stripped = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "", stripped)


# ---------------------------------------------------------------------------------------------------------------------------
# Wikipedia: parties, abbreviations, leaders
# ---------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class WikiParty:
    abbr: str                 # "AS", "LPV", "SV–AJ"
    name: str                 # English name, "United List"
    latvian_name: str         # "Apvienotais saraksts"
    person: str | None        # display name of the PM candidate, else the leader
    person_title: str | None  # Wikipedia article title for that person (None when they have no article)
    seats_2022: int | None    # seats the same list won in 2022 as the table gives them (None: the party did not exist)


_ATTRS = re.compile(r'^\|\s*((?:\w+="[^"]*"\s*)+)\|(?!\|)(.*)$')


def _cell(line: str) -> tuple[str, dict[str, str]]:
    """(content, attributes) of one `| ...` wikitext table cell line."""
    m = _ATTRS.match(line)
    if m:
        return m.group(2).strip(), dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
    return line[1:].strip(), {}


def _link_text(raw: str) -> str:
    raw = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>|\{\{efn[^}]*\}\}|<small>.*?</small>", "", raw, flags=re.S)
    raw = raw.split("<br")[0]
    raw = re.sub(r"\{\{ill\|([^|}]+)[^}]*\}\}", r"\1", raw)   # {{ill|English title|lv|...}}: an interlanguage link
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", raw)
    if m:
        return (m.group(2) or m.group(1)).strip()
    return re.sub(r"\{\{[^}]*\}\}|'''|''|\[\[|\]\]|<[^>]*>", "", raw).strip()


def _person(raw: str) -> tuple[str | None, str | None]:
    """(display name, article title or None) of the first person in a table cell; (None, None) for an empty cell."""
    raw = raw.split("<br")[0]
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", raw)
    if m:
        return (m.group(2) or m.group(1)).strip(), m.group(1).strip()
    plain = re.sub(r"\{\{[^}]*\}\}|'''|''|<[^>]*>", "", raw).strip()
    return (plain or None), None


def parse_overview(wikitext: str) -> list[WikiParty]:
    """The "Parties > Overview" table: one WikiParty per contesting list, in table order."""
    start = wikitext.find("=== Overview ===")
    end = wikitext.find("=== Party candidates ===")
    if start < 0 or end < 0:
        return []
    section = wikitext[start:end]
    table = section[section.find("{|"): section.rfind("|}") + 2]
    parties: list[WikiParty] = []
    for row in re.split(r"\n\|-[^\n]*\n", table):
        lines = [ln for ln in row.split("\n") if ln.startswith("|") and not ln.startswith("|}")]
        if not lines or not re.search(r"^! style=", row, re.M):
            continue
        cells = [_cell(ln) for ln in lines]
        if len(cells) < 5 or not re.fullmatch(r"'''.+'''", cells[0][0]):
            continue
        abbr = cells[0][0].strip("'")
        name = _link_text(cells[1][0])
        latvian = re.search(r"<small>''(.*?)''</small>", cells[1][0])
        pm_text, pm_attrs = cells[3]
        person, title = _person(pm_text)
        if person is None and len(cells) > 4:   # no PM candidate: the party leader
            person, title = _person(cells[4][0])
        seats22 = re.search(r"Composition bar\|(\d+)\|", cells[-2][0])
        parties.append(WikiParty(abbr, name, latvian.group(1).strip() if latvian else name, person, title,
                                 int(seats22.group(1)) if seats22 else None))
    return parties


def match_parties(cvk_parties: list[dict], wiki_parties: list[WikiParty]) -> dict[int, WikiParty]:
    """{CVK list number: WikiParty}, matched on the party's Latvian name (contained in the list's registered name).
    Raises when a list matches none or several, so a renamed party can never be silently mislabelled."""
    out: dict[int, WikiParty] = {}
    for p in cvk_parties:
        key = norm(p["name"])
        hits = [w for w in wiki_parties if norm(w.latvian_name) and norm(w.latvian_name) in key]
        if len(hits) != 1:
            raise ValueError(f"list {p['listNumber']} {p['name']!r} matches {len(hits)} Wikipedia parties")
        out[p["listNumber"]] = hits[0]
    return out


# ---------------------------------------------------------------------------------------------------------------------------
# CVK results
# ---------------------------------------------------------------------------------------------------------------------------
def elected_candidates(kandidati: dict, seats_by_list: dict[int, int]) -> dict[int, list[dict]]:
    """{list number: [{name, votes}, ...]}: the `seats` candidates with the most votes on each list that won seats."""
    out: dict[int, list[dict]] = {}
    for lst in kandidati.get("saraksti", []):
        n = seats_by_list.get(lst["listNumber"], 0)
        if n:
            ranked = sorted(lst["kandidati"], key=lambda c: -c["votes"])
            out[lst["listNumber"]] = [{"name": c["name"], "votes": c["votes"]} for c in ranked[:n]]
    return out


def party_votes(parties: list[dict]) -> list[dict]:
    """[{listNumber, votes, pct}] from a CVK parties array, sorted by votes (descending)."""
    return sorted(({"listNumber": p["listNumber"], "votes": p["votes"], "pct": p["percentage"]} for p in parties),
                  key=lambda p: -p["votes"])


CONSTITUENCY_BY_NAME = {"Riga": "riga", "Vidzeme": "vidzeme", "Latgale": "latgale", "Zemgale": "zemgale", "Kurzeme": "kurzeme"}


def parse_2022_constituency_seats(wikitext: str) -> dict[str, dict[str, int]]:
    """{constituency id: {party abbreviation: seats won in 2022}} from the 2022 article's "Seat distribution" table. A list that won
    nothing in a constituency has an empty cell (0)."""
    i = wikitext.find("=== Seat distribution ===")
    j = wikitext.find("===List of elected Deputies===", i)
    section = wikitext[i:j] if i >= 0 and j > i else ""
    from app.services.france_polling_client import parse_grid

    grid = parse_grid(section[section.find("{|"): section.rfind("|}") + 2])
    header = next((cells for is_h, cells in grid if is_h and any("[[" in c for c in cells)), None)
    if header is None:
        return {}
    abbrs = [ABBR_2022.get(a, a) for a in (re.search(r"\|([^\]|]+)\]\]", c).group(1) if re.search(r"\|([^\]|]+)\]\]", c) else None for c in header[1:-1])]
    out: dict[str, dict[str, int]] = {}
    for is_h, cells in grid:
        name = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", cells[0]).strip("' ") if cells else ""
        if is_h or name not in CONSTITUENCY_BY_NAME or len(cells) < len(abbrs) + 2:
            continue
        out[CONSTITUENCY_BY_NAME[name]] = {a: int(re.sub(r"[^\d]", "", c) or 0) for a, c in zip(abbrs, cells[1:1 + len(abbrs)]) if a}
    return out
