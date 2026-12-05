"""Builds app/static/data/election_backgrounds.json: the short "Background" note shown above an election's results (app/static/js/election_background.js).

The notes are written by hand in ingestion/election_backgrounds/*.json, each from the sources it names; nothing here fetches or generates text. A file holds {"asOf": "YYYY-MM-DD",
"entries": {key: {"title", "summary", "issues": [...], "wiki": [English Wikipedia article titles], "links": [[label, url]]}}}. Keys are the ones election_background.js asks for; a U.S.
state's note is written with its postal code (US-2026-SENATE-GA) and published under its FIPS code, which is what the map holds.

Keep a note about the contest and what is weighing on it going in, even-handed, and only what its sources say. An election with no source worth the name gets no note.

Usage:
  python -m ingestion.build_election_backgrounds
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import quote

from ingestion.atomic_write import atomic_write_json

SOURCE_DIR = Path(__file__).resolve().parent / "election_backgrounds"
OUT_PATH = Path(__file__).resolve().parents[1] / "app" / "static" / "data" / "election_backgrounds.json"

MAX_SUMMARY = 560
MAX_ISSUES = 5
MAX_ISSUE = 170

FIPS = dict(zip(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY AS GU MP PR VI".split(),
    "01 02 04 05 06 08 09 10 11 12 13 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40 41 42 44 45 46 47 48 49 50 51 53 54 55 56 60 66 69 72 78".split(),
))
STATE_KEY = re.compile(r"^(US-\d{4}-[A-Z_]+)-([A-Z]{2})$")


def published_key(key: str) -> str:
    found = STATE_KEY.match(key)
    return f"{found[1]}-{FIPS[found[2]]}" if found else key


def note(key: str, entry: dict, as_of: str) -> dict:
    title, summary, issues = entry["title"].strip(), entry["summary"].strip(), [i.strip() for i in entry.get("issues", [])]
    sources = [{"label": f"Wikipedia: {name}", "url": "https://en.wikipedia.org/wiki/" + quote(name.replace(" ", "_"), safe="_,()'")} for name in entry.get("wiki", [])]
    sources += [{"label": label, "url": url} for label, url in entry.get("links", [])]
    if not title or not summary or len(summary) > MAX_SUMMARY:
        raise ValueError(f"{key}: needs a title and a summary of at most {MAX_SUMMARY} characters (has {len(summary)})")
    if len(issues) > MAX_ISSUES or any(not i or len(i) > MAX_ISSUE for i in issues):
        raise ValueError(f"{key}: at most {MAX_ISSUES} issues of at most {MAX_ISSUE} characters each")
    if not sources or not all(s["url"].startswith("https://") for s in sources):
        raise ValueError(f"{key}: needs at least one https source")
    return {"title": title, "summary": summary, "issues": issues, "asOf": entry.get("asOf", as_of), "sources": sources}


def build(source_dir: Path = SOURCE_DIR) -> dict:
    entries: dict[str, dict] = {}
    for path in sorted(source_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        as_of = date.fromisoformat(data["asOf"]).isoformat()
        for key, entry in data["entries"].items():
            public = published_key(key)
            if public in entries:
                raise ValueError(f"{key} is written twice")
            entries[public] = note(key, entry, as_of)
    return {"entries": dict(sorted(entries.items()))}


def main() -> None:
    data = build()
    atomic_write_json(OUT_PATH, data)
    print(f"Wrote {OUT_PATH.name} ({len(data['entries'])} elections)")


if __name__ == "__main__":
    main()
