"""Condensed party names for the Israel map and polling pages.

Several Israeli parties have long multi-word names that wrap into unreadable
vertical text in the narrow polling-table columns. These are the parties' own
common abbreviations/short forms, applied to the final JSON (keys and values
alike) so the map, the sidebar and the polls all use the same name.
"""
from __future__ import annotations

SHORT_NAMES = {
    "United Torah Judaism": "UTJ",
    "Yisrael Beiteinu": "Beiteinu",
    "Otzma Yehudit": "Otzma",
    "RZP–Zehut": "RZP",
    "Blue and White": "B&W",
    "Amcha Yisrael": "Amcha",
    "Reservists–NEP": "NEP",
    # Wikipedia's results-table spellings and the many small lists, in the abbreviation or short form each is commonly known by:
    "Religious Zionism-Zehut": "RZP",
    "Religious Zionist Party and Zehut": "RZP",
    "The Democrats": "Democrats",
    "The Reservists-New Economic": "NEP",
    "The Reservists and the Economic Party": "NEP",
    "Pirate Party of Israel": "Pirates",
    "Tzomet-Beit Yisrael": "Tzomet",
    "Sharshar for Love and Unity of the People": "Sharshar",
    "Dawn's Light, a Party for Everyone": "Dawn's Light",
    "Fixing the Electoral and Governing System": "Fixing the System",
    "The Color Black, Guarding the World of Torah": "Code Black",
    "Partnership for Everyone": "Partnership",
    "The Bible Bloc": "Bible Bloc",
    "Hakahal Party": "Hakahal",
}


def shorten(obj):
    """Recursively replace every long party name (as a dict key or a string
    value) with its short form."""
    if isinstance(obj, str):
        return SHORT_NAMES.get(obj, obj)
    if isinstance(obj, list):
        return [shorten(x) for x in obj]
    if isinstance(obj, dict):
        return {shorten(k): shorten(v) for k, v in obj.items()}
    return obj
