"""Builds the Datasheet PDF: every table of numbers the app holds -- U.S. election
results, polling, voter registration and Census demographics (from the database), and
each country's results and polling (from app/static/data/*.json) -- as plain tables with
what each column means and where the data comes from. No charts, maps or images.

Scope, stated in the PDF itself: county-level U.S. election results, Sweden's
precinct-level results and Hungary's municipality-level results are far too fine for a
printed datasheet and are not included (state/district-level results are); map
geometry is not data and is never included.

Used by ingestion/build_datasheet.py (one-off build) and app/services/datasheet_updater.py
(rebuilt periodically while the server runs).
"""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import BaseDocTemplate, Frame, LongTable, PageBreak, PageTemplate, Paragraph, Spacer, TableStyle
from sqlalchemy import text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT / "app" / "static" / "data"
FONT_DIR = ROOT / "app" / "static" / "fonts"
OUTPUT = ROOT / "data" / "datasheet.pdf"
TITLE = "The Election Terminal — Datasheet"

pdfmetrics.registerFont(TTFont("DS", str(FONT_DIR / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DS-B", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFontFamily("DS", normal="DS", bold="DS-B", italic="DS", boldItalic="DS-B")

PAGE_W, PAGE_H = landscape(letter)
MARGIN = 28
FRAME_W = PAGE_W - 2 * MARGIN
FONT_SIZE = 6.4
CELL_PAD = 2.4

S_TITLE = ParagraphStyle("t", fontName="DS-B", fontSize=22, leading=28, spaceAfter=10)
S_H1 = ParagraphStyle("h1", fontName="DS-B", fontSize=15, leading=19, spaceBefore=6, spaceAfter=6, textColor=colors.HexColor("#1a1a2e"))
S_H2 = ParagraphStyle("h2", fontName="DS-B", fontSize=11, leading=14, spaceBefore=8, spaceAfter=3, textColor=colors.HexColor("#1a1a2e"))
S_H3 = ParagraphStyle("h3", fontName="DS-B", fontSize=8.6, leading=11, spaceBefore=6, spaceAfter=2)
S_NOTE = ParagraphStyle("n", fontName="DS", fontSize=6.8, leading=8.8, textColor=colors.HexColor("#444444"), spaceAfter=3)
S_BODY = ParagraphStyle("b", fontName="DS", fontSize=8.5, leading=11.5, spaceAfter=4, alignment=TA_LEFT)
S_CELL = ParagraphStyle("c", fontName="DS", fontSize=FONT_SIZE, leading=FONT_SIZE + 1.6)
S_CELL_HEAD = ParagraphStyle("ch", fontName="DS-B", fontSize=FONT_SIZE, leading=FONT_SIZE + 1.6)

# Presentation-only keys (colours, photos, shapes) are not data and never appear in a table.
SKIP_KEYS = {"color", "colour", "colors", "photo", "photourl", "photo_url", "img", "image", "logo", "shape", "shapes", "geometry",
             "coordinates", "fill", "hex", "avatar", "flag", "bgcolor", "colorhex", "blocColors".lower()}
# Files that are lookup tables for drawing the map, not results.
SKIP_FILES = {"denmark_party_colors.json", "sweden_party_colors.json", "thailand_parties.json",
              "sweden_precinct_results.json", "hungary_municipality_results.json"}


# --------------------------------------------------------------------------- formatting

def esc(value) -> str:
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def fmt(value) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if value != value:
            return "—"
        return f"{value:,.2f}" if abs(value) < 1000 else f"{value:,.0f}"
    return str(value)


def nice_header(key: str) -> str:
    key = str(key)
    key = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", key).replace("_", " ").replace(".", " › ")
    return key[:1].upper() + key[1:]


# --------------------------------------------------------------------------- tables

@dataclass
class TableSpec:
    title: str
    headers: list[str]
    rows: list[list]
    source: str | None = None
    note: str | None = None


def _is_scalar(v) -> bool:
    return v is None or isinstance(v, (str, int, float, bool))


def _row_scalars(d: dict, prefix: str = "", depth: int = 0) -> tuple[dict, dict]:
    """(flat scalar columns, child structures to become their own tables)."""
    flat: dict = {}
    children: dict = {}
    for k, v in d.items():
        if str(k).lower() in SKIP_KEYS:
            continue
        name = f"{prefix}{k}"
        if _is_scalar(v):
            flat[name] = v
        elif isinstance(v, list) and all(_is_scalar(x) for x in v):
            flat[name] = "; ".join(fmt(x) for x in v if x is not None)
        elif isinstance(v, dict) and depth < 1 and all(_is_scalar(x) for x in v.values()) and len(v) <= 8:
            sub, _ = _row_scalars(v, prefix=f"{name}.", depth=depth + 1)
            flat.update(sub)
        else:
            children[name] = v
    return flat, children


def _row_id(d: dict, idx: int) -> str:
    for key in ("id", "code", "key", "name", "party", "label", "constituency", "riding", "district"):
        if key in d and _is_scalar(d[key]) and d[key] not in (None, ""):
            return str(d[key])
    return f"#{idx + 1}"


def _similar_records(values: list[dict]) -> bool:
    """True when the dictionaries look like rows of one table (most of their keys are shared), as
    opposed to a mixed dictionary whose values happen to be dictionaries (e.g. meta/national/regions)."""
    if len(values) < 2:
        return len(values) == 1
    first = set(values[0])
    sample = values[1:6]
    return all(len(first & set(v)) >= 0.5 * max(len(first), len(v), 1) for v in sample)


def flatten_json(name: str, obj, depth: int = 0, parent: tuple[str, str] | None = None) -> list[TableSpec]:
    """Turns nested JSON into plain tables: a key/value table for the scalars, one table per
    list of records or dictionary of records, child tables (with the parent's id) for nested
    records. Presentation-only keys are dropped; nothing else is."""
    out: list[TableSpec] = []
    if depth > 4:
        return out
    if isinstance(obj, dict):
        values = list(obj.values())
        if values and all(isinstance(v, dict) for v in values) and _similar_records(values):
            records = [(k, v) for k, v in obj.items()]
            out.extend(_records_tables(name, records, parent, keyed=True))
            return out
        flat, children = _row_scalars(obj)
        if flat:
            out.append(TableSpec(f"{name} — overview", ["Field", "Value"], [[nice_header(k), fmt(v)] for k, v in flat.items()]))
        for k, v in children.items():
            out.extend(flatten_json(f"{name} › {nice_header(k)}", v, depth + 1, parent))
        return out
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            out.extend(_records_tables(name, [(None, x) for x in obj], parent, keyed=False))
        elif obj:
            out.append(TableSpec(name, ["Value"], [[fmt(x)] for x in obj if x is not None]))
    return out


def _records_tables(name: str, records: list[tuple], parent, keyed: bool) -> list[TableSpec]:
    flat_rows, child_buckets = [], defaultdict(list)
    columns: list[str] = []
    for idx, (key, rec) in enumerate(records):
        flat, children = _row_scalars(rec)
        rid = str(key) if keyed else _row_id(rec, idx)
        flat_rows.append((rid, flat))
        for c in flat:
            if c not in columns:
                columns.append(c)
        for ck, cv in children.items():
            child_buckets[ck].append((rid, cv))
    tables: list[TableSpec] = []
    if columns or keyed:
        headers = (["Id"] if keyed else []) + [nice_header(c) for c in columns]
        if not keyed:
            # lists of records: keep every column; add no synthetic id
            rows = [[fmt(flat.get(c)) for c in columns] for _, flat in flat_rows]
        else:
            rows = [[rid] + [fmt(flat.get(c)) for c in columns] for rid, flat in flat_rows]
        if parent:
            headers = [parent[0]] + headers
            rows = [[parent[1]] + r for r in rows]
        if columns or rows:
            tables.append(TableSpec(name, headers, rows))
    for ck, items in child_buckets.items():
        merged: list[TableSpec] = []
        for rid, cv in items:
            merged.extend(flatten_json(f"{name} › {nice_header(ck)}", cv, 2, ("Record", rid)))
        tables.extend(_merge_same_title(merged))
    return tables


def _merge_same_title(specs: list[TableSpec]) -> list[TableSpec]:
    """Child tables from many parents with the same shape become one table."""
    by_title: dict[str, TableSpec] = {}
    for s in specs:
        cur = by_title.get(s.title)
        if cur is None:
            by_title[s.title] = TableSpec(s.title, list(s.headers), [list(r) for r in s.rows])
            continue
        for h in s.headers:
            if h not in cur.headers:
                cur.headers.append(h)
                for r in cur.rows:
                    r.append("—")
        for r in s.rows:
            row_map = dict(zip(s.headers, r))
            cur.rows.append([row_map.get(h, "—") for h in cur.headers])
    return list(by_title.values())


# --------------------------------------------------------------------------- PDF document

class Doc(BaseDocTemplate):
    def __init__(self, path: str):
        super().__init__(path, pagesize=landscape(letter), leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN + 6, bottomMargin=MARGIN + 6,
                         title=TITLE, author="The Election Terminal")
        frame = Frame(MARGIN, MARGIN + 6, FRAME_W, PAGE_H - 2 * MARGIN - 12, id="f", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        self.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=self._footer)])
        self._mark = 0

    def _footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("DS", 6.5)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(MARGIN, 16, TITLE)
        canvas.drawRightString(PAGE_W - MARGIN, 16, f"Page {doc.page}")
        canvas.restoreState()

    def afterFlowable(self, flowable):
        outline = getattr(flowable, "_outline", None)
        if outline:
            level, title = outline
            self._mark += 1
            key = f"o{self._mark}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(title[:120], key, level, 0)


class Sheet:
    """Accumulates the story."""

    def __init__(self):
        self.story: list = []
        self.n_tables = 0
        self.n_rows = 0
        self._last_level = -1

    def heading(self, title: str, level: int = 0):
        level = min(level, self._last_level + 1)  # an outline can only go one level deeper at a time
        self._last_level = level
        style = (S_H1, S_H2, S_H3)[min(level, 2)]
        p = Paragraph(esc(title), style)
        p._outline = (min(level, 2), title)
        self.story.append(p)

    def note(self, text_: str):
        self.story.append(Paragraph(esc(text_), S_NOTE))

    def body(self, text_: str):
        self.story.append(Paragraph(esc(text_), S_BODY))

    def page_break(self):
        self.story.append(PageBreak())

    def table(self, spec: TableSpec, level: int = 2):
        if not spec.rows:
            return
        self.heading(spec.title, level)
        if spec.note:
            self.note(spec.note)
        if spec.source:
            self.note(f"Source: {spec.source}")
        self.story.append(make_table(spec.headers, spec.rows))
        self.story.append(Spacer(1, 5))
        self.n_tables += 1
        self.n_rows += len(spec.rows)


def _sample(rows: list[list]) -> list[list]:
    return rows if len(rows) <= 400 else rows[:200] + rows[len(rows) // 2: len(rows) // 2 + 100] + rows[-100:]


def _layout(headers: list[str], rows: list[list], font: float) -> tuple[list[float], list[bool], bool]:
    """Column widths (points) and which columns wrap. Short columns always get the width their
    longest value needs, on one line; the longer ones share what is left and wrap at word
    boundaries. Returns (widths, wrap flags, fits): fits is False when even the minimum
    widths do not fit the page at this font size."""
    n = len(headers)
    sample = _sample(rows)
    pad = 2 * CELL_PAD + 1
    want = []
    for i in range(n):
        longest = stringWidth(str(headers[i]), "DS-B", font)
        for r in sample:
            cell = str(r[i]) if i < len(r) and r[i] is not None else ""
            longest = max(longest, stringWidth(cell, "DS", font))
        want.append(longest + pad)
    if sum(want) <= FRAME_W:
        extra = (FRAME_W - sum(want)) / n if n else 0
        return [w + min(extra, 14) for w in want], [False] * n, True
    SHORT = 58.0
    fixed = [w <= SHORT + pad for w in want]
    fixed_total = sum(w for w, f in zip(want, fixed) if f)
    flex_idx = [i for i in range(n) if not fixed[i]]
    # a wrapping column is never narrower than its longest unbreakable word (so a long identifier is not split mid-word)
    tok = {}
    for i in flex_idx:
        longest_word = max((stringWidth(w, "DS", font) for r in sample for w in (str(r[i]).split() if i < len(r) and r[i] is not None else [])), default=0.0)
        tok[i] = min(max(46.0, longest_word + pad), 140.0)
    remaining = FRAME_W - fixed_total
    if flex_idx and remaining >= sum(tok.values()):
        total_flex = sum(want[i] for i in flex_idx)
        widths = [want[i] if fixed[i] else max(tok[i], remaining * want[i] / total_flex) for i in range(n)]
        # leftover from columns whose text turned out to fit is not redistributed; scale to the frame
        scale = FRAME_W / sum(widths)
        widths = [w * scale if not fixed[i] else w for i, w in enumerate(widths)] if scale < 1 else widths
        wrap = [want[i] > widths[i] + 0.5 for i in range(n)]
        return widths, wrap, True
    if not flex_idx:
        return [w * FRAME_W / sum(want) for w in want], [False] * n, False
    return [want[i] if fixed[i] else tok[i] for i in range(n)], [not f for f in fixed], False


def make_table(headers: list[str], rows: list[list]) -> LongTable:
    font = FONT_SIZE
    widths, wrap, fits = _layout(headers, rows, font)
    for smaller in (5.8, 5.3):
        if fits:
            break
        font = smaller
        widths, wrap, fits = _layout(headers, rows, font)
    cell_style = ParagraphStyle("cx", parent=S_CELL, fontSize=font, leading=font + 1.6)
    head_style = ParagraphStyle("hx", parent=S_CELL_HEAD, fontSize=font, leading=font + 1.6)
    head = [Paragraph(esc(h), head_style) for h in headers]
    body = []
    for r in rows:
        line = []
        for i in range(len(headers)):
            cell = r[i] if i < len(r) else ""
            cell = "—" if cell is None or cell == "" else str(cell)
            line.append(Paragraph(esc(cell), cell_style) if wrap[i] else cell)
        body.append(line)
    t = LongTable([head] + body, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 1), (-1, -1), "DS"),
        ("FONTSIZE", (0, 0), (-1, -1), font),
        ("LEADING", (0, 0), (-1, -1), font + 1.6),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6e8ec")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6f7f9")]),
        ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#999999")),
        ("BOX", (0, 0), (-1, -1), 0.25, colors.HexColor("#bbbbbb")),
        ("INNERGRID", (0, 0), (-1, -1), 0.15, colors.HexColor("#dddddd")),
        ("LEFTPADDING", (0, 0), (-1, -1), CELL_PAD),
        ("RIGHTPADDING", (0, 0), (-1, -1), CELL_PAD),
        ("TOPPADDING", (0, 0), (-1, -1), 1.2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return t


# --------------------------------------------------------------------------- sources

# Where each data file comes from. Notes are taken from the module that builds the file;
# a file that carries its own source fields has those appended automatically.
COUNTRY_OF = [
    ("alberta_", "Canada"), ("bc_", "Canada"), ("quebec_", "Canada"),
    ("angola_", "Angola"), ("antigua_", "Antigua and Barbuda"), ("australia_", "Australia"), ("barbados_", "Barbados"),
    ("brazil_", "Brazil"), ("nigeria_", "Nigeria"), ("denmark_", "Denmark"), ("faroe_", "Denmark — Faroe Islands"), ("greenland_", "Denmark — Greenland"), ("germany_", "Germany"),
    ("hungary_", "Hungary"), ("iceland_", "Iceland"), ("israel_", "Israel"), ("japan_", "Japan"), ("kazakhstan_", "Kazakhstan"),
    ("malta_", "Malta"), ("morocco_", "Morocco"), ("nepal_", "Nepal"), ("nz_", "New Zealand"), ("russia_", "Russia"),
    ("scotland_", "United Kingdom"), ("senedd_", "United Kingdom"), ("uk_", "United Kingdom"), ("serbia_", "Serbia"), ("gambia_", "The Gambia"),
    ("spain_", "Spain"), ("sweden_", "Sweden"), ("thailand_", "Thailand"),
]
SOURCE_NOTES = {
    "alberta_referendum.json": "Alberta's referendum questions: English Wikipedia, \"2026 Alberta referendums\", and Elections Alberta.",
    "australia_election_results.json": "Australian Electoral Commission (AEC) Tally Room downloads for the 2025 federal election (event 31496), https://results.aec.gov.au/31496/Website/HouseDownloadsMenu-31496-Csv.htm and the Senate downloads menu; final results.",
    "australia_nsw_election_results.json": "Parties and leaders of the 13 March 2027 New South Wales election from the election's English Wikipedia article (hand-checked); boundaries © State of New South Wales (Spatial Services), CC BY. Nothing is counted yet.",
    "australia_sa_election_results.json": "Electoral Commission of South Australia results service, https://result.ecsa.sa.gov.au/ (public JSON API); March 21, 2026 House of Assembly election, final.",
    "nigeria_election_results.json": "Independent National Electoral Commission (INEC) candidate lists for 16 January 2027, https://inecnigeria.org/; results are INEC's official declarations, entered by hand (no machine-readable results service). Boundaries: geoBoundaries / GRID3, CC BY 4.0.",
    "australia_vic_election_results.json": "Victorian Electoral Commission, https://www.vec.vic.gov.au/ (2026 timeline; each district's 2022 result as a baseline). No 2026 results exist yet.",
    "australia_polls.json": "English Wikipedia, \"Opinion polling for the 2026 Victorian state election\" (primary-vote tables; each poll's own source is linked on that page).",
    "germany_saarland_results.json": "Saarland's state returning officer (Landeswahlleiterin), https://wahlergebnis.saarland.de/ (official results file); Landtag election of April 18, 2027. Empty until polls close.",
    "spain_polls.json": "English Wikipedia, \"Opinion polling for the 2026 Spanish general election\" (each poll's own source is linked on that page).",
    "serbia_polls.json": "English Wikipedia, \"Opinion polling for the 2026 Serbian parliamentary election\".",
    "serbia_presidential_polls.json": "Pollsters' releases as reported (NSPM via bne IntelliNews) and English Wikipedia, \"2026 Serbian presidential election\".",
    "gambia_polls.json": "Gambia Participates' and CepRass's releases, as published by the pollster or reported by The Standard.",
    "israel_polls.json": "English Wikipedia, \"Opinion polling for the 2026 Israeli legislative election\".",
    "brazil_polls.json": "English Wikipedia, opinion polling for the 2026 Brazilian presidential election (first and second round).",
    "spain_outgoing.json": "English Wikipedia, \"2026 Spanish general election\" (Outgoing parliament table), citing the Congress of Deputies' own composition page.",
    "denmark_results.json": "Folketing general election of March 24, 2026: results as compiled from Denmark's official election results and English Wikipedia's election article.",
    "hungary_results.json": "Hungary's National Election Office (NVI, vtr.valasztas.hu) official constituency results; English Wikipedia, \"2026 Hungarian parliamentary election\".",
    "iceland_national_results.json": "English Wikipedia's article on the 2026 Icelandic referendum and Iceland's national election authority.",
    "japan_constituency_results.json": "English Wikipedia, \"2026 Japanese general election\" (constituency results).",
    "malta_results.json": "English Wikipedia, \"2026 Maltese general election\" and the Electoral Commission of Malta.",
    "thailand_results.json": "English Wikipedia, \"2026 Thai general election\" and the Election Commission of Thailand's constituency proclamations.",
    "barbados_results.json": "Barbados Today's live results page and the Electoral and Boundaries Commission.",
    "nepal_results.json": "Election Commission of Nepal, as compiled on English Wikipedia's election article.",
}
SOURCE_KEYS = {"sourceurl", "source_url", "source", "sources", "sourceurls", "senatesource", "resultsurl"}


def _embedded_sources(obj, found: list[str], depth: int = 0):
    if depth > 2 or len(found) > 6:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in SOURCE_KEYS:
                vals = v if isinstance(v, list) else [v]
                for x in vals:
                    if isinstance(x, str) and x.startswith("http") and x not in found:
                        found.append(x)
            elif isinstance(v, (dict, list)) and not (isinstance(v, list) and len(v) > 50):
                _embedded_sources(v, found, depth + 1)
    elif isinstance(obj, list):
        for x in obj[:3]:
            _embedded_sources(x, found, depth + 1)


_PY_CACHE: dict[str, str] | None = None


def _builder_source_note(filename: str) -> str | None:
    """The source paragraph from the module that writes this file (its docstring), when one exists."""
    global _PY_CACHE
    if _PY_CACHE is None:
        _PY_CACHE = {}
        for folder in ("ingestion", "app/services"):
            for p in (ROOT / folder).glob("*.py"):
                try:
                    _PY_CACHE[str(p)] = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    pass
    owners = [(p, t) for p, t in _PY_CACHE.items() if filename in t and re.search(r"write|dump|OUT|PATH", t)]
    owners.sort(key=lambda x: (not Path(x[0]).name.startswith("build_"), len(x[1])))
    for _, t in owners[:2]:
        m = re.match(r'\s*"""(.*?)"""', t, flags=re.S)
        if not m:
            continue
        paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", m.group(1))]
        src = next((p for p in paras if re.search(r"\bSource|Sourced|source:", p)), None)
        if src:
            return src[:700]
    return None


def source_for(filename: str, data) -> str:
    parts = []
    if filename in SOURCE_NOTES:
        parts.append(SOURCE_NOTES[filename])
    else:
        note = _builder_source_note(filename)
        if note:
            parts.append(note)
    urls: list[str] = []
    _embedded_sources(data, urls)
    if urls:
        parts.append("Source links in the data: " + "; ".join(urls[:4]))
    if not parts:
        parts.append("Compiled from the country's election authority and English Wikipedia's election article (see the map's own source notes).")
    return " ".join(parts)


# --------------------------------------------------------------------------- U.S. (database)

def _rows(db: Session, sql: str, **params):
    return db.execute(text(sql), params).fetchall()


def add_us_sections(sheet: Sheet, db: Session) -> None:
    sheet.heading("Part 1 — United States", 0)
    sheet.body("Election calendar, race results, polling, voter registration and Census demographics for the 2026 U.S. cycle, by state (and by county where the data is county-level).")

    # calendar
    rows = _rows(db, """select s.name, p.election_date, p.local_close_time, p.timezone, coalesce(p.region_label,''), coalesce(p.notes,'')
                        from poll_closes p join states s on s.fips=p.state_fips order by s.name, p.election_date""")
    sheet.table(TableSpec("Election dates and poll-closing times", ["State", "Election date", "Local close", "Time zone", "Region", "Notes"], [[r[0], str(r[1]), str(r[2])[:5], r[3], r[4], r[5]] for r in rows],
                          source="Each state's Secretary of State / election authority; see ingestion/election_calendar.csv. Times are local; the app converts to Eastern only for display."), 1)

    # balance of power
    for fn, label in (("us_senate_balance.json", "U.S. Senate: seats held and seats up in 2026"), ("us_house_balance.json", "U.S. House: seats held and seats up in 2026")):
        p = DATA_DIR / fn
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            for t in flatten_json(label, data):
                t.source = source_for(fn, data)
                sheet.table(t, 2)

    # races & statewide results
    sheet.heading("U.S. races and statewide results", 1)
    sheet.note("One row per candidate in each race: the race (state, office, district, primary/general, party), its status, and each candidate's latest statewide votes and share. "
               "Results come from each state's own official results feed or results website, ingested by the app's results providers (see app/services/*_client.py); "
               "'Final' marks results a feed reports as complete. 'Reporting %' is the share reported on that source's own basis. Upcoming races list candidates with no votes yet. "
               "County-level results are not reproduced here.")
    races = _rows(db, """
      select s.name, o.type, coalesce(o.district,''), r.election_type, coalesce(r.party,''), r.election_date, r.status, r.is_runoff, r.is_special,
             c.name, coalesce(c.party,''), c.incumbent, c.withdrawn,
             sn.votes, sn.vote_pct, sn.pct_reporting, sn.is_final, sn.winner, sn.timestamp
      from races r join offices o on o.id=r.office_id join states s on s.fips=o.state_fips
      left join candidates c on c.race_id=r.id
      left join (
        select candidate_id, votes, vote_pct, pct_reporting, is_final, winner, timestamp,
               row_number() over (partition by candidate_id order by timestamp desc, id desc) rn
        from result_snapshots where county_fips is null
      ) sn on sn.candidate_id=c.id and sn.rn=1
      where o.type not in ('HYPOTHETICAL_MARGIN') and r.election_date < '2027-01-01'
      order by s.name, o.type, o.district, r.election_type, r.party, r.election_date, coalesce(sn.votes,0) desc, c.name""")
    by_state = defaultdict(list)
    for r in races:
        by_state[r[0]].append(r)
    headers = ["Office", "Dist.", "Type", "Party", "Date", "Status", "Runoff", "Special", "Candidate", "Cand. party", "Inc.", "Withdrawn", "Votes", "Vote %", "Reporting %", "Final", "Winner", "As of"]
    for state, items in by_state.items():
        out = []
        for r in items:
            _, otype, dist, etype, party, edate, status, runoff, special, cname, cparty, inc, wd, votes, pct, rep, final, winner, ts = r
            out.append([str(otype).replace("OfficeType.", "").replace("_", " ").title(), dist, str(etype).replace("ElectionType.", "").title(), party, str(edate), str(status).replace("RaceStatus.", "").title(),
                        fmt(bool(runoff)), fmt(bool(special)), cname or "—", cparty, fmt(bool(inc)) if cname else "—", fmt(bool(wd)) if cname else "—",
                        fmt(votes), (f"{pct * 100:.2f}" if pct is not None else "—"), (f"{rep * 100:.0f}" if rep is not None else "—"), fmt(bool(final)) if votes is not None else "—",
                        fmt(bool(winner)) if votes is not None else "—", str(ts)[:16] if ts else "—"])
        sheet.table(TableSpec(f"{state} — races and statewide results", headers, out), 2)

    # U.S. Senate class info
    rows = _rows(db, """select s.name, o.senate_class, o.is_special_election, coalesce(o.election_background,'') from offices o join states s on s.fips=o.state_fips
                        where o.type='SENATE' and o.senate_class is not null order by s.name""")
    sheet.table(TableSpec("U.S. Senate seats up in 2026: class and background", ["State", "Class", "Special election", "Background"], [[r[0], r[1], fmt(bool(r[2])), r[3]] for r in rows],
                          source="English Wikipedia, \"2026 United States Senate elections\" (see ingestion/senate_classes.csv)."), 1)

    # polling
    sheet.heading("U.S. polling", 1)
    polls = _rows(db, """
      select s.name, o.type, coalesce(o.district,''), r.election_type, coalesce(r.party,''), p.pollster, p.field_end_date, p.sample_size, coalesce(p.population,''), p.source_url,
             group_concat(c.name || ' (' || coalesce(c.party,'') || '): ' || printf('%.2f', pr.pct*100) || '%', '; ')
      from polls p join races r on r.id=p.race_id join offices o on o.id=r.office_id join states s on s.fips=o.state_fips
      left join poll_responses pr on pr.poll_id=p.id left join candidates c on c.id=pr.candidate_id
      where r.election_date < '2027-01-01'
      group by p.id order by s.name, o.type, o.district, r.election_type, p.field_end_date desc""")
    sheet.note("Every poll the app holds for a race. 'Results' lists each candidate's share. Polls are third-party polls collected from public sources (the link in the last column).")
    sheet.table(TableSpec("Race polls", ["State", "Office", "Dist.", "Type", "Party", "Pollster", "Field end", "Sample", "Population", "Results", "Source"],
                          [[r[0], str(r[1]).replace("OfficeType.", "").replace("_", " ").title(), r[2], str(r[3]).replace("ElectionType.", "").title(), r[4], r[5], str(r[6]), fmt(r[7]), r[8], r[10] or "—", r[9] or "—"] for r in polls]), 2)
    gb = _rows(db, """select p.pollster, p.field_end_date, p.sample_size, coalesce(p.population,''), p.source_url,
                      group_concat(gr.party || ': ' || printf('%.2f', gr.pct*100) || '%', '; ')
                      from generic_ballot_polls p left join generic_ballot_responses gr on gr.poll_id=p.id group by p.id order by p.field_end_date desc""")
    sheet.table(TableSpec("Generic congressional ballot polls", ["Pollster", "Field end", "Sample", "Population", "Results", "Source"], [[r[0], str(r[1]), fmt(r[2]), r[3], r[5] or "—", r[4] or "—"] for r in gb]), 2)
    tp = _rows(db, """select p.topic, p.pollster, p.field_end_date, p.sample_size, coalesce(p.population,''), p.source_url,
                      group_concat(tr.label || ': ' || printf('%.2f', tr.pct*100) || '%', '; ')
                      from topic_polls p left join topic_poll_responses tr on tr.poll_id=p.id group by p.id order by p.topic, p.field_end_date desc""")
    sheet.table(TableSpec("Topic polls (e.g. presidential approval)", ["Topic", "Pollster", "Field end", "Sample", "Population", "Results", "Source"], [[r[0], r[1], str(r[2]), fmt(r[3]), r[4], r[6] or "—", r[5] or "—"] for r in tp]), 2)

    # voter registration
    sheet.heading("U.S. voter registration", 1)
    reg = _rows(db, """select s.name, c.name, v.county_fips, v.registered_voters, v.dem_registered_voters, v.rep_registered_voters, v.as_of_date
                       from county_voter_registration v join counties c on c.fips=v.county_fips join states s on s.fips=c.state_fips order by s.name, c.name""")
    sheet.note("Registered voters per county as published by each state's election authority (sources by state below). Democratic/Republican counts are blank where the state does not publish party registration by county.")
    sheet.table(TableSpec("Registered voters by county", ["State", "County", "FIPS", "Registered voters", "Democratic", "Republican", "As of"], [[r[0], r[1], r[2], fmt(r[3]), fmt(r[4]), fmt(r[5]), str(r[6])] for r in reg]), 2)
    srcs = _rows(db, """select s.name, v.as_of_date, v.source_url, count(*) from county_voter_registration v join counties c on c.fips=v.county_fips join states s on s.fips=c.state_fips
                        group by s.name, v.as_of_date, v.source_url order by s.name""")
    sheet.table(TableSpec("Voter registration sources by state", ["State", "As of", "Source", "Counties"], [[r[0], str(r[1]), r[2], fmt(r[3])] for r in srcs]), 2)
    byp = _rows(db, """select s.name, p.party, p.registered_count, p.as_of_date, p.source_url from registered_voters_by_party p join states s on s.fips=p.state_fips order by s.name, p.party""")
    sheet.table(TableSpec("Statewide registered voters by party", ["State", "Party", "Registered", "As of", "Source"], [[r[0], r[1], fmt(r[2]), str(r[3]), r[4]] for r in byp]), 2)

    # demographics
    sheet.heading("U.S. county demographics (Census Bureau, American Community Survey)", 1)
    meta = _rows(db, "select vintage, source_url from county_ethnicity limit 1")
    src = f"U.S. Census Bureau, American Community Survey 5-Year Estimates {meta[0][0]}, table-based Summary File: {meta[0][1]} (tables B03002, B01001 and its race iterations, B15003, B19013, B17001, B23025)." if meta else None
    sheet.note(f"Source: {src}" if src else "Source: U.S. Census Bureau ACS 5-Year Estimates.")
    eth = _rows(db, """select s.name, c.name, e.county_fips, e.total_population, e.white_alone, e.black_alone, e.hispanic_latino, e.asian_alone, e.american_indian_alaska_native_alone,
                       e.native_hawaiian_pacific_islander_alone, e.two_or_more_or_other, e.total_voting_age_population, e.white_alone_vap, e.black_alone_vap, e.hispanic_latino_vap, e.asian_alone_vap,
                       e.american_indian_alaska_native_alone_vap, e.native_hawaiian_pacific_islander_alone_vap, e.two_or_more_or_other_vap
                       from county_ethnicity e join counties c on c.fips=e.county_fips join states s on s.fips=c.state_fips order by s.name, c.name""")
    sheet.table(TableSpec("Ethnicity by county (total population, then voting-age population)",
                          ["State", "County", "FIPS", "Total pop.", "White", "Black", "Hispanic/Latino", "Asian", "AI/AN", "NH/PI", "Two+/other", "Voting-age pop.", "White VAP", "Black VAP", "Hisp. VAP", "Asian VAP", "AI/AN VAP", "NH/PI VAP", "Two+/other VAP"],
                          [[r[0], r[1], r[2]] + [fmt(x) for x in r[3:]] for r in eth],
                          note="White = non-Hispanic white alone; Hispanic/Latino of any race; other groups alone and not Hispanic. AI/AN = American Indian and Alaska Native; NH/PI = Native Hawaiian and Pacific Islander."), 2)
    age = _rows(db, """select s.name, c.name, a.county_fips, a.total_population, a.age_18_29, a.age_30_44, a.age_45_64, a.age_65_plus from county_age_distribution a join counties c on c.fips=a.county_fips
                       join states s on s.fips=c.state_fips order by s.name, c.name""")
    sheet.table(TableSpec("Age by county (population 18 and older, by bracket)", ["State", "County", "FIPS", "Total pop.", "18–29", "30–44", "45–64", "65+"], [[r[0], r[1], r[2]] + [fmt(x) for x in r[3:]] for r in age]), 2)
    edu = _rows(db, """select s.name, c.name, e.county_fips, e.population_25_plus, e.no_schooling, e.grade_school, e.some_high_school, e.high_school_diploma, e.some_college, e.associate, e.bachelors, e.masters, e.professional, e.doctorate
                       from county_education e join counties c on c.fips=e.county_fips join states s on s.fips=c.state_fips order by s.name, c.name""")
    sheet.table(TableSpec("Educational attainment by county (highest level, population 25 and older)",
                          ["State", "County", "FIPS", "Pop. 25+", "No schooling", "Grade school (to 8th)", "Some high school", "HS diploma/GED", "Some college", "Associate", "Bachelor's", "Master's", "Professional", "Doctorate"],
                          [[r[0], r[1], r[2]] + [fmt(x) for x in r[3:]] for r in edu]), 2)
    soc = _rows(db, """select s.name, c.name, e.county_fips, e.median_household_income, e.poverty_universe, e.below_poverty, e.civilian_labor_force, e.unemployed
                       from county_socioeconomic e join counties c on c.fips=e.county_fips join states s on s.fips=c.state_fips order by s.name, c.name""")
    sheet.table(TableSpec("Socioeconomic indicators by county", ["State", "County", "FIPS", "Median household income ($)", "Poverty universe", "Below poverty", "Civilian labor force", "Unemployed"], [[r[0], r[1], r[2]] + [fmt(x) for x in r[3:]] for r in soc]), 2)

    # history
    sheet.heading("U.S. historical results", 1)
    hist = _rows(db, """select s.name, h.year, h.office_type, coalesce(h.race_label,''), count(*), sum(h.rep_votes), sum(h.dem_votes), sum(h.other_votes)
                        from historical_county_results h join states s on s.fips=h.state_fips group by s.name, h.year, h.office_type, h.race_label order by s.name, h.year, h.office_type""")
    sheet.table(TableSpec("Past elections: statewide totals from county results", ["State", "Year", "Office", "Race", "Counties", "Republican votes", "Democratic votes", "Other votes"], [[r[0], str(r[1]), str(r[2]), r[3], fmt(r[4]), fmt(r[5]), fmt(r[6]), fmt(r[7])] for r in hist],
                          source="Each state's official past results (the county rows carry their own source URLs in the database; county detail is not reproduced here)."), 2)
    ht = _rows(db, "select s.name, h.election_type, h.year, coalesce(h.party,''), h.turnout_votes, coalesce(h.source_url,''), coalesce(h.notes,'') from historical_turnout h join states s on s.fips=h.state_fips order by s.name, h.year")
    sheet.table(TableSpec("Past primary turnout (votes cast)", ["State", "Type", "Year", "Party", "Votes", "Source", "Notes"], [[r[0], str(r[1]), str(r[2]), r[3], fmt(r[4]), r[5], r[6]] for r in ht]), 2)
    ak = _rows(db, "select district_number, office_type, year, coalesce(race_label,''), rep_votes, dem_votes, other_votes, source_url from ak_house_district_historical_results order by district_number, year")
    sheet.table(TableSpec("Alaska State House districts: past results", ["District", "Office", "Year", "Race", "Republican votes", "Democratic votes", "Other votes", "Source"], [[r[0], str(r[1]), str(r[2]), r[3], fmt(r[4]), fmt(r[5]), fmt(r[6]), r[7]] for r in ak]), 2)


# --------------------------------------------------------------------------- international (JSON files)

def country_of(filename: str) -> str:
    for prefix, country in COUNTRY_OF:
        if filename.startswith(prefix):
            return country
    return "Other"


def add_international_sections(sheet: Sheet) -> None:
    sheet.heading("Part 2 — Elections and polling in other countries", 0)
    sheet.body("Results, seat counts and polling for each country the app covers, as tables of the figures behind its maps. Each table notes its source. Presentation data (colours, photos, map shapes) is omitted; "
               "precinct-level results for Sweden and municipality-level results for Hungary are too fine for a printed datasheet and are not included.")
    groups: dict[str, list[Path]] = defaultdict(list)
    for p in sorted(DATA_DIR.glob("*.json")):
        if p.name in SKIP_FILES or p.name.startswith("us_"):
            continue
        groups[country_of(p.name)].append(p)
    for country in sorted(groups):
        sheet.heading(country, 1)
        for p in groups[country]:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            title = nice_header(p.stem)
            tables = flatten_json(title, data)
            if not tables:
                continue
            sheet.heading(f"{title}  ({p.name})", 2)
            sheet.note(f"Source: {source_for(p.name, data)}")
            for t in tables:
                if t.title == f"{title} — overview" and len(t.rows) > 80:
                    continue
                sheet.table(t, 2 if len(tables) > 1 else 2)


# --------------------------------------------------------------------------- build

def build_datasheet(db: Session, output: Path | None = None) -> dict:
    output = Path(output or OUTPUT)
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet = Sheet()
    now = datetime.now(timezone.utc).strftime("%B %d, %Y %H:%M UTC")
    sheet.story.append(Paragraph(esc(TITLE), S_TITLE))
    sheet.body(f"Compiled {now}.")
    sheet.body("This datasheet lists the data currently held by The Election Terminal as plain tables: election results and calendars, polling, voter registration and demographics, "
               "for the United States and each other country covered. It has no charts or maps; every table says what its columns mean and where the data comes from. "
               "Use the PDF's bookmarks panel to jump to a section. Figures are as last collected from each source and can change as counts and polls update; "
               "a dash means the source gave no value (never an estimate).")
    sheet.body("Contents: Part 1 — United States: election dates, race results by state, Senate class notes, polling (race, generic ballot, topic), voter registration, county demographics (ethnicity, age, education, socioeconomic), historical results. "
               "Part 2 — other countries: each country's election results and polling.")
    sheet.page_break()
    add_us_sections(sheet, db)
    sheet.page_break()
    add_international_sections(sheet)
    tmp = output.with_suffix(".tmp.pdf")
    doc = Doc(str(tmp))
    doc.build(sheet.story)
    os.replace(tmp, output)
    return {"path": str(output), "tables": sheet.n_tables, "rows": sheet.n_rows, "bytes": output.stat().st_size, "pages": doc.page}
