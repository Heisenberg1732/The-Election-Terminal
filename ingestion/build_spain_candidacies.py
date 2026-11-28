"""Builds app/static/data/spain_candidacies.json: the main parties and alliances that will contest Spain's 29 November 2026 general election, with each candidacy's leading candidate and the
parties inside it.

Source: the "Parties and lists" table of English Wikipedia's "2026 Spanish general election", which cites the Central Electoral Commission's own lists of validly constituted coalitions
(juntaelectoralcentral.es) for this election. It is one table for both chambers and does not say which chamber each candidacy stands in, so nothing here claims that: Senate-only alliances
carry their own names (e.g. "Senate of Progress"), everything else is "contesting the election". Official candidacy lists are proclaimed by the electoral commissions after the deadline
(27 days before polling day); until then this is the main-parties list the table gives. Nothing is filled in: a candidacy whose leader is "to be determined" has none.

Colours and photos come from ingestion/spain_parties.py for the parties tracked there; any other candidacy is drawn grey.

Usage: python -m ingestion.build_spain_candidacies
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from ingestion.load_wikipedia_polls import fetch_wikitext
from ingestion.spain_parties import SPAIN_PARTIES, photo_url

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "spain_candidacies.json"
PAGE = "2026 Spanish general election"
SOURCE = "https://en.wikipedia.org/wiki/2026_Spanish_general_election#Parties_and_lists"
NEUTRAL = "#9AA0A6"
_BY_NAME = {p["name"]: p for p in SPAIN_PARTIES}


def _clean(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<ref.*?</ref>|<ref[^>]*/>", "", text, flags=re.S)
    return re.sub(r"\{\{efn[^{}]*(?:\{\{[^{}]*\}\}[^{}]*)*\}\}", "", text)


def _plain(text: str) -> str:
    text = re.sub(r"<br\s*/?>", " ", text)
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text)
    return re.sub(r"\s+", " ", text.replace("'''", "")).strip()


def candidacy_rows(wikitext: str) -> list[str]:
    start = wikitext.find("===Parties and lists===")
    end = wikitext.find("==Election denialism==")
    if start < 0 or end < 0:
        raise RuntimeError("the Parties and lists section was not found")
    section = _clean(wikitext[start:end])
    table = section[section.index('{| class="wikitable"'):]
    rows = table.split("\n|-\n")
    return [r for r in rows if "Collapsible list" in r]


def parse_row(row: str) -> dict | None:
    head = re.search(r"align=\"center\"\|\s*'''(.*?)'''", row, re.S)
    if not head:
        return None
    abbrev = _plain(head.group(1))
    target = re.search(r"\[\[([^\]|]*)", head.group(1))
    block_start = row.index("{{Collapsible list")
    block_end = row.index("\n}}", block_start)
    block = row[block_start:block_end]
    block = re.sub(r"\{\{smaller\|.*?\}\}", "", block, flags=re.S)                  # the member parties of a member party are not listed separately
    members = [f"{_plain('[[' + m.group(1) + ']]')} ({_plain(m.group(2))})" for m in re.finditer(r"\[\[([^\]]+)\]\]\s*\(([^)\n]+(?:\([^)\n]*\))?[^)\n]*)\)", block)]
    rest = row[block_end + 3:]
    cells = [c.strip() for c in re.split(r"\n\|\s*", rest) if c.strip()]
    cells = [re.sub(r"^\|\s*", "", c) for c in cells]
    leader = None
    for i, cell in enumerate(cells):
        if "[[File:" in cell and i + 1 < len(cells):
            leader = _plain(cells[i + 1])
            break
    if not leader or leader.upper() == "TBD" or leader.lower() == "to be determined":
        leader = None
    tracked = _BY_NAME.get(abbrev) or _BY_NAME.get(abbrev.split("–")[0].strip())
    return {
        "abbrev": abbrev,
        "name": _plain(target.group(1)) if target else abbrev,
        "leader": leader,
        "members": members,
        "color": (tracked or {}).get("color") or NEUTRAL,
        "photo": photo_url(tracked) if tracked and leader and leader == tracked.get("leader") else None,
    }


def build(wikitext: str) -> dict:
    parsed = [c for c in (parse_row(r) for r in candidacy_rows(wikitext)) if c]
    if len(parsed) < 10:
        raise RuntimeError(f"only {len(parsed)} candidacies parsed from the Parties and lists table; refusing to publish a partial list")
    return {"asOf": datetime.now(timezone.utc).date().isoformat(), "source": SOURCE, "candidacies": parsed}


def main() -> None:
    wikitext = fetch_wikitext(PAGE)
    data = build(wikitext)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Wrote spain_candidacies.json ({len(data['candidacies'])} candidacies)")


if __name__ == "__main__":
    main()
