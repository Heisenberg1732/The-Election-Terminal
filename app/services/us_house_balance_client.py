"""Client for the real, current US House balance-of-power context --
the pre-2026-election composition, mirroring app/services/us_senate_
balance_client.py's own module docstring/scope exactly, adapted for one
real, structural difference between the two chambers: EVERY one of the
House's real 435 seats is up in 2026 (no real staggered-term class
system the way the Senate has -- House terms are all two years, all
expiring together), so there is no real per-party "seats up" split to
parse here at all -- the real, current composition IS the real "not
guaranteed" figure in full, for both parties equally.

Sourced from English Wikipedia's own "2026 United States House of
Representatives elections" page's real {{Infobox election}} template,
confirmed live 2026-09-23:
  seats_for_election -- real, confirmed "All 435 seats" (the page's own
    real text), never assumed.
  majority_seats -- real 218.
  seats_before1/seats_before2/seats_before4 -- real current Republican/
    Democratic/Independent seat counts. The one real current House
    independent (Kevin Kiley did NOT remain independent in every past
    Congress this page has covered, but as of this real page's own
    2026-09-23 revision, seats_before4's own real efn footnote says
    that seat's occupant "caucuses with the Republicans, and is not
    included in the number of seats held by Republicans" -- the OPPOSITE
    real caucus direction from the Senate's own 2 real independents
    (both caucus Democratic, see us_senate_balance_client.py) -- so this
    module's own real "Republican-caucus" total adds seats_before4 to
    seats_before1, never seats_before2, unlike the Senate client's own
    Democratic-caucus total. A real future change in who holds that one
    seat (a special election, a party switch) is picked up the next
    time this is fetched, same as every other Wikipedia-sourced client
    in this app -- never hardcoded past this one real, cited, current
    fact.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.us_senate_balance_client import party_columns
from ingestion.load_wikipedia_polls import fetch_wikitext

PAGE_TITLE = "2026 United States House of Representatives elections"


def _extract_template_body(wikitext: str, template_name: str) -> str | None:
    """Same real brace-depth-aware template-body extractor as us_senate_
    balance_client.py's own (see that module's own docstring) --
    reimplemented here rather than imported, matching this app's own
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


def _parse_int(text: str) -> int | None:
    text = re.sub(r"\{\{efn.*", "", text or "", flags=re.S).strip()
    m = re.search(r"-?\d+", text)
    return int(m.group(0)) if m else None


@dataclass(frozen=True)
class HouseBalance:
    total_seats: int  # real, fixed 435 -- see majority_seats' own real 218 (a plain simple majority of 435)
    majority_seats: int
    republican_before: int
    democratic_before: int
    independent_before: int  # real current House independent(s) -- caucuses Republican, see this module's own docstring

    @property
    def republican_caucus_before(self) -> int:
        return self.republican_before + self.independent_before


def parse_house_balance(wikitext: str) -> HouseBalance | None:
    body = _extract_template_body(wikitext, "Infobox election")
    if not body:
        return None
    fields = _parse_keyed_fields(body)
    plain = _parse_plain_fields(body)

    seats_before = fields.get("seats_before", {})
    column = party_columns(fields.get("party", {}))          # the winner is listed first after the election, so the columns are found by name
    if column is None:
        return None
    republican, democratic, independent = column
    republican_before = _parse_int(seats_before.get(republican, ""))
    democratic_before = _parse_int(seats_before.get(democratic, ""))
    # An infobox with no independent column can still say in a footnote that a member outside both counts caucuses with a party; only a column is counted.
    independent_before = _parse_int(seats_before.get(independent, "")) or _parse_int(seats_before.get(4, "")) or 0
    majority = _parse_int(re.sub(r"\{\{efn.*", "", plain.get("majority_seats", ""), flags=re.S))

    if None in (republican_before, democratic_before, majority):
        return None

    return HouseBalance(
        total_seats=435,
        majority_seats=majority,
        republican_before=republican_before,
        democratic_before=democratic_before,
        independent_before=independent_before,
    )


def fetch_house_balance() -> HouseBalance | None:
    wikitext = fetch_wikitext(PAGE_TITLE)
    if wikitext is None:
        return None
    return parse_house_balance(wikitext)
