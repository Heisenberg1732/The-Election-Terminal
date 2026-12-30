"""Who is running in Serbia's early presidential election of 27 December 2026.

Two different things, never mixed:
  * ON THE BALLOT -- the Republic Electoral Commission (RIK) has published a
    decision proclaiming the candidate. That is read from RIK's own decisions
    feed (app/services/serbia_rik_client.py, `decisions`), never typed in here.
  * ANNOUNCED -- the person has declared a candidacy but RIK has not proclaimed
    it. NOT shown (owner, 2026-12-06): the page lists only proclaimed candidates,
    so it matches the real ballot; a person appears the day RIK proclaims them.

This table only says who each person is: the name to show, what they stand for,
a map colour and how RIK writes the name (`match`: the first letters of the first
name and of the surname in Cyrillic, which survive Serbian case endings).

Zorana Mihajlović was proclaimed on 8 December and withdrew on 11 December (RIK's decision "constating that she gave up
her candidacy", the same day it fixed the list: three candidates, Karić, Dačić, Saičić). She stays in this table, which
only says who people are; the ballot itself comes from RIK's decisions, withdrawals included
(`build_serbia_presidential_results.read_ballot`).

Names checked on 2026-12-04 against English Wikipedia's "2026 Serbian
presidential election", Mondo (1 Dec) and Mašina (4 Dec). Nemanja Šarović
announced and withdrew (1 Dec) and is left out; people who were only said to be
considering a run (Aleksandar Vulin, Vojislav Šešelj) are not listed. The SNS
has decided to field no candidate. RIK gives no party colours: where a candidate's
movement also ran in the October parliamentary election the same colour is used,
except that Dačić gets a colour that cannot be mistaken for the Student List's red.
"""
from __future__ import annotations

NOMINATION_DEADLINE = "2026-12-06"  # RIK's timetable: proposals with 10,000 signatures, 20 days before polling day
FINAL_LIST_DATE = "2026-12-11"  # RIK's timetable: ballot order drawn and the list of candidates published

# The order drawn at RIK's session of 11 December 2026 (the commission's decision fixing the list is a scanned
# image, so the order is taken from Tanjug's report of the draw as carried by B92 the same evening:
# https://www.b92.net/english/politics/292862/rik-determines-order-of-candidates-on-the-presidential-election-ballot/vest).
# It only orders the pre-count list; once counting starts RIK's own numbered rows replace it.
BALLOT_ORDER = {103: 1, 102: 2, 101: 3}  # Karić, Dačić, Saičić (candidate id -> ballot number)

_PHOTO_DIR = "/static/images/serbia_candidates/"

CANDIDATES = [
    {"id": 101, "name": "Radomir Saičić", "match": ("РАДОМИР", "САИЧИЋ"), "partyShort": "Student List",
     "party": "Student List – citizens' group “Students Are Winning Again!”", "color": "#A81A32", "photo": None},
    {"id": 102, "name": "Ivica Dačić", "match": ("ИВИЦ", "ДАЧИЋ"), "partyShort": "SPS",
     "party": "Socialist Party of Serbia", "color": "#E8743B", "photo": _PHOTO_DIR + "ivica_dacic_cut.png"},
    {"id": 103, "name": "Bogoljub Karić", "match": ("БОГОЉУБ", "КАРИЋ"), "partyShort": "PSS–BK",
     "party": "Strength of Serbia Movement – BK", "color": "#002F66", "photo": _PHOTO_DIR + "bogoljub_karic_cut.png"},
    {"id": 104, "name": "Branimir Nestorović", "match": ("БРАНИМИР", "НЕСТОРОВИЋ"), "partyShort": "MI–SN",
     "party": "We – Power of the People", "color": "#0F8B8D", "photo": None},
    {"id": 105, "name": "Branko Pavlović", "match": ("БРАНК", "ПАВЛОВИЋ"), "partyShort": "MI–GIN",
     "party": "We – Voice from the People", "color": "#7B3FA0", "photo": None},
    {"id": 106, "name": "Zorana Mihajlović", "match": ("ЗОРАН", "МИХАЈЛОВИЋ"), "partyShort": "Independent",
     "party": "Independent, former deputy prime minister", "color": "#D9A400", "photo": None},
    {"id": 107, "name": "Borislav Antonijević", "match": ("БОРИСЛАВ", "АНТОНИЈЕВИЋ"), "partyShort": "Independent",
     "party": "Independent, former member of the National Assembly", "color": "#2E8B57", "photo": None},
    {"id": 108, "name": "Dušan Komazec", "match": ("ДУШАН", "КОМАЗ"), "partyShort": "Jedina Srbija",
     "party": "Jedina Srbija", "color": "#8C6D31", "photo": None},
    {"id": 109, "name": "Zoran Milinković", "match": ("ЗОРАН", "МИЛИНКОВИЋ"), "partyShort": "Independent",
     "party": "Independent, businessman", "color": "#4C9ED9", "photo": None},
    {"id": 110, "name": "Milica Popadić", "match": ("МИЛИЦ", "ПОПАДИЋ"), "partyShort": "Independent",
     "party": "Independent", "color": "#D45AB0", "photo": None},
]

# Latin letters that look like Cyrillic ones turn up inside RIK's own titles ("РЕШЕЊE").
_LOOKALIKES = str.maketrans("ABEJKMHOPCTX", "АВЕЈКМНОРСТХ")


def cyrillic_key(text: str) -> str:
    return " ".join((text or "").upper().translate(_LOOKALIKES).split())


def find(name_cyrillic: str) -> dict | None:
    """The candidate a RIK wording names (a title or a results row), or None. Both the first name and the surname
    must be there, each at the start of a word."""
    words = cyrillic_key(name_cyrillic).replace("„", " ").replace("“", " ").split()
    hits = [c for c in CANDIDATES if all(any(w.startswith(part) for w in words) for part in c["match"])]
    return hits[0] if len(hits) == 1 else None
