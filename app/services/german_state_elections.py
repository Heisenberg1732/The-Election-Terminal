"""The five German state elections of 2027 -- the one list the builder, the polling reader, the polling pages and the tests share.

Dates as the Federal Returning Officer publishes them (https://www.bundeswahlleiterin.de/service/wahltermine.html, read 2026-12-08). The map script keeps the
same dates in GERMANY_STATE_ELECTION_DATES_2027 (the election calendar reads them there); tests/test_germany_2027.py holds the two together.
"""
from __future__ import annotations

YEAR = 2027

# slug: the file name part; state_id: the NUTS-1 id germany_states.geojson uses; name: as the map names it; article: the English Wikipedia page with the polls.
STATES = (
    {"slug": "schleswig_holstein", "state_id": "DEF", "name": "Schleswig-Holstein", "name_en": "Schleswig-Holstein", "chamber": "Landtag",
     "date": "2027-04-18", "article": "2027 Schleswig-Holstein state election"},
    {"slug": "saarland", "state_id": "DEC", "name": "Saarland", "name_en": "Saarland", "chamber": "Landtag",
     "date": "2027-04-18", "article": "2027 Saarland state election"},
    {"slug": "nordrhein_westfalen", "state_id": "DEA", "name": "Nordrhein-Westfalen", "name_en": "North Rhine-Westphalia", "chamber": "Landtag",
     "date": "2027-04-25", "article": "2027 North Rhine-Westphalia state election"},
    {"slug": "bremen", "state_id": "DE5", "name": "Bremen", "name_en": "Bremen", "chamber": "Bürgerschaft",
     "date": "2027-05-30", "article": "2027 Bremen state election"},
    {"slug": "niedersachsen", "state_id": "DE9", "name": "Niedersachsen", "name_en": "Lower Saxony", "chamber": "Landtag",
     "date": "2027-09-26", "article": "2027 Lower Saxony state election"},
)


def key_of(state: dict) -> str:
    return f"germany_{state['slug']}"


def polling_events() -> list[dict]:
    """The state elections in the shape of a legislative-manifest event, for the shared polling page and APIs. A state is reached by its key only
    (parent "DEU"), never as Germany's national election."""
    return [{"key": key_of(s), "iso3": "DEU", "parent": "DEU", "country": f"{s['name_en']}, Germany", "title": f"{YEAR} State Election",
             "chamber": s["chamber"], "worldYear": YEAR, "polls": True} for s in STATES]
