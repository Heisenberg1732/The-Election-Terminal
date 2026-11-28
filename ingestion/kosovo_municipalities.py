"""Kosovo and Metohija's municipalities for the Serbia map.

Boundaries: geoBoundaries' Kosovo level-2 file (38 municipalities, derived from
OpenStreetMap). Names: Albanian and Serbian names from English Wikipedia's
"Municipalities of Kosovo" table.

RIK (Serbia's Republic Electoral Commission) reports 22 units for voters
registered in Kosovo and Metohija, under Serbian names. Each is matched to a
boundary municipality by that name, with these exceptions, which the map joins
into one shape because RIK counts them as one unit:
  - Kosovska Mitrovica = Mitrovica + North Mitrovica (North Mitrovica was
    established in 2013, previously part of Mitrovica -- Wikipedia)
  - Prizren = Prizren + Mamusha (Mamusha was split from Prizren in 2008)
  - Vitina = Viti + Klokot (Klokot was part of Viti until 2010)
  - Kosovska Kamenica = Kamenica + Ranilug (Ranilug was part of Kamenica until 2010)
RIK's "Gora" unit is the municipality of Dragash (Dragaš), where the Gora region
lies.

Gračanica and Parteš also came out of older municipalities, but no source
checked says which one RIK counts them under, so they are left as shapes with no
RIK unit, like the twelve municipalities (Deçan, Drenas, Gjakova, Han i Elezit,
Junik, Kaçanik, Malisheva, Podujeva, Shtime, Suhareka, Gračanica, Parteš) that
RIK lists no unit for: they show as "no result" and never carry numbers.
"""
from __future__ import annotations

# geoBoundaries shape name (without "Municipality of ") -> (Albanian, Serbian)
NAMES = {
    "Deçan": ("Deçan", "Dečani"),
    "Dragash": ("Dragash", "Dragaš"),
    "Drenas": ("Drenas", "Glogovac"),
    "Ferizaj": ("Ferizaj", "Uroševac"),
    "Fushë Kosovë": ("Fushë Kosovë", "Kosovo Polje"),
    "Gjakova": ("Gjakova", "Đakovica"),
    "Gjilan": ("Gjilan", "Gnjilane"),
    "Gracanica": ("Graçanicë", "Gračanica"),
    "Han i Elezit": ("Hani i Elezit", "Elez Han"),
    "Istog": ("Istog", "Istok"),
    "Junik": ("Junik", "Junik"),
    "Kamenica": ("Kamenica", "Kosovska Kamenica"),
    "Kaçanik": ("Kaçanik", "Kačanik"),
    "Klina": ("Klina", "Klina"),
    "Kllokot": ("Kllokot", "Klokot"),
    "Leposaviq": ("Leposaviq", "Leposavić"),
    "Lipjan": ("Lipjan", "Lipljan"),
    "Malisheva": ("Malisheva", "Mališevo"),
    "Mamusha": ("Mamusha", "Mamuša"),
    "Mitrovica": ("Mitrovica", "Kosovska Mitrovica"),
    "North Mitrovica": ("North Mitrovica", "Severna Kosovska Mitrovica"),
    "Novobërdë": ("Novobërdë", "Novo Brdo"),
    "Obiliq": ("Obiliq", "Obilić"),
    "Partesh": ("Partesh", "Parteš"),
    "Peja": ("Peja", "Peć"),
    "Podujeva": ("Podujevë", "Podujevo"),
    "Pristina": ("Prishtinë", "Priština"),
    "Prizren": ("Prizren", "Prizren"),
    "Rahovec": ("Rahovec", "Orahovac"),
    "Ranillug": ("Ranillug", "Ranilug"),
    "Shtime": ("Shtime", "Štimlje"),
    "Shtërpcë": ("Shtërpcë", "Štrpce"),
    "Skenderaj": ("Skenderaj", "Srbica"),
    "Suhareka": ("Suhareka", "Suva Reka"),
    "Viti": ("Viti", "Vitina"),
    "Vushtrri": ("Vushtrri", "Vučitrn"),
    "Zubin Potok": ("Zubin Potok", "Zubin Potok"),
    "Zveçan": ("Zveçan", "Zvečan"),
}

# RIK unit (folded Serbian name, see serbia_names.fold_key) -> boundary shapes
RIK_UNIT_SHAPES = {
    "vitina": ["Viti", "Kllokot"],
    "vucitrn": ["Vushtrri"],
    "gnjilane": ["Gjilan"],
    "gora": ["Dragash"],
    "zvecan": ["Zveçan"],
    "zubinpotok": ["Zubin Potok"],
    "istok": ["Istog"],
    "klina": ["Klina"],
    "kosovopolje": ["Fushë Kosovë"],
    "kosovskakamenica": ["Kamenica", "Ranillug"],
    "kosovskamitrovica": ["Mitrovica", "North Mitrovica"],
    "leposavic": ["Leposaviq"],
    "lipljan": ["Lipjan"],
    "novobrdo": ["Novobërdë"],
    "obilic": ["Obiliq"],
    "orahovac": ["Rahovec"],
    "pec": ["Peja"],
    "prizren": ["Prizren", "Mamusha"],
    "pristina": ["Pristina"],
    "srbica": ["Skenderaj"],
    "urosevac": ["Ferizaj"],
    "strpce": ["Shtërpcë"],
}
