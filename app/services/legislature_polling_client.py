"""Client for real, sourced pre-election polling for the upcoming national legislative elections that have an English Wikipedia polling page
(Finland, Mexico). Reuses the wikitable grid and table helpers of the Italian client / france_polling_client.

Real sources (confirmed live on 2026-10-20): "Opinion polling for the 2027 Finnish parliamentary election" ("National opinion polls", the "==== 2026 ===="
vote-share table) and "Opinion polling for the 2027 Mexican legislative election" ("Voting intention", "=== 2026 ==="). In both, a party column's header is
`[[Article|Abbrev]]`; Others / None / Undecided / Lead and the government/opposition blocks carry a rowspan or no link and are not parties. A poll row is the
fieldwork date (a `data-sort-value="YYYY-MM-DD"` cell in Finland's table, an `{{Opdrts|d1|d2|Mon|Year}}` template in Mexico's), the pollster, the sample
size, then one cell per party; a blank or dash cell is "not polled", never zero. Undecided answers are as the pollsters report them, not redistributed.
Vote intention only: nothing here is a seat projection.

Greece, Montenegro, the Northern Ireland Assembly, Alberta, Manitoba and Prince Edward Island (confirmed live on 2026-12-07) lay their tables out
differently from one another, so their columns are found from the header words (date, pollster, sample) and the party links (`parse_header_driven`).
Only the section named in LAYOUTS is read (Greece's "Scenario polls", with parties that did not yet exist, are outside it). Polls without a fieldwork
day (Fiji's single published poll gives only a month) are not used.

The five German state elections of 2027 (confirmed live on 2026-12-08) are read the same way, stopping before the "Minister-President polling" tables,
which ask about people, not parties.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.services.estonia_polling_client import header_parties, parse_field_end
from app.services.france_polling_client import _firm, _sample, parse_grid
from app.services.german_state_elections import STATES as GERMAN_STATES, key_of as german_state_key
from app.services.italy_polling_client import _num, _tables
from app.services.nsw_state_election import KEY as NSW_KEY, POLLS_ARTICLE as NSW_POLLS_ARTICLE
from ingestion.load_wikipedia_polls import clean_cell, fetch_wikitext

PAGES = {
    "finland": "Opinion polling for the 2027 Finnish parliamentary election",
    "mexico": "Opinion polling for the 2027 Mexican legislative election",
    "greece": "Opinion polling for the 2027 Greek parliamentary election",
    "montenegro": "2027 Montenegrin parliamentary election",
    "uk_ni": "2027 Northern Ireland Assembly election",
    "canada_alberta": "2027 Alberta general election",
    "canada_manitoba": "2027 Manitoba general election",
    "canada_pei": "2027 Prince Edward Island general election",
    "south_korea": "Opinion polling for the next South Korean legislative election",
}
SECTION_YEARS = (2026, 2027)

# The header-driven pages: the heading that holds the voting-intention table(s), and the table's party link -> the party's name in leg_<key>_parties.json
# where the two do not name the same article.
LAYOUTS = {
    "greece": {"section": r"Polling", "names": {
        "SYRIZA": "Coalition of the Radical Left – Progressive Alliance", "Victory (Greek political party)": 'Democratic Patriotic Popular Movement "Niki"',
        "Movement for Democracy (Greece)": "Democrats – Progressive Centre", "Greek Left Alliance": "Greek Left Alliance",
        "Hope for Democracy": "Hope for Democracy", "MeRA25": "MeRA25", "Voice of Reason (political party)": "Voice of Reason"}},
    "montenegro": {"section": r"Opinion polls", "names": {
        "Europe Now": "Europe Now! Movement", "Albanian Alternative": "ASH", "Democratic Montenegro": "Democratic Montenegro",
        "Social Democratic Party of Montenegro": "Social Democratic Party of Montenegro"},
        "colors": {"For the Future of Montenegro": "#163868", "ES": "#F04949"}},          # joint lists: the colour of their first member
    "uk_ni": {"section": r"Voting intention", "names": {"Green Party Northern Ireland": "Green Party Northern Ireland", "Aontú": "Aontú"}},
    "canada_alberta": {"section": r"Opinion polls", "names": {
        "Alberta Liberal Party": "Alberta Liberal Party", "Green Party of Alberta": "Green Party of Alberta",
        "Wildrose Loyalty Coalition": "Wildrose Loyalty Coalition", "Wildrose Independence Party of Alberta": "Wildrose Independence Party of Alberta",
        "Republican Party of Alberta": "Republican Party of Alberta"}},
    "canada_manitoba": {"section": r"Opinion polling", "names": {
        "Manitoba New Democratic Party": "New Democratic Party of Manitoba", "Keystone Party of Manitoba": "Keystone Party of Manitoba",
        "Green Party of Manitoba": "Green Party of Manitoba"}},
    "south_korea": {"section": r"2026", "names": {}},          # the year's table under "== 2026 ==": party columns are DPK, PPP, RKP, RP, PP, BIP, SDP
    "canada_pei": {"section": r"Opinion polling", "names": {
        "Prince Edward Island Liberal Party": "Liberal Party of Prince Edward Island",
        "Prince Edward Island New Democratic Party": "New Democratic Party of Prince Edward Island", "Island Party of Prince Edward Island": "Island Party"}},
}
for _state in GERMAN_STATES:
    PAGES[german_state_key(_state)] = _state["article"]
    LAYOUTS[german_state_key(_state)] = {"section": r"Opinion poll(?:s|ing)", "before": r"Minister-President",
                                         "names": {"South Schleswig Voters' Association": "South Schleswig Voter Federation"}}
PAGES[NSW_KEY] = NSW_POLLS_ARTICLE
LAYOUTS[NSW_KEY] = {"section": r"Voting intention", "before": r"Legislative Council", "names": {}}
FIRST_DATE = date(2026, 1, 1)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


@dataclass(frozen=True)
class LegislaturePoll:
    pollster: str
    field_date: date | None       # last day of fieldwork
    sample_size: int | None
    party_pct: dict[str, float]   # the party's Wikipedia article title as the column header links it -> 0-100
    source_url: str | None


def parse_date(cell: str) -> date | None:
    m = re.search(r'data-sort-value="(\d{4})-(\d{2})-(\d{2})', cell)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    plain = re.sub(r"<[^>]*>|\{\{[^}]*\}\}", " ", cell)
    m = re.search(r"(\d{1,2})\s*([A-Za-z]{3,})\.?\s*(\d{4})\s*$", plain.strip())      # "7 Sep–5 Oct 2026": the last day
    if m:
        months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
        try:
            return date(int(m.group(3)), months.index(m.group(2)[:3].lower()) + 1, int(m.group(1)))
        except ValueError:
            return None
    return parse_field_end(cell)


def _sections(wikitext: str) -> str:
    """The text of the year sections (2026, 2027) that hold the polling tables."""
    out = []
    for year in SECTION_YEARS:
        m = re.search(rf"^={{3,4}}\s*{year}[^=\n]*={{3,4}}\s*$", wikitext, re.M)
        if not m:
            continue
        nxt = re.search(r"^={2,4}[^=\n]+={2,4}\s*$", wikitext[m.end():], re.M)
        out.append(wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():])
    return "\n".join(out)


def parse_polls(wikitext: str) -> list[LegislaturePoll]:
    out: list[LegislaturePoll] = []
    for table in _tables(_sections(wikitext)):
        parties = header_parties(table)
        n = len(parties)
        if not n:
            continue
        for is_header, cells in parse_grid(table):
            if is_header or len(cells) < 3 + n:
                continue
            when = parse_date(cells[0])
            if when is None:
                continue
            pct = {title: v for (title, _abbr), c in zip(parties, cells[3:3 + n]) if (v := _num(c)) is not None}
            if not pct:
                continue
            firm, url = _firm(cells[1])
            out.append(LegislaturePoll(firm, when, _sample(cells[2]), pct, url))
    return out


def last_day(cell: str) -> date | None:
    """The last fieldwork day of a date cell: `{{opdrts|9|28|Oct|2026}}`, `{{opmdrts|28|14|Sep|2026|year}}`, "25 Nov–2 Dec 2026", "Oct 15-16, 2026".
    A cell that names no day ("Oct 2026") gives None: a day is never assumed."""
    def made(day: str, month: str, year: str) -> date | None:
        try:
            return date(int(year), _MONTHS[month[:3].lower()], int(day))
        except (ValueError, KeyError):
            return None

    m = re.search(r"\{\{\s*opm?drts\s*\|([^{}]*)\}\}", cell, re.I)
    if m:
        args = [a.strip() for a in m.group(1).split("|") if "=" not in a and a.strip().lower() != "year"]
        if len(args) >= 5 and args[3][:3].lower() in _MONTHS:        # |29|August|2|September|2026
            return made(args[2], args[3], args[4])
        return made(args[1], args[2], args[3]) if len(args) >= 4 else None
    plain = clean_cell(re.sub(r"\{\{\s*dts\s*\|([^{}|]*)\}\}", r"\1", cell)).replace("&ndash;", "–")
    found = re.findall(r"(\d{1,2})\s+([A-Za-z]{3,})\.?,?\s+(\d{4})", plain)
    if found:
        return made(*found[-1])
    found = re.findall(r"([A-Za-z]{3,})\.?\s+(?:\d{1,2}\s*[–—-]\s*)?(\d{1,2}),?\s+(\d{4})", plain)
    if found:
        month, day, year = found[-1]
        return made(day, month, year)
    return None


def _section_text(wikitext: str, heading: str, deepest: int = 4) -> str:
    """The text under one heading, down to the next heading of the same or a higher level."""
    m = re.search(rf"^(={{2,{deepest}}})\s*{heading}\s*\1\s*$", wikitext, re.M)
    if not m:
        return ""
    nxt = re.search(rf"^={{2,{len(m.group(1))}}}(?!=).*$", wikitext[m.end():], re.M)
    return wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():]


def _layout_text(wikitext: str, key: str) -> str:
    """The voting-intention section named in LAYOUTS, up to the sub-heading that layout stops before."""
    text = _section_text(wikitext, LAYOUTS[key]["section"])
    stop = LAYOUTS[key].get("before")
    return re.split(rf"^=+\s*{stop}", text, maxsplit=1, flags=re.M)[0] if stop else text


def _party_link(cell: str) -> tuple[str, str] | None:
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", cell)
    if not m or m.group(1).startswith(("List of", "Cross-community vote", "File:")) or re.search(r"general election|referendum", m.group(1), re.I):
        return None
    return m.group(1).strip(), clean_cell(re.sub(r"<[^>]*>|\{\{[^{}]*\}\}", "", m.group(2) or m.group(1)))


def table_columns(grid: list[tuple[bool, list[str]]]) -> dict:
    """Which column of a table is the date, the pollster, the sample size and each party. A party header spanning several columns (a joint list whose
    members have columns of their own below) is also returned as a group: pollsters give such a list one figure."""
    head = []
    for is_header, cells in grid:
        if not is_header:
            break
        head.append(cells)
    width = max((len(row) for row in head), default=0)
    head = [row + [""] * (width - len(row)) for row in head if len(set(row)) > 1]          # a title stretched over the whole table is not a column header
    out: dict = {"date": None, "firm": None, "sample": None, "parties": {}, "groups": [], "links": []}
    for col in range(width):
        labels = [row[col] for row in head]
        words = " ".join(clean_cell(c.replace("<br/>", " ")) for c in dict.fromkeys(labels)).lower()
        link = next((found for c in reversed(labels) if (found := _party_link(c))), None)
        if out["firm"] is None and re.search(r"pollster|polling\s+firm", words):
            out["firm"] = col
        elif out["date"] is None and re.search(r"\bdates?\b|date\(s\)|fieldwork", words):
            out["date"] = col
        elif out["sample"] is None and "sample" in words:
            out["sample"] = col
        elif link and not re.search(r"\b(?:other|lead|client|source)|\b2pp\b|two.party", words):
            out["parties"][col] = link
            out["links"] += [found for c in labels if (found := _party_link(c))]
    if head:
        top, col = head[0], 0
        while col < width:
            end = col + 1
            while end < width and top[end] == top[col]:
                end += 1
            members = [c for c in range(col, end) if c in out["parties"]]
            label = _party_link(top[col]) or (clean_cell(top[col]),) * 2
            if end - col > 1 and len(members) == end - col and label[1]:
                out["groups"].append((members, label))
            col = end
    return out


def _share(cell: str) -> float | None:
    text = clean_cell(cell).rstrip("% ").strip()
    return float(text.replace(",", ".")) if re.fullmatch(r"\d+(?:[.,]\d+)?", text) else None


def parse_header_driven(wikitext: str, key: str, today: date | None = None) -> list[LegislaturePoll]:
    page = "https://en.wikipedia.org/wiki/" + PAGES[key].replace(" ", "_")
    today = today or date.today()
    out: list[LegislaturePoll] = []
    seen: set[tuple[str, date]] = set()
    for table in _tables(_layout_text(wikitext, key)):
        grid = parse_grid(table)
        cols = table_columns(grid)
        if cols["date"] is None or cols["firm"] is None or len(cols["parties"]) < 2:
            continue
        for is_header, cells in grid:
            if is_header or len(cells) <= max(*cols["parties"], cols["date"], cols["firm"]):
                continue
            firm, url = _firm(re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>|<wbr\s*/?>", "", cells[cols["firm"]], flags=re.S))
            firm = re.sub(r"\{\{tooltip\|2=[^|]*\|([^|}]*)[^}]*\}\}", r"\1", firm)
            when = last_day(cells[cols["date"]])
            if when is None or not firm or when < FIRST_DATE or when > today or re.search(r"\belection\b", firm, re.I):
                continue
            grouped: set[int] = set()
            pct: dict[str, float] = {}
            for members, (title, _abbr) in cols["groups"]:
                if len({cells[c] for c in members}) == 1:          # one figure stretched over the joint list's columns
                    grouped.update(members)
                    if (value := _share(cells[members[0]])) is not None:
                        pct[title] = value
            for col, (title, _abbr) in cols["parties"].items():
                if col not in grouped and (value := _share(cells[col])) is not None:
                    pct[title] = value
            if len(pct) < 2 or sum(pct.values()) > 105 or (firm, when) in seen:
                continue
            seen.add((firm, when))
            cite = re.search(r"\burl\s*=\s*(https?://[^\s|}<]+)", " ".join(cells[: min(cols["parties"])]))
            sample = _sample(cells[cols["sample"]]) if cols["sample"] is not None and len(cells) > cols["sample"] else None
            out.append(LegislaturePoll(firm, when, sample, pct, url or (cite.group(1) if cite else page)))
    return out


def polls_of(key: str, wikitext: str) -> list[LegislaturePoll]:
    return parse_header_driven(wikitext, key) if key in LAYOUTS else parse_polls(wikitext)


def party_targets(wikitext: str, key: str | None = None) -> dict[str, str]:
    """{article title: header abbreviation} over the polling tables."""
    found: dict[str, str] = {}
    if key in LAYOUTS:
        for table in _tables(_layout_text(wikitext, key)):
            cols = table_columns(parse_grid(table))
            for title, abbr in [*cols["links"], *(label for _members, label in cols["groups"])]:
                found.setdefault(title, abbr)
        return found
    for table in _tables(_sections(wikitext)):
        for title, abbr in header_parties(table):
            found.setdefault(title, abbr)
    return found


def fetch_and_parse(key: str) -> list[LegislaturePoll]:
    text = fetch_wikitext(PAGES[key])
    return polls_of(key, text) if text else []
