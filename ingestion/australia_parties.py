"""Display colours for Australian parties, keyed by the AEC's own party
abbreviation (PartyAb in its downloads). Colours are presentation only; the
party identities and names come from the AEC data. Parties not listed get the
neutral OTHER colour, independents their own grey."""
from __future__ import annotations

import re

COLORS = {
    "ALP": "#E13940",   # Labor
    "LP": "#1C4F9C",    # Liberal
    "LNP": "#0E73B8",   # Liberal National (Queensland)
    "NP": "#4C9A3D",    # The Nationals
    "CLP": "#E59A1F",   # Country Liberal (Northern Territory)
    "GRN": "#10A34A",   # Greens
    "ON": "#F36F21",    # One Nation
    "KAP": "#9E1B32",   # Katter's Australian Party
    "XEN": "#D9A400",   # Centre Alliance
    "IND": "#7A7A7A",   # Independent
    "CYA": "#5B3A8C",   # Trumpet of Patriots
    "FFP": "#7A1F5C",   # Family First
    "HMP": "#2F8F83",   # Legalise Cannabis
    "LTP": "#C9A227",   # Libertarian
    "GRPF": "#8A5A2B",  # Gerard Rennick People First
}
OTHER = "#9AA0A6"

# Display names where the AEC records branch/state-registered variants
NAMES = {
    "ALP": "Australian Labor Party",
    "LP": "Liberal Party",
    "LNP": "Liberal National Party",
    "NP": "National Party",
    "CLP": "Country Liberal Party",
    "GRN": "Australian Greens",
    "ON": "Pauline Hanson's One Nation",
    "IND": "Independent",
}


def color(party_ab: str) -> str:
    return COLORS.get(party_ab, OTHER)


# Victorian Electoral Commission party names (as printed on its results pages) ->
# (party id, colour). Matched by a case-insensitive prefix; anything else is
# shown with the neutral OTHER colour under its own printed name.
VIC_PARTIES = [
    ("the greens", "GRN", COLORS["GRN"]),
    ("one nation victoria", "ONP", COLORS["ON"]),
    ("libertarian", "LDP", "#E8A200"),
    ("australian labor party", "ALP", COLORS["ALP"]),
    ("liberal democrats", "LDP", "#E8A200"),
    ("liberal", "LIB", COLORS["LP"]),
    ("the nationals", "NAT", COLORS["NP"]),
    ("national party", "NAT", COLORS["NP"]),
    ("australian greens", "GRN", COLORS["GRN"]),
    ("victorian socialists", "VS", "#B5171E"),
    ("animal justice", "AJP", "#E0A020"),
    ("family first", "FFP", COLORS["FFP"]),
    ("freedom party", "FRE", "#6A4C93"),
    ("pauline hanson", "ONP", COLORS["ON"]),
    ("labour dlp", "DLP", "#A04030"),
    ("shooters", "SFF", "#8A6D1D"),
    ("legalise cannabis", "LCP", COLORS["HMP"]),
    ("independent", "IND", COLORS["IND"]),
]


def vic_party(name: str) -> tuple[str, str]:
    low = (name or "independent").strip().lower()
    for prefix, pid, col in VIC_PARTIES:
        if low.startswith(prefix):
            return pid, col
    return (re.sub(r"[^A-Z]", "", name.upper())[:4] or "OTH"), OTHER
