"""Parties tracked on Spain's polling pages: short display name, the English
Wikipedia article its polling-table column links to, colour, leader and
leader photo.

Colours are Wikipedia's own {{party color}} values for each party's article.
Leaders are the party's own infobox head on English Wikipedia (the election
infobox's lead candidate for the five parties it lists: PP, PSOE, Vox, ERC,
Junts). Sumar's infobox lists its leader as vacant, so it has no leader/photo
rather than a guess. Photos are the lead images of each leader's article
(Wikimedia Commons), cropped square; Cristina Ibarrola (UPN) has no lead
image on Wikipedia, so UPN falls back to the generic placeholder.
"""
from __future__ import annotations

_DIR = "/static/images/spain_candidates/"

SPAIN_PARTIES = [
    {"name": "PP", "full": "People's Party", "target": "People's Party (Spain)", "color": "#1D84CE", "leader": "Alberto Núñez Feijóo", "photo": "alberto_nunez_feijoo"},
    {"name": "PSOE", "full": "Spanish Socialist Workers' Party", "target": "Spanish Socialist Workers' Party", "color": "#EF1C27", "leader": "Pedro Sánchez", "photo": "pedro_sanchez"},
    {"name": "Vox", "full": "Vox", "target": "Vox (political party)", "color": "#63BE21", "leader": "Santiago Abascal", "photo": "santiago_abascal"},
    # Broad Front (Frente Amplio), formed 21 February 2026 as Sumar's successor; its infobox leader is Ada Colau and
    # names vermilion #EE3500 as one of its two colours (no photo yet: placeholder).
    {"name": "FA", "full": "Broad Front", "target": "Broad Front (Spain)", "color": "#EE3500", "leader": "Ada Colau", "photo": None},
    {"name": "Sumar", "full": "Sumar", "target": "Sumar (electoral platform)", "color": "#EF4B91", "leader": None, "photo": None},
    {"name": "ERC", "full": "Republican Left of Catalonia", "target": "Republican Left of Catalonia", "color": "#FFB232", "leader": "Gabriel Rufián", "photo": "gabriel_rufian"},
    {"name": "Junts", "full": "Together for Catalonia", "target": "Together for Catalonia (2020)", "color": "#00C7AE", "leader": "Míriam Nogueras", "photo": "miriam_nogueras"},
    {"name": "EH Bildu", "full": "EH Bildu", "target": "EH Bildu", "color": "#00AC8E", "leader": "Arnaldo Otegi", "photo": "arnaldo_otegi"},
    {"name": "PNV", "full": "Basque Nationalist Party", "target": "Basque Nationalist Party", "color": "#4AAE4A", "leader": "Aitor Esteban", "photo": "aitor_esteban"},
    {"name": "BNG", "full": "Galician Nationalist Bloc", "target": "Galician Nationalist Bloc", "color": "#ADCFEF", "leader": "Ana Pontón", "photo": "ana_ponton"},
    {"name": "CCa", "full": "Canarian Coalition", "target": "Canarian Coalition", "color": "#FFD700", "leader": "Fernando Clavijo", "photo": "fernando_clavijo"},
    {"name": "UPN", "full": "Navarrese People's Union", "target": "Navarrese People's Union", "color": "#00599B", "leader": "Cristina Ibarrola", "photo": None},
    {"name": "Adelante", "full": "Adelante Andalucía", "target": "Adelante Andalucía (2021)", "color": "#24C87E", "leader": "José Ignacio García", "photo": "jose_ignacio_garcia"},
    {"name": "Podemos", "full": "Podemos", "target": "Podemos (Spanish political party)", "color": "#9269F5", "leader": "Ione Belarra", "photo": "ione_belarra"},
    {"name": "SALF", "full": "Se Acabó La Fiesta", "target": "Se Acabó La Fiesta", "color": "#785A46", "leader": "Alvise Pérez", "photo": "alvise_perez"},
    {"name": "Aliança", "full": "Catalan Alliance", "target": "Catalan Alliance", "color": "#064A81", "leader": "Sílvia Orriols", "photo": "silvia_orriols"},
]

BY_TARGET = {p["target"]: p for p in SPAIN_PARTIES}
# The polling table links some columns to a differently-disambiguated title.
BY_TARGET["EH Bildu (2023)"] = BY_TARGET["EH Bildu"]
BY_TARGET["Podemos (Spanish political party, 2022)"] = BY_TARGET["Podemos (Spanish political party)"]


def photo_url(party: dict) -> str | None:
    from ingestion import portrait_manifest

    approved = portrait_manifest.canonical_for(party.get("leader"))      # an approved processed cutout wins over the legacy opaque photo
    if approved:
        return approved
    return f"{_DIR}{party['photo']}.jpg" if party.get("photo") else None
