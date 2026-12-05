"""The Gambia's presidential election of 5 December 2026: who is on the ballot, and the seven administrative areas the Independent Electoral Commission counts by.

Names, ballot order and parties are the ones the Commission's ballot carries, as published with The Standard's results file (whose candidate ids the live
feed uses). Ansu Sanneh (withdrew 18 November) and Modou Lamin Sima (withdrew 24 November) are not on the ballot. Photos come only from the reviewed
portrait manifest; a candidate without one shows the standard placeholder.
"""
from __future__ import annotations

ELECTION_DATE = "2026-12-05"
# Polls: 08:00-17:00, Africa/Banjul (GMT all year).
POLLS_CLOSE = "2026-12-05T17:00:00+00:00"

CANDIDATES = [
    {"id": "isatou-touray", "ballot": 1, "name": "Isatou Touray", "party": "Independent", "partyShort": "IND", "color": "#7B3F98"},
    {"id": "talib-ahmed-bensouda", "ballot": 2, "name": "Talib Ahmed Bensouda", "party": "Unite for Nation, Integrity, Transformation and Equality", "partyShort": "UNITE", "color": "#E4572E"},
    {"id": "ousainu-darboe", "ballot": 3, "name": "Ousainou Darboe", "party": "United Democratic Party", "partyShort": "UDP", "color": "#E8B004"},
    {"id": "adama-barrow", "ballot": 4, "name": "Adama Barrow", "party": "National People's Party", "partyShort": "NPP", "color": "#1F4E9C", "incumbent": True},
    {"id": "ebrima-tabora-manneh", "ballot": 5, "name": "Ebrima Tabora Manneh", "party": "People's Alliance Party", "partyShort": "PAP", "color": "#2E8B57"},
    {"id": "lamin-j-darbo", "ballot": 6, "name": "Lamin J. Darbo", "party": "Independent", "partyShort": "IND", "color": "#8C5A3C"},
    {"id": "almameh-gibba", "ballot": 7, "name": "Almameh Gibba", "party": "Independent", "partyShort": "IND", "color": "#C2185B"},
]

# The Commission's seven administrative areas, with the local-government names people also use.
AREAS = {
    "banjul": "Banjul",
    "kanifing": "Kanifing",
    "brikama": "Brikama (West Coast)",
    "kerewan": "Kerewan (North Bank)",
    "mansakonko": "Mansakonko (Lower River)",
    "janjanbureh": "Janjanbureh (Central River)",
    "basse": "Basse (Upper River)",
}

# The 2021 election (4 December 2021), as the 2021 columns of the Commission's results sheet name them.
PREVIOUS_CANDIDATES = [
    {"id": "barrow", "name": "Adama Barrow", "partyShort": "NPP", "color": "#1F4E9C"},
    {"id": "darboe", "name": "Ousainou Darboe", "partyShort": "UDP", "color": "#E8B004"},
    {"id": "faal", "name": "Essa Faal", "partyShort": "IND", "color": "#9E9E9E"},
    {"id": "jammeh", "name": "Abdoulie Ebrima Jammeh", "partyShort": "NUP", "color": "#6D6D6D"},
    {"id": "kandeh", "name": "Mama Kandeh", "partyShort": "GDC", "color": "#2E7D32"},
    {"id": "sallah", "name": "Halifa Sallah", "partyShort": "PDOIS", "color": "#C62828"},
]
