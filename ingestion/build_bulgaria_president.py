"""Builds app/static/data/bulgaria_candidates.json and bulgaria_polls.json for Bulgaria's presidential election of 25 October 2026
(runoff, if needed, on 1 November), from Wikipedia's article on it (see app/services/bulgaria_client.py for the table parsers).

Candidates: every registered candidate pair in ballot order (the draw), with the running mate, who nominated them, and a photo
(the candidate's own article image; the standard placeholder otherwise). Colours: a candidate's colour is the colour the polling table
gives them (the colour of the party that backs them); candidates the table does not colour are neutral grey.

Polls: pairings polled head-to-head in the "Opinion polls" table (undecided and non-voters already excluded by Wikipedia's
recalculation). Each candidate's average is the unweighted mean of the polls in the 30 days before the newest poll; a candidate a poll
does not list is "not polled" there, never zero.

Nothing is written unless at least one qualifying poll and 20 candidate pairs were parsed, so a changed page never blanks the files.

Usage: python -m ingestion.build_bulgaria_president
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

from app.services import bulgaria_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import leader_photos, party_colors
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "bulgaria_candidates"
NEUTRAL = "#8a8f98"
AVERAGE_WINDOW_DAYS = 30
ELECTION_DATE = "2026-10-25"
RUNOFF_DATE = "2026-11-01"


def display(title: str) -> str:
    return re.sub(r"\s*\(.*?\)\s*$", "", title).strip()


def header_colours(wikitext: str) -> dict[str, str]:
    """{candidate article title: "#RRGGBB"} from the colour row of the polling table (the party behind each candidate)."""
    i = wikitext.find("==Opinion polls==")
    table = wikitext[i:]
    row = re.search(r"\n\|-\n(! data-sort-type=\"number\" style=\"[^\n]*\n(?:! data-sort-type[^\n]*\n)+)", table)
    if not row:
        return {}
    specs = re.findall(r"background:(\{\{party color\|[^}]+\}\}|#[0-9A-Fa-f]{6})", row.group(1))
    if len(specs) < 8:
        return {}
    # Columns: Iotova (2), Gyurov (2), Kostadinov, Vasilev, Mihaylov, Hristanov -- the first colour of each candidate.
    picked = [specs[k] for k in (0, 2, 4, 5, 6, 7)]
    templates = [re.sub(r"^\{\{party color\|(.*)\}\}$", r"\1", s) for s in picked if s.startswith("{{")]
    resolved = party_colors(templates) if templates else {}
    out = {}
    for title, spec in zip(("Iliana Iotova", "Andrey Gyurov", "Kostadin Kostadinov (politician)", "Radostin Vasilev", "Ivelin Mihaylov", "Ivan Hristanov"), picked):
        out[title] = spec if spec.startswith("#") else resolved.get(re.sub(r"^\{\{party color\|(.*)\}\}$", r"\1", spec), NEUTRAL)
    return out


def build_polls(polls: list[client.Poll], names: dict[str, str], colours: dict[str, str], photos: dict[str, str | None]) -> dict:
    dated = sorted((p for p in polls if p.field_end), key=lambda p: p.field_end, reverse=True)
    newest = date.fromisoformat(dated[0].field_end) if dated else None
    window = [p for p in dated if date.fromisoformat(p.field_end) >= newest - timedelta(days=AVERAGE_WINDOW_DAYS)] if newest else []
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in window:
        for title, value in poll.pct.items():
            sums[title] = sums.get(title, 0.0) + value
            counts[title] = counts.get(title, 0) + 1
    averaged = sorted(
        ({"party": names.get(t, display(t)), "fullName": names.get(t, display(t)), "avgPct": round(sums[t] / counts[t], 2), "pollCount": counts[t],
          "color": colours.get(t, NEUTRAL), "leader": None, "photo": photos.get(t)} for t in sums),
        key=lambda a: -a["avgPct"])
    return {"averaged": averaged, "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(window)},
            "polls": [{"pollster": p.pollster, "fieldDate": p.field_end, "sampleSize": p.sample, "sourceUrl": p.source_url,
                       "partyPct": {names.get(t, display(t)): v for t, v in p.pct.items()}} for p in dated]}


def main() -> None:
    text = fetch_wikitext(client.PRESIDENTIAL_PAGE)
    if not text:
        raise RuntimeError("could not fetch the presidential election article")
    candidates = client.parse_candidates(text)
    polls = client.parse_polls(text)
    if len(candidates) < 20 or not polls:
        raise RuntimeError(f"parsed {len(candidates)} candidates and {len(polls)} polls; keeping the existing files")
    colours = header_colours(text)
    titled = {c.title: c.name for c in candidates if c.title}
    photos = leader_photos({t: n for t, n in titled.items()}, photo_dir=PHOTO_DIR, url_prefix="/static/images/bulgaria_candidates")
    names = {t: display(t) for t in {k for p in polls for k in p.pct}}
    names.update(titled)
    atomic_write_json(DATA / "bulgaria_candidates.json", {
        "election": {"date": ELECTION_DATE, "runoffDate": RUNOFF_DATE, "sourceUrl": "https://en.wikipedia.org/wiki/2026_Bulgarian_presidential_election"},
        "candidates": [{"number": c.number, "name": c.name, "runningMate": c.running_mate, "nominatedBy": c.nominated_by, "experience": c.experience,
                        "photo": photos.get(c.title) if c.title else None, "color": colours.get(c.title, NEUTRAL) if c.title else NEUTRAL}
                       for c in candidates]})
    atomic_write_json(DATA / "bulgaria_polls.json", {"president": build_polls(polls, names, colours, photos)})
    print(f"Wrote bulgaria_candidates.json ({len(candidates)} pairs) and bulgaria_polls.json ({len(polls)} polls)")


if __name__ == "__main__":
    main()
