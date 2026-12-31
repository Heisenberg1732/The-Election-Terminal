"""What the Nigeria builders share: the 36 states and the Federal Capital Territory, the 22 registered parties with their national chairmen (INEC's own list,
https://www.inecnigeria.org/parties, read 31 December 2026), the presidential ballot (INEC's final list) and how INEC's constituency names are matched to local government areas.
"""
from __future__ import annotations

import re
import unicodedata

ELECTION_DATE = "2027-01-16"
# INEC's Regulations and Guidelines for the Conduct of Elections, 2026: accreditation and voting open at 8:30am; at 2:30pm those already queuing may still vote.
POLLS_OPEN = "2027-01-16T08:30:00+01:00"
POLLS_CLOSE = "2027-01-16T14:30:00+01:00"
INEC = "https://www.inecnigeria.org"

# ISO 3166-2:NG code -> name shown.
STATES = {
    "AB": "Abia", "AD": "Adamawa", "AK": "Akwa Ibom", "AN": "Anambra", "BA": "Bauchi", "BY": "Bayelsa", "BE": "Benue", "BO": "Borno", "CR": "Cross River", "DE": "Delta",
    "EB": "Ebonyi", "ED": "Edo", "EK": "Ekiti", "EN": "Enugu", "FC": "Federal Capital Territory", "GO": "Gombe", "IM": "Imo", "JI": "Jigawa", "KD": "Kaduna", "KN": "Kano",
    "KT": "Katsina", "KE": "Kebbi", "KO": "Kogi", "KW": "Kwara", "LA": "Lagos", "NA": "Nasarawa", "NI": "Niger", "OG": "Ogun", "ON": "Ondo", "OS": "Osun", "OY": "Oyo",
    "PL": "Plateau", "RI": "Rivers", "SO": "Sokoto", "TA": "Taraba", "YO": "Yobe", "ZA": "Zamfara",
}


def fold(text: str) -> str:
    """A name as letters and digits only, without accents: how the sources' spellings are compared."""
    plain = "".join(c for c in unicodedata.normalize("NFD", str(text)) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", plain.lower())


_STATE_BY_NAME = {fold(name): code for code, name in STATES.items()}
_STATE_BY_NAME.update({"fct": "FC", "fctabuja": "FC", "abujafederalcapitalterritory": "FC", "nassarawa": "NA"})


def state_code(name: str) -> str:
    key = fold(name).removesuffix("state")
    if key not in _STATE_BY_NAME:
        raise ValueError(f"not a Nigerian state: {name!r}")
    return _STATE_BY_NAME[key]


def state_id(code: str) -> str:
    return f"NG-{code}"


# abbreviation -> (party, national chairman as INEC lists them, map colour). Colours are this app's own, chosen to be told apart.
PARTIES = {
    "APC": ("All Progressives Congress", "Nentawe Yilwatda", "#1f77d0"),
    "ADC": ("African Democratic Congress", "David Mark", "#0b8f4d"),
    "NDC": ("Nigeria Democratic Congress", "Cleopas Zuwoghe", "#d7282f"),
    "PDP": ("Peoples Democratic Party", "Abdulrahman Mohammed", "#f08c00"),
    "APM": ("Allied Peoples Movement", "Yusuf Dantalle", "#7b3fb5"),
    "SDP": ("Social Democratic Party", "Sadiq Gombe", "#8a5a2b"),
    "LP": ("Labour Party", "Nenadi Usman", "#d6336c"),
    "A": ("Accord", "Maxwell Mgbudem", "#0c9bb0"),
    "AA": ("Action Alliance", "Adekunle Omo-Aje", "#94a800"),
    "AAC": ("African Action Congress", "Omoyele Sowore", "#e2571e"),
    "ADP": ("Action Democratic Party", "Yabagi Sani", "#2aa889"),
    "APGA": ("All Progressives Grand Alliance", "Sylvester Ezeokenwa", "#e0b400"),
    "APP": ("Action Peoples Party", "Uchenna Nnadi", "#5c6bc0"),
    "BP": ("Boot Party", "Sunday Adenuga", "#6d4c41"),
    "DLA": ("Democratic Leadership Alliance", "Samuel Memeh", "#ad1457"),
    "NDP": ("National Democratic Party", "Ada Okwori", "#00695c"),
    "NNPP": ("New Nigeria Peoples Party", "Agbo Major", "#c62828"),
    "NRM": ("National Rescue Movement", "Chinedu Obi", "#546e7a"),
    "PRP": ("Peoples Redemption Party", "Hakeem Baba-Ahmed", "#9e9d24"),
    "YP": ("Youth Party", "Abdulraham Abubakar", "#8e24aa"),
    "YPP": ("Young Progressives Party", "Bishop Amakiri", "#3949ab"),
    "ZLP": ("Zenith Labour Party", "Dan Nwanyanwu", "#00838f"),
}

# The presidential ballot: party, the name shown, the running mate, the surname as INEC's final list prints it, incumbent.
# INEC's list also has a line for Accord that reads only "COURT ORDER": no candidate is named there, so none is listed here (the Court of Appeal set the order aside on
# 4 December 2026 and the claimant has gone to the Supreme Court).
PRESIDENTIAL = [
    ("APC", "Bola Tinubu", "Kashim Shettima", "TINUBU", True),
    ("ADC", "Atiku Abubakar", "Rotimi Amaechi", "ATIKU", False),
    ("NDC", "Peter Obi", "Rabiu Kwankwaso", "OBI", False),
    ("APM", "Seyi Makinde", "Lawal Daura", "MAKINDE", False),
    ("PDP", "Sandy Onor", "Umaru Babangida", "ONOR", False),
    ("AAC", "Omoyele Sowore", "Haruna Garba Magashi", "SOWORE", False),
    ("SDP", "Adewole Adebayo", "Usman Bugaje", "ADEBAYO", False),
    ("PRP", "Donald Duke", "Sule Mohammed", "DUKE", False),
    ("YPP", "Peter Agada", "Patience Key", "AGADA", False),
    ("AA", "Rufai Omo-Aje", "Shehu Hussaini", "OMO-AJE", False),
    ("ADP", "Abbas-Bin Aliyu", "Chinazam Ike", "ALIYU", False),
    ("APP", "Kabiru Yusuf", "Peace Ofordile", "YUSUF", False),
    ("BP", "Sunday Adenuga", "Usman Turaki", "ADENUGA", False),
    ("DLA", "Olusoji Adebisi", "Nafisat Abubakar", "ADEBISI", False),
    ("LP", "Chibuzo Okereke", "Bintu Konto", "OKEREKE", False),
    ("NDP", "Ada Okwori", "Uchenna Chukwuemeka", "OKWORI", False),
    ("NRM", "Nkem Okereke", "Nasir Sulaiman", "OKEREKE", False),
    ("ZLP", "Daniel Nwanyanwu", "Khalid Hassan", "NWANYANWU", False),
]

# Where a constituency name does not spell its local government areas as the boundary file does: (state code, the part of the name, folded) -> the areas.
LGA_ALIASES = {
    ("AB", "obingwa"): ["Obi Nwga"], ("AB", "osisioma"): ["Osisioma Ngwa"],
    ("BA", "kerfi"): ["Kirfi"], ("BA", "damban"): ["Dambam"],
    ("BY", "yenagoa"): ["Yenegoa"], ("BY", "kolokuna"): ["Kolokuma/Opokuma"], ("BY", "opokuma"): ["Kolokuma/Opokuma"],
    ("BE", "ogbadigbo"): ["Ogbadibo"], ("BE", "otukpo"): ["Oturkpo"],
    ("BO", "guzamali"): ["Guzamala"], ("BO", "maidugurimetropolitan"): ["Maiduguri"],
    ("DE", "oshimilinorthsouth"): ["Oshimili North", "Oshimili South"],
    ("EB", "ivoohaozara"): ["Ivo", "Ohaozara"],
    ("ED", "esansouth"): ["Esan West"], ("ED", "igueben"): ["Iguegben"],     # "Esan Central/Esan South/Igueben" is the seat of the fifth Esan area, Esan West
    ("EK", "orun"): ["Ise/Orun"], ("EK", "ise"): ["Ise/Orun"], ("EK", "ido"): ["Ido-Osi"], ("EK", "osi"): ["Ido-Osi"], ("EK", "ilejeme"): ["Ilejemeje"],
    ("FC", "municipal"): ["Municipal Area Council"], ("FC", "amac"): ["Municipal Area Council"], ("FC", "abujamunicipal"): ["Municipal Area Council"],
    ("GO", "shongom"): ["Shomgom"],
    ("IM", "ihiteuboma"): ["Ihitte/Uboma"], ("IM", "mbaitoli"): ["Mbatoli"],
    ("JI", "birniwaguri"): ["Biriniwa", "Guri"], ("JI", "kirikasamma"): ["Kiri Kasama"], ("JI", "mallammadori"): ["Malam Madori"],
    ("KN", "municipal"): ["Kano Municipal"], ("KN", "garunmallam"): ["Garun Malam"],
    ("KE", "bagudo"): ["Bagudu"],
    ("KE", "arewadandi"): ["Arewa Dandi", "Dandi"],     # two areas: Arewa (the boundary file's "Arewa Dandi") and Dandi
    ("KO", "kogilokoja"): ["Lokoja"], ("KO", "kogikk"): ["Kogi"], ("KO", "ogorimagogo"): ["Ogori/Magongo"],
    ("LA", "ifako"): ["Ifako/Ijaye"], ("LA", "ijaiye"): ["Ifako/Ijaye"],
    ("NA", "nassarawaeggon"): ["Nasarawa Egon"], ("NA", "nassarawa"): ["Nasarawa"],
    ("NI", "booso"): ["Bosso"], ("NI", "tapa"): ["Tafa"],
    ("OG", "egbadonorth"): ["Yewa North"], ("OG", "egbadosouth"): ["Yewa South"],
    ("OS", "ayedaade"): ["Ayedade"],
    ("OY", "ogbomosonorth"): ["Ogbomosho North"], ("OY", "ogbomososouth"): ["Ogbomosho South"], ("OY", "orire"): ["Ori Ire"],
    ("PL", "shedam"): ["Shendam"],
    ("RI", "ahaodaeast"): ["Ahoada East"], ("RI", "ogbaegbema"): ["Ogba/Egbema/Ndoni"], ("RI", "andoniopobo"): ["Andoni", "Opobo/Nkoro"], ("RI", "nkoro"): ["Opobo/Nkoro"],
    ("RI", "umohua"): ["Emuoha"], ("RI", "omuma"): ["Omumma"],
    ("YO", "potiskm"): ["Potiskum"],
    ("ZA", "birninmagaji"): ["Birnin Magaji-Kiyaw"],
}

COMPASS = {"north", "south", "east", "west", "central"}
ROMAN = re.compile(r"\s+(I|II)$")


def split_seat(name: str) -> tuple[str, str]:
    """("Port Harcourt", "II") for a seat that is half of one local government area, else (name, "")."""
    found = ROMAN.search(name.strip())
    return (name.strip()[: found.start()], found.group(1)) if found else (name.strip(), "")


def lgas_of(code: str, constituency: str, areas: list[str]) -> list[str]:
    """The local government areas a constituency's name lists, as the boundary file spells them. Raises when a part matches none: nothing is guessed."""
    by_name = {fold(area): area for area in areas}
    base, _ = split_seat(constituency)
    found: list[str] = []
    for chunk in re.split(r",", base):
        parts = [p for p in chunk.split("/") if fold(p)]
        index = 0
        while index < len(parts):
            for size in (3, 2, 1):
                key = fold("".join(parts[index : index + size]))
                if (code, key) in LGA_ALIASES:
                    found += LGA_ALIASES[(code, key)]
                    break
                if key in by_name and size <= len(parts) - index:
                    found.append(by_name[key])
                    break
                # "Anambra East/West": a lone compass word belongs to the name before it
                if size == 1 and found and key in COMPASS:
                    stem = re.sub(r"(?i)[ -](north|south)?[ -]?(east|west|north|south|central)$", "", found[-1])
                    full = fold(stem + parts[index])
                    if full in by_name:
                        found.append(by_name[full])
                        break
            else:
                raise ValueError(f"{STATES[code]}: no local government area for {parts[index]!r} in {constituency!r}")
            index += size
    unknown = [area for area in found if area not in areas]
    if unknown:
        raise ValueError(f"{STATES[code]}: unknown area(s) {unknown} for {constituency!r}")
    return list(dict.fromkeys(found))


def title_name(text: str) -> str:
    """A person's name in INEC's capitals, written normally ("ABDUL-AZIZ O'BRIEN" -> "Abdul-Aziz O'Brien")."""
    words = " ".join(str(text).split()).strip(" ,.")
    def fix(piece: str) -> str:
        if len(piece) == 1:
            return piece.upper()
        low = piece.lower()
        if low.startswith("mc") and len(low) > 3:
            return "Mc" + low[2].upper() + low[3:]
        return low[0].upper() + low[1:]
    return re.sub(r"[A-Za-z]+", lambda m: fix(m.group(0)), words) if words.isupper() else words


def seat_key(code: str, name: str) -> str:
    """The id part of a seat: state code and the name, folded with hyphens."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"{code}-{slug}"
