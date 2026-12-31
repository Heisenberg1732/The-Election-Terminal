"""The candidate list files of the upcoming presidential elections outside the U.S., kept at what Wikipedia lists as declared (see declared_candidates.py).

One row of WORLD per file. Each run reads every article, then rewrites only the files whose list changed. What a row already held is kept for the same person
(photograph, colour, notes); a new name gets the approved portrait of that name if the manifest has one, and otherwise the page's placeholder -- no picture
is downloaded here. A file that already holds a declared list of two or more is never emptied by one read: an article that was reorganised reads as nobody.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from app.services import declared_candidates as dc
from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "app" / "static" / "data"
NEUTRAL = "#8a8f98"
GENERIC_HEADING = re.compile(r"^(declared |announced |presidential |nominated )?candidates?$|^others?$|^independents?$|^(nominees?|announced|declared|president)$|"
                             r"^presidential election$", re.I)


@dataclass(frozen=True)
class WorldList:
    file: str
    title: str                      # the English Wikipedia article
    shape: str = "presidential"     # how the file's rows are written
    under: str | None = None        # only lists below a heading matching this


# Nigeria 2027 has no row on purpose: nominations are closed and nigeria_candidates.json is the electoral commission's own final list
# (ingestion/build_nigeria_candidates.py), which a Wikipedia "declared" list must not overwrite.
WORLD = (
    WorldList("france_candidates.json", "2027 French presidential election", "france", r"^declared candidates$"),
    WorldList("mongolia_candidates.json", "2027 Mongolian presidential election", "mongolia"),
    WorldList("slovenia_candidates.json", "2027 Slovenian presidential election", "slovenia"),
    WorldList("elsalvador_candidates.json", "2027 Salvadoran presidential election", "elsalvador"),
    WorldList("pres_burundi_candidates.json", "2027 Burundian presidential election"),
    WorldList("pres_kyrgyzstan_candidates.json", "2027 Kyrgyz presidential election"),
    WorldList("pres_timor_candidates.json", "2027 East Timorese presidential election"),
    WorldList("pres_southsudan_candidates.json", "2027 South Sudanese general election", under=r"president"),
    WorldList("com_argentina_president_candidates.json", "2027 Argentine general election"),
    WorldList("com_guatemala_president_candidates.json", "2027 Guatemalan general election"),
    WorldList("com_kenya_president_candidates.json", "2027 Kenyan general election"),
    WorldList("com_libya_president_candidates.json", "Next Libyan presidential election"),
    WorldList("com_palestine_president_candidates.json", "2027 Palestinian presidential election"),
)


def fold(name: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", name.casefold()) if c.isalnum())


def party_of(person: dc.Person) -> str | None:
    if person.paren and len(person.paren) <= 60:
        return "Independent" if person.paren.casefold() == "independent" else person.paren
    if person.group:
        return person.group
    return next((h for h in reversed(person.headings) if not GENERIC_HEADING.match(h)), None)


def _linked(value: str) -> tuple[str | None, str]:
    parsed = dc.person_of(value)
    return (parsed[1], parsed[0]) if parsed else (None, "")


def elsalvador_nominees(text: str) -> list[dict]:
    """The article's infobox: each nominated ticket (candidateN, partyN, running_mateN)."""
    fields: dict[str, str] = {}
    for key, value in re.findall(r"^\|\s*(\w+)\s*=[ \t]*([^\n]*)$", dc.clean(text), re.M):
        fields.setdefault(key, value)                    # the infobox comes first; results tables further down reuse the names
    out = []
    for i in range(1, 20):
        title, name = _linked(fields.get(f"candidate{i}", ""))
        if not name:
            break
        mate = _linked(fields.get(f"running_mate{i}", ""))[1]
        out.append({"name": name, "party": dc.plain(dc._unwrap(fields.get(f"party{i}", ""))) or None, "runningMate": mate or None, "wikiTitle": title})
    return out


def fresh_rows(entry: WorldList, text: str) -> list[dict]:
    """The rows the article supports, in its own order, before anything held in the file is carried over."""
    if entry.shape == "elsalvador":
        return elsalvador_nominees(text)
    rows, seen = [], set()
    source = "https://en.wikipedia.org/wiki/" + entry.title.replace(" ", "_")
    for person in dc.declared_people(text, under=entry.under):
        if fold(person.name) in seen:
            continue
        seen.add(fold(person.name))
        party = party_of(person)
        if entry.shape == "france":
            heading = person.headings[-1] if person.headings else ""
            others = heading.casefold() == "others"
            rows.append({"name": person.name, "wikiTitle": person.article, "party": "Independent / other" if others else party_of_heading(heading, party)})
        elif entry.shape == "mongolia":
            rows.append({"name": person.name, "party": party})
        elif entry.shape == "slovenia":
            rows.append({"name": person.name, "experience": person.note or None})
        else:
            rows.append({"name": person.name, "affiliation": party, "status": "declared candidacy", "note": person.note, "source": source})
    return rows


def party_of_heading(heading: str, fallback: str | None) -> str | None:
    """France's list is arranged under one heading per party or alliance."""
    return heading if heading and not GENERIC_HEADING.match(heading) else fallback


def merge_rows(entry: WorldList, fresh: list[dict], held: list[dict]) -> list[dict]:
    """The new list, each person keeping what the file already knew about them."""
    old = {fold(r.get("name", "")): r for r in held}
    colours = {r["party"]: r["color"] for r in held if r.get("party") and r.get("color") and r["color"] != NEUTRAL}
    out = []
    for row in fresh:
        before = old.get(fold(row["name"]), {})
        kept = {**row}
        for key, value in before.items():
            if key not in kept or kept[key] in (None, ""):
                kept[key] = value
        kept["status"] = row.get("status", kept.get("status"))
        if kept["status"] is None:
            del kept["status"]
        kept["photo"] = before.get("photo") or portrait_manifest.canonical_for(row["name"])
        kept["color"] = before.get("color") or colours.get(row.get("party")) or NEUTRAL
        if entry.shape == "slovenia":
            kept.setdefault("announced", None)
        out.append(kept)
    return out


def still_named(text: str, held: list[dict]) -> bool:
    """A held person is still in the article's candidate list: reading nobody then means the list changed its shape, not that they left."""
    listed = " ".join(body for _level, title, _headings, body in dc.sections(dc.clean(text)) if dc.BALLOT_LIST.match(title))
    return any(row.get("name") and row["name"] in listed for row in held)


def apply(entry: WorldList, text: str | None, data_dir: Path = DATA) -> str | None:
    """Rewrites one file from its article. Returns what changed, or None."""
    path = data_dir / entry.file
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        current = {}
    held = current.get("candidates") or []
    declared_file = current.get("basis") == "declared"
    rows = merge_rows(entry, fresh_rows(entry, text), held) if text else []
    if text is None and declared_file:
        return None                                       # the article is gone or renamed: the last list stands until it is pointed at the right one
    if not rows and declared_file and held and (len(held) > 1 or still_named(text, held)):
        logger.warning("Declared candidates: %s now reads as nobody; keeping the %d held", entry.title, len(held))
        return None
    new = {"basis": "declared", "sourceUrl": "https://en.wikipedia.org/wiki/" + entry.title.replace(" ", "_"), "candidates": rows}
    if path.exists() and new == current:
        return None
    atomic_write_json(path, new)
    before, after = {fold(r.get("name", "")) for r in held}, {fold(r["name"]) for r in rows}
    return f"{entry.file}: {len(rows)} listed (+{len(after - before)} -{len(before - after)})"


def sync(entries: tuple[WorldList, ...] = WORLD, *, fetch=dc.fetch_articles, data_dir: Path = DATA) -> list[str]:
    pages = fetch([e.title for e in entries])
    changes = []
    for entry in entries:
        page = pages.get(entry.title)
        try:
            changed = apply(entry, page[1] if page else None, data_dir)
        except Exception:
            logger.exception("Declared candidates: %s was not rebuilt", entry.file)
            continue
        if changed:
            changes.append(changed)
    return changes


def _only(file: str) -> list[str]:
    return sync(tuple(e for e in WORLD if e.file == file))


def sync_france() -> list[str]:
    return _only("france_candidates.json")


def sync_elsalvador() -> list[str]:
    return _only("elsalvador_candidates.json")
