"""Angola's parties: the names, leaders, colours and portraits the map uses. Which of them are on the 2027 ballot is NOT decided here: lists are only shown before the count once the
authority has admitted them (see angolaBallot in static/js/angola.js), and during the count the official figures name the lists themselves.

Leaders as of 7 December 2026. The FNLA's leadership is disputed (two congresses in October and November 2026 each elected a president; the Constitutional Court has it), so none is
shown. A party with no freely licensed, posed photograph has no portrait.
"""
from __future__ import annotations

PHOTOS = "/static/images/leg_angola_leaders/"

# `id` is the abbreviation the Commission Nacional Eleitoral's own results use.
PARTIES = [
    {"id": "MPLA", "abbr": "MPLA", "name": "People's Movement for the Liberation of Angola", "leader": "João Lourenço", "color": "#CE0921", "photo": PHOTOS + "joao_lourenco_cut.png"},
    {"id": "UNITA", "abbr": "UNITA", "name": "National Union for the Total Independence of Angola", "leader": "Adalberto Costa Júnior", "color": "#006600",
     "photo": PHOTOS + "adalberto_costa_junior_cut.png"},
    {"id": "PRS", "abbr": "PRS", "name": "Social Renewal Party", "leader": "Benedito Daniel", "color": "#FEB40A", "photo": None},
    {"id": "FNLA", "abbr": "FNLA", "name": "National Liberation Front of Angola", "leader": None, "color": "#F8D516", "photo": None},
    {"id": "PHA", "abbr": "PHA", "name": "Humanist Party of Angola", "leader": "Florbela Malaquias", "color": "#1D1D1B", "photo": None},
    {"id": "PRA-JA", "abbr": "PRA-JA", "name": "PRA-JA Servir Angola", "leader": "Abel Chivukuvuku", "color": "#1E5AA8", "photo": None},
]

# Lists that stood in 2022 only, named as the Commission names them, with its own colours.
PREVIOUS_ONLY = [
    {"id": "CASA-CE", "abbr": "CASA-CE", "name": "Broad Convergence for the Salvation of Angola – Electoral Coalition", "leader": None, "color": "#538AC1", "photo": None},
    {"id": "APN", "abbr": "APN", "name": "National Patriotic Alliance", "leader": None, "color": "#E5A42F", "photo": None},
    {"id": "P-NJANGO", "abbr": "P-NJANGO", "name": "Nationalist Party for Justice in Angola", "leader": None, "color": "#067874", "photo": None},
]
