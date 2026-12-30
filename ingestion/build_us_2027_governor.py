"""Builds the 2027 U.S. gubernatorial elections' ingestion CSVs (Kentucky, Louisiana, Mississippi):

  ingestion/races_candidates_2027.csv    -> python -m ingestion.load_races_candidates ingestion/races_candidates_2027.csv
  ingestion/election_calendar_2027.csv   -> python -m ingestion.load_calendar ingestion/election_calendar_2027.csv

Same pipeline, tables and shapes as the 2026 races: the races/candidates/poll-close rows go in the database (the 2027 rows are kept apart from the 2026
cycle by app/db.py's election-year scoping) and the 2027 U.S. map drills into them with the 2026 governor map's own state/county views.

Sources:
  Dates   each state's own published election calendar:
            Kentucky     primary 18 May, general 2 November 2027 (English Wikipedia's "2027 Kentucky gubernatorial election", citing the Board of Elections)
            Louisiana    Secretary of State's "2027 ELECTIONS" calendar (revised 10/2026): Gubernatorial Primary 9 October, Gubernatorial General 20 November
                         (https://www.sos.la.gov/media/byfpyc5f/elections-calendar-2027.pdf; the dates were "advanced one week in accordance with R.S. 18:402(A)")
            Mississippi  Secretary of State's "Election Calendar 2026-2027": 2027 Primary 3 August (runoff 31 August), General 2 November (runoff 30 November)
                         (https://www.sos.ms.gov/sites/default/files/publications/Election%20Calendar_2026.pdf)
  Candidates  English Wikipedia's "2027 <State> gubernatorial election": only people under a party's "Declared" heading (never potential / declined /
              expressed-interest / announcement-pending), each in that party's primary. A race nobody has declared in keeps its row and no candidates.
  Poll close  each state's statutory general-election close time (The Green Papers' closing-times table), local time + zone; the 2026 calendar rows use the
              same figures. Louisiana's runoffs are not scheduled rows: only dates the calendars list are loaded.

Candidate portraits (each person's own Wikipedia image) are attached to the loaded rows with:  python -m ingestion.build_us_2027_governor --photos

Who is listed on these races is now kept by app/services/declared_candidates_us.py (every 3 hours on the server). This file's own "Declared" reader is crude: on 2026-12-22 it
read article text that is not a person ("WDKY-TV", "Mississippi Highway Patrol"), so re-running it replaces the CSVs with that; review the diff and keep the candidate rows as they are.

Usage: python -m ingestion.build_us_2027_governor
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from ingestion.build_italy_parties import leader_photos
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
GP = "https://www.thegreenpapers.com/G26/closing.phtml?format=gc"
WIKI = "https://en.wikipedia.org/wiki/"
PARTY_CODE = {"Democratic": "DEM", "Republican": "REP", "Independent": "IND"}

# (election_type, party, date, is_runoff) for each race of the state; Louisiana's 9 October jungle primary IS its general election (every candidate, every party,
# one ballot; a majority wins outright), so it is a GENERAL race with the 20 November runoff after it -- it has no Primary at all (Kentucky's and Mississippi's November general elections are deliberately not built yet; Louisiana's
# general is, since its jungle primary has no party primaries ahead of it); poll closes: (label, local time, IANA zone) for the state's general-election close.
STATES = {
    "KY": {"page": "2027 Kentucky gubernatorial election", "date_source": WIKI + "2027_Kentucky_gubernatorial_election",
           "races": [("PRIMARY", "DEM", "2027-05-18", False), ("PRIMARY", "REP", "2027-05-18", False)],
           "closes": [("Eastern KY", "18:00", "America/New_York"), ("Western KY", "18:00", "America/Chicago")], "progressive": True},
    "LA": {"page": "2027 Louisiana gubernatorial election", "date_source": "https://www.sos.la.gov/media/byfpyc5f/elections-calendar-2027.pdf",
           "races": [("GENERAL", "", "2027-10-09", False), ("GENERAL", "", "2027-11-20", True)],
           "closes": [("", "20:00", "America/Chicago")], "progressive": False},
    "MS": {"page": "2027 Mississippi gubernatorial election", "date_source": "https://www.sos.ms.gov/sites/default/files/publications/Election%20Calendar_2026.pdf",
           "races": [("PRIMARY", "REP", "2027-08-03", False), ("PRIMARY", "DEM", "2027-08-03", False)],
           "closes": [("", "19:00", "America/Chicago")], "progressive": False},
}
PARTY_HEADS = {"democratic": "DEM", "republican": "REP", "independent": "IND"}

# Minnesota's special U.S. Senate election (OfficeType.SENATE_SPECIAL, shown to readers simply as "Senate"): Amy Klobuchar, elected governor in November 2026, resigns the seat by her 4 January 2027
# inauguration. Minn. Stat. 204D.28 (https://www.revisor.mn.gov/statutes/cite/204D.28) fills the vacancy at the next "November election" (subd. 4: the first Tuesday after the first Monday of
# November in an odd year = 2 November 2027) because the vacancy occurs more than 11 weeks before the primary (subd. 6), and subd. 7 holds the special primary at the "regular state primary"
# before it, which subd. 5(b) defines in an odd year as the second Tuesday in August = 10 August 2027 (English Wikipedia's "2027 United States Senate special election in Minnesota" gives the same
# dates). Minnesota's primary is partisan, so there is a Democratic (DFL) and a Republican primary. Nobody has declared yet ("potential", "announcement pending" and "declined" names are never
# loaded); the declared-candidates updater (app/services/declared_candidates_us.py) adds people when the article lists them under "Declared".
SENATE_SPECIAL_2027 = {"state": "MN", "date": "2027-11-02", "primary_date": "2027-08-10", "page": "2027 United States Senate special election in Minnesota",
                       "close": ("20:00", "America/Chicago"), "statute": "https://www.revisor.mn.gov/statutes/cite/204D.28"}


def declared(text: str) -> list[tuple[str, str, str]]:
    """(name, party code, wiki title) of each person under a '<Party> ...' heading's 'Declared' sub-heading."""
    out, party, in_declared = [], None, False
    for line in text.splitlines():
        h = re.match(r"^(=+)\s*(.+?)\s*\1\s*$", line)
        if h:
            title = h.group(2).lower()
            for key, code in PARTY_HEADS.items():
                if title.startswith(key):
                    party = code
            in_declared = title == "declared"
            continue
        if in_declared and party and re.match(r"^\*(?!\*)", line):
            m = LINK.search(line)
            if m:
                out.append(((m.group(2) or m.group(1)).strip(), party, m.group(1).strip()))
    return out


def build() -> None:
    race_rows, calendar_rows = [], []
    for abbr, cfg in STATES.items():
        text = fetch_wikitext(cfg["page"]) or ""
        if not text:
            raise RuntimeError(f"{abbr}: article not fetched; keeping the existing files")
        people = declared(text)
        src = WIKI + cfg["page"].replace(" ", "_")
        for etype, party, day, runoff in cfg["races"]:
            names = [n for n, p, _t in people if etype == "PRIMARY" and p == party]
            if not names:
                race_rows.append([abbr, "GOVERNOR", "", etype, party, day, "true" if runoff else "false", "", "", "", "", cfg["date_source"], ""])
            for n in names:
                race_rows.append([abbr, "GOVERNOR", "", etype, party, day, "true" if runoff else "false", n, party, "false", "false", src, ""])
        for day in sorted({r[2] for r in cfg["races"]}):
            for label, local, tz in cfg["closes"]:
                note = ("Statutory general-election close time (The Green Papers' 2026 closing-times table), assumed unchanged for 2027 and for the primary. "
                        f"Election date per {cfg['date_source']}.")
                calendar_rows.append([abbr, day, local, tz, label, note, GP, "true" if cfg["progressive"] else "false"])
        print(abbr, [(n, p) for n, p, _t in people], flush=True)
    sp = SENATE_SPECIAL_2027
    for party in ("DEM", "REP"):
        race_rows.append([sp["state"], "SENATE_SPECIAL", "", "PRIMARY", party, sp["primary_date"], "false", "", "", "", "", sp["statute"], "true"])
    race_rows.append([sp["state"], "SENATE_SPECIAL", "", "GENERAL", "", sp["date"], "false", "", "", "", "", WIKI + sp["page"].replace(" ", "_"), "true"])
    for day, what in ((sp["primary_date"], "Special primary date per Minn. Stat. 204D.28 subd. 5(b) and 7 (" + sp["statute"] + ")"), (sp["date"], "Special election date per " + WIKI + sp["page"].replace(" ", "_"))):
        calendar_rows.append([sp["state"], day, sp["close"][0], sp["close"][1], "",
                              "Statutory general-election close time (The Green Papers' 2026 closing-times table), assumed unchanged for 2027" + (" and for the primary" if day == sp["primary_date"] else "")
                              + f". {what}.", GP, "false"])
    with open(ROOT / "ingestion" / "races_candidates_2027.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["state_abbr", "office_type", "district", "election_type", "party", "election_date", "is_runoff", "candidate_name", "candidate_party",
                    "incumbent", "withdrawn", "source_url", "is_special"])
        w.writerows(race_rows)
    with open(ROOT / "ingestion" / "election_calendar_2027.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["state_abbr", "election_date", "local_close_time", "timezone", "region_label", "notes", "source_url", "reports_progressively"])
        w.writerows(calendar_rows)


def attach_photos() -> None:
    """Sets Candidate.photo_url for the 2027 governor candidates from each person's own Wikipedia image."""
    from app.db import SessionLocal
    from app.models.election import Candidate, Race

    people = []
    for cfg in STATES.values():
        people += declared(fetch_wikitext(cfg["page"]) or "")
    photos = leader_photos({t: n for n, _p, t in people}, photo_dir=ROOT / "app" / "static" / "images" / "us_2027_governor", url_prefix="/static/images/us_2027_governor")
    by_name = {n: photos.get(t) for n, _p, t in people}
    db = SessionLocal()
    db.info["election_year"] = 2027
    n = 0
    for c in db.query(Candidate).join(Race).all():
        if by_name.get(c.name):
            c.photo_url = by_name[c.name]
            n += 1
    db.commit()
    print(f"{n} candidate rows given a portrait")


if __name__ == "__main__":
    import sys

    attach_photos() if "--photos" in sys.argv[1:] else build()
