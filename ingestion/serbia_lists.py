"""Electoral lists for Serbia's October 25, 2026 parliamentary election, and the
lists of the previous (December 17, 2023) election.

2026: the 18 lists the Republic Electoral Commission (RIK) has declared, in
ballot order, from the "Electoral lists" table of English Wikipedia's "2026
Serbian parliamentary election" (each row cites RIK's own announcement).
Colours are Wikipedia's {{party color}} for the list's lead party, or the
colour the table itself gives the list. `leader` is the list's ballot carrier
as the table gives it (None where it says there is none). `minority` marks the
national minority lists, which are exempt from the 3% threshold.

2023: the numbers and short names of the previous election's 18 lists, in RIK's
ballot order (RIK's results API uses these numbers), for the "previous result"
shown per municipality. Lists with no colour here (small lists that never led a
municipality) are drawn grey.

Photos are the lead images of each leader's English Wikipedia article.
"""
from __future__ import annotations

_PHOTO_DIR = "/static/images/serbia_candidates/"

# number, short name, full ballot name, ballot carrier, photo, colour, minority
# The Student List's ballot name carries nobody: its row shows the person it put forward for prime minister (Dejan Šoškić, 23 December 2026).
_LISTS_2026 = [
    (1, "SNS", "Aleksandar Vučić – United Serbia", "Aleksandar Vučić", "aleksandar_vucic", "#242970", False),
    (2, "SPS", "Ivica Dačić – Factor of Stability!", "Ivica Dačić", "ivica_dacic", "#EB1B23", False),
    (3, "Student List", "Student List – Students Are Winning", "Dejan Šoškić", None, "#A81A32", False),
    (4, "SDP–CDP", "Rasim Ljajić – Humane (SDP–CDP)", "Rasim Ljajić", "rasim_ljajic", "#FE6631", True),
    (5, "SVM", "Alliance of Vojvodina Hungarians – Dr. Bálint Pásztor", "Bálint Pásztor", "balint_pasztor", "#00732B", True),
    (6, "SPP", "Usame Zukorlić (SPP) Movement for Unification", "Usame Zukorlić", "usame_zukorlic", "#16321B", True),
    (7, "Russian Party", "Russian Party – Serbia into BRICS – Slobodan Nikolić", "Slobodan Nikolić", "slobodan_nikolic", "#0D3B66", True),
    (8, "NADA", "Authentic Right – Dr. Miloš Jovanović", "Miloš Jovanović", "milos_jovanovic", "#616264", False),
    (9, "European Serbia", "European Serbia – Marinika Tepić – Zdravko Ponoš", "Marinika Tepić & Zdravko Ponoš", "marinika_tepic", "#14458C", False),
    (10, "SDA Sandžaka", "SDA Sandžaka – Protectors of Sandžak", "Sulejman Ugljanin", None, "#069443", True),
    (11, "PSS–BK", "Bogoljub Karić – Strength of Serbia Movement – BK", "Bogoljub Karić", "bogoljub_karic", "#002F66", False),
    (12, "Ćale", "Pa, This is for You – Petar Đurić – Prime Minister of Serbia", "Petar Đurić", None, "#000000", False),
    (13, "LZS", "Liberal-Green Party – For a Free and Cleaner Serbia", None, None, "#008000", False),
    (14, "Justice and Future", "I choose Justice, I choose the Future", "Ferid Bulić & Vasilios Provelegios", None, "#014CA9", True),
    (15, "SRSJ", "Russian–Serbian Unity Party – Russians and Serbs Brothers Forever", None, None, "#26304B", True),
    (16, "Alt. for Serbia", "Vladimir Gajić – Alternative for Serbia – People's Party, Rebellion–True Serbia", "Vladimir Gajić", "vladimir_gajic", "#10559A", False),
    (17, "Albanian Coalition", "Albanian Coalition", None, None, "#0081CC", True),
    (18, "Mother Serbia", "Mother Serbia – The Homeland", None, None, "#042247", True),
]

LISTS_2026 = [
    {
        "number": n,
        "short": short,
        "name": name,
        "leader": leader,
        "photo": f"{_PHOTO_DIR}{photo}.jpg" if photo else None,
        "color": color,
        "minority": minority,
    }
    for n, short, name, leader, photo, color, minority in _LISTS_2026
]

# 2023 list number -> (short name, colour or None)
LISTS_2023 = {
    1: ("SNS", "#242970"),
    2: ("SPS", "#EB1B23"),
    3: ("SRS", "#0000FF"),
    4: ("Nacionalno okupljanje", "#E32636"),
    5: ("NADA", "#616264"),
    6: ("SVM", "#00732B"),
    7: ("Serbia Against Violence", "#F22C27"),
    8: ("SPP", "#16321B"),
    9: ("SDA Sandžaka", "#069443"),
    10: ("Together for the Future", None),
    11: ("People's Party", "#1E90FF"),
    12: ("DJB–SDS", None),
    13: ("Albanian (Kamberi)", "#0081CC"),
    14: ("Mi – Glas iz naroda", "#47493B"),
    15: ("Serbia in the West", None),
    16: ("Russian Party", "#0D3B66"),
    17: ("Čedomir Jovanović", None),
    18: ("Albanian Democratic Alternative", "#0081CC"),
}


# 2023 lists of national minority parties (exempt from the 3% threshold; below it their quotients get the 35% bonus): SVM, SPP, SDA Sandzak, the two Albanian lists, the Russian Party.
MINORITY_2023 = {6, 8, 9, 13, 16, 18}

# 2026 list number -> the 2023 list number of the same party, for "seats gained or lost" against the outgoing Assembly. Only lists that are plainly the same party are mapped (a new
# movement, a renamed coalition or a list whose lineage would be a judgement call has no predecessor and is shown without a change).
PREDECESSOR_2023 = {1: 1, 2: 2, 5: 6, 6: 8, 7: 16, 8: 5, 10: 9}

# 2026 lists of a party/movement that did not exist at the last election: every seat they win is a gain from nothing and is shown like any other gain ("from the last Assembly"). Other lists with
# no mapped predecessor (lineage unclear) are marked "new list" instead, so no succession is claimed.
NEW_PARTY_2026 = {3}
