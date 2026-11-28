"""Name handling for Serbia: Cyrillic to Latin transliteration (Serbian
Cyrillic maps one-to-one onto Gaj's Latin alphabet) and an ASCII-folded key
used to join RIK's municipality names to the boundary file's names."""
from __future__ import annotations

import re
import unicodedata

_CYR_TO_LAT = {
    "А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D", "Ђ": "Đ", "Е": "E", "Ж": "Ž", "З": "Z", "И": "I",
    "Ј": "J", "К": "K", "Л": "L", "Љ": "Lj", "М": "M", "Н": "N", "Њ": "Nj", "О": "O", "П": "P", "Р": "R",
    "С": "S", "Т": "T", "Ћ": "Ć", "У": "U", "Ф": "F", "Х": "H", "Ц": "C", "Ч": "Č", "Џ": "Dž", "Ш": "Š",
}
_CYR_TO_LAT.update({k.lower(): v.lower() for k, v in list(_CYR_TO_LAT.items())})


def to_latin(text: str) -> str:
    return "".join(_CYR_TO_LAT.get(ch, ch) for ch in text)


def fold_key(text: str) -> str:
    """Lowercase ASCII-only key: Cyrillic is transliterated, diacritics removed
    (Đ becomes d), everything that is not a letter or digit dropped."""
    # đ is written "dj" in the boundary file's ASCII names (Inđija -> Indjija)
    latin = to_latin(text).replace("Đ", "Dj").replace("đ", "dj")
    decomposed = unicodedata.normalize("NFKD", latin)
    ascii_text = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", ascii_text.lower())
