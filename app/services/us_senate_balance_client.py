"""Client for the real, current US Senate balance-of-power context --
the pre-2026-election composition every election-night broadcast graphic
("D 47, R 53, 35 seats up, 51 needed for control") shows before any 2026
vote is counted.

Deliberately NOT a 2026 election "result" (see CLAUDE.md's own "never
hardcode results" rule) -- it's the real, current, ALREADY-CERTIFIED
Senate composition senators were elected into in 2018/2020/2022/2024,
read fresh off English Wikipedia's own "2026 United States Senate
elections" page's real {{Infobox election}} template (confirmed live
2026-09-23) rather than hardcoded, so a real resignation/appointment/
party-switch between now and election day is picked up automatically
the next time this is fetched, same as every other Wikipedia-sourced
client in this app.

Real, confirmed-live infobox fields used here:
  seats_before1/seats_before2/seats_before4 -- each party's own real
    CURRENT seat count (Republican/Democratic/Independent) heading into
    the 2026 cycle. The 2 real independents (Bernie Sanders of Vermont,
    Angus King of Maine) caucus with the Democrats -- see the page's own
    real efn footnote on seats_before2 -- combined here into a real
    "Democratic-caucus" total the same way this app's own US map already
    treats them everywhere else, while independent-only figures are
    still returned separately for transparency.
  1data1/1data2/1data4 -- each party's own real count of the 35 seats
    that are actually up in 2026 (labeled "Seats up" by the page's own
    real "1blank = Seats up" field) -- confirmed live: 22 Republican, 13
    Democratic, 0 independent (22+13+0=35).
  majority_seats -- the real 51-seat majority threshold (not simply
    assumed as half of 100) -- see the page's own real efn footnote on
    why 51, not 50, is the real number (the Vice President's own real
    tie-breaking role only kicks in at an exact 50-50 split).

Once real 2026 results actually post to this SAME infobox (seats1/
seats_after1/etc, same "page evolves" convention as every other
Wikipedia-sourced client in this app), a later caller could read those
too -- out of scope here; this module only ever reads the real PRE-
election seats_before/1data/majority_seats fields.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ingestion.load_wikipedia_polls import fetch_wikitext

PAGE_TITLE = "2026 United States Senate elections"


def _extract_template_body(wikitext: str, template_name: str) -> str | None:
    """Same real brace-depth-aware template-body extractor as israel_
    client.py's/kazakhstan_client.py's own (see either's own docstring)
    -- reimplemented here rather than imported, matching this app's own
    established convention of each per-feature client staying self-
    contained."""
    start_m = re.search(r"\{\{\s*" + re.escape(template_name), wikitext)
    if not start_m:
        return None
    i = start_m.end()
    depth = 1
    n = len(wikitext)
    while i < n and depth > 0:
        two = wikitext[i:i + 2]
        if two == "{{":
            depth += 1
            i += 2
            continue
        if two == "}}":
            depth -= 1
            i += 2
            continue
        i += 1
    if depth != 0:
        return None
    return wikitext[start_m.end():i - 2]


def _split_template_params(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        two = text[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
            current.append(two)
            i += 2
            continue
        if two in ("}}", "]]"):
            depth = max(0, depth - 1)
            current.append(two)
            i += 2
            continue
        ch = text[i]
        if ch == "|" and depth == 0:
            parts.append("".join(current))
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    parts.append("".join(current))
    return parts


_KEYED_FIELD_NAME_RE = re.compile(r"^\s*(\w+?)(\d+)\s*=\s*(.*)$", re.S)


def _parse_keyed_fields(block: str) -> dict[str, dict[int, str]]:
    fields: dict[str, dict[int, str]] = {}
    for param in _split_template_params(block):
        m = _KEYED_FIELD_NAME_RE.match(param)
        if not m:
            continue
        key, idx, value = m.group(1), int(m.group(2)), m.group(3).strip()
        fields.setdefault(key, {})[idx] = value
    return fields


def _parse_plain_fields(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for param in _split_template_params(block):
        m = re.match(r"^\s*([a-zA-Z_]+)\s*=\s*(.*)$", param, re.S)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def _strip_wikilink(text: str) -> str:
    text = re.sub(r"\{\{efn[^}]*\}\}", "", text, flags=re.S)
    text = re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text)
    return text.strip()


def _parse_int(text: str) -> int | None:
    text = re.sub(r"\{\{efn[^}]*\}\}", "", text or "", flags=re.S).strip()
    m = re.search(r"-?\d+", text)
    return int(m.group(0)) if m else None


@dataclass(frozen=True)
class SenateBalance:
    total_seats: int
    seats_up: int
    majority_seats: int
    republican_before: int
    republican_up: int
    democratic_before: int  # real Democratic-only (excludes independents)
    democratic_up: int
    independent_before: int
    independent_up: int

    @property
    def democratic_caucus_before(self) -> int:
        return self.democratic_before + self.independent_before

    @property
    def democratic_caucus_up(self) -> int:
        return self.democratic_up + self.independent_up

    @property
    def republican_not_up(self) -> int:
        return self.republican_before - self.republican_up

    @property
    def democratic_caucus_not_up(self) -> int:
        return self.democratic_caucus_before - self.democratic_caucus_up


def party_columns(parties: dict[int, str]) -> tuple[int, int, int] | None:
    """(Republican, Democratic, independent) column numbers from an election infobox's partyN fields; None unless both major parties are each named once.
    The independent column is 0 (no such field) when the infobox has none."""
    found = {name: [i for i, value in parties.items() if name in value.lower()] for name in ("republican", "democratic", "independent")}
    if len(found["republican"]) != 1 or len(found["democratic"]) != 1:
        return None
    return found["republican"][0], found["democratic"][0], (found["independent"] or [0])[0]


def parse_senate_balance(wikitext: str) -> SenateBalance | None:
    body = _extract_template_body(wikitext, "Infobox election")
    if not body:
        return None
    fields = _parse_keyed_fields(body)
    plain = _parse_plain_fields(body)

    seats_before = fields.get("seats_before", {})
    seats_up = fields.get("1data", {})
    # Which column is which party is read from the infobox's own party1/party2/party4: after the election the page lists the winner first,
    # so a fixed order swapped the two parties' seats (the bar then read 55-45 instead of 56-44).
    column = party_columns(fields.get("party", {}))
    if column is None:
        return None
    republican, democratic, independent = column
    republican_before = _parse_int(seats_before.get(republican, ""))
    democratic_before = _parse_int(seats_before.get(democratic, ""))
    independent_before = _parse_int(seats_before.get(independent, "")) or 0
    republican_up = _parse_int(seats_up.get(republican, ""))
    democratic_up = _parse_int(seats_up.get(democratic, ""))
    independent_up = _parse_int(seats_up.get(independent, "")) or 0
    total_up = _parse_int(re.sub(r"\{\{efn.*", "", plain.get("seats_for_election", ""), flags=re.S))
    majority = _parse_int(re.sub(r"\{\{efn.*", "", plain.get("majority_seats", ""), flags=re.S))

    if None in (republican_before, democratic_before, republican_up, democratic_up, total_up, majority):
        return None

    # The page can count the two independents inside the Democrats' figure and list them again in their own column (December 2026: 47 + 53 + 2). The Senate has
    # 100 seats: take them out of the Democrats' own figure then, and publish nothing if the columns still add up to more.
    if republican_before + democratic_before + independent_before > 100:
        democratic_before -= independent_before
        democratic_up -= independent_up
    if republican_before + democratic_before + independent_before > 100:
        return None

    return SenateBalance(
        total_seats=republican_before + democratic_before + independent_before,
        seats_up=total_up,
        majority_seats=majority,
        republican_before=republican_before,
        republican_up=republican_up,
        democratic_before=democratic_before,
        democratic_up=democratic_up,
        independent_before=independent_before,
        independent_up=independent_up,
    )


def fetch_senate_balance() -> SenateBalance | None:
    wikitext = fetch_wikitext(PAGE_TITLE)
    if wikitext is None:
        return None
    return parse_senate_balance(wikitext)
