"""Parses the appendix of Federal Law 107-FZ of 23 May 2025 ("Схема одномандатных избирательных округов", the scheme used for the 2026
State Duma election) into one record per single-mandate district: its number, region, name and composition.

The appendix (Garant's copy, saved as data/ru_law/garant_appendix.html) is a table: district number | "Region - Name
одномандатный избирательный округ" | the municipal entities it is made of | the number of voters. The composition lines are flat
in the HTML: a line ending in ":" opens a municipality that is only partly in the district, and the lines after it (settlements,
intra-city districts, "часть ...") are what the district takes of it.
"""
from __future__ import annotations

import html as htmllib
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPENDIX_HTML = ROOT / "data" / "ru_law" / "garant_appendix.html"
APPENDIX_URL = "https://base.garant.ru/412059256/53f89421bbdaf741eb2d1ecc4ddb4c33/"

# A line is a top-level municipality (not a child of a ":" parent) when it names one of these municipal forms.
_TOP_LEVEL = re.compile(r"(муниципальн\w+ (район|округ)|(?<![а-я])городской округ|федеральная территория|ЗАТО|^город )", re.I)


@dataclass
class LawDistrict:
    number: int
    region: str                       # as the law names it, e.g. "Республика Дагестан"
    name: str                         # e.g. "Махачкалинский"
    items: list[str] = field(default_factory=list)          # top-level municipalities, parent lines without the colon
    parts: dict[str, list[str]] = field(default_factory=dict)   # parent -> what the district takes of it (partly-included ones)
    voters: int | None = None

    @property
    def whole_municipalities_only(self) -> bool:
        return not self.parts


def _cells(row_html: str) -> list[list[str]]:
    out = []
    for td in re.findall(r"<td[^>]*>(.*?)</td>", row_html, flags=re.S):
        paras = [htmllib.unescape(re.sub(r"<[^>]+>", "", p)).replace("\xa0", " ").strip()
                 for p in re.findall(r"<p[^>]*>(.*?)</p>", td, flags=re.S)]
        out.append([p for p in paras if p])
    return out


def parse(html_text: str) -> list[LawDistrict]:
    section = html_text.split("2. Описание одномандатных", 1)[-1]
    districts: list[LawDistrict] = []
    for row in re.findall(r"<tr>(.*?)</tr>", section, flags=re.S):
        cells = _cells(row)
        if len(cells) != 4 or not cells[0] or not cells[0][0].strip().isdigit() or not cells[1]:
            continue
        number = int(cells[0][0])
        m = re.match(r"^(.*?) - (.*?) одномандатный избирательный округ", cells[1][0])
        if not m:
            continue
        d = LawDistrict(number, m.group(1).strip(), m.group(2).strip())
        parent = None
        for line in cells[2]:
            if parent is not None and not _TOP_LEVEL.search(line):
                d.parts[parent].append(line)
                continue
            parent = None
            if line.endswith(":"):
                parent = line[:-1].strip()
                d.items.append(parent)
                d.parts[parent] = []
            else:
                d.items.append(line)
        voters = re.sub(r"\D", "", cells[3][0]) if cells[3] else ""
        d.voters = int(voters) if voters else None
        districts.append(d)
    return districts


def load() -> list[LawDistrict]:
    return parse(APPENDIX_HTML.read_bytes().decode("cp1251", errors="replace"))
