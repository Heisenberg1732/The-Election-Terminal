"""Builds app/static/data/bulgaria_results.json: the 19 April 2026 National Assembly election, official results.

Votes, registered electors and voters for every polling section come from the Central Electoral Commission's open-data export
(ingestion/fetch_bulgaria_cik.py fetches it into data/bg_cik/) and are summed per municipality (Sofia: per district), per
constituency (MMC) and for voters abroad. Seats per party per constituency are read from each constituency's CIK result page.
Party names, abbreviations, leaders (with photos), colours and the seat change since 2024 come from Wikipedia (names by the ballot
numbers the CIK prints, tied to Wikipedia's rows by their exact vote totals).

Checked before anything is written: every list's votes must equal Wikipedia's published total for it (and so the CIK's), the 240
seats must add up nationally and per constituency, and constituency totals must equal the sum of their units. Otherwise the build
aborts and the previous file stays.

Usage: python -m ingestion.build_bulgaria_results      (run ingestion.fetch_bulgaria_cik first)
"""
from __future__ import annotations

import collections
import re
from datetime import datetime, timezone
from pathlib import Path

from app.services import bulgaria_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import article_texts, co_leaders, infobox_leaders, leader_photos, party_colors
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "bulgaria_results.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "bulgaria_candidates"
NEUTRAL = "#8a8f98"
TOTAL_SEATS = 240
THRESHOLD_PCT = 4


def clean_name(text: str) -> str:
    text = re.sub(r"<[^>]*>", " ", text)
    return re.sub(r"\s+", " ", re.sub(r"\s*\(.*?\)\s*$", "", text)).strip()


def infobox_value(text: str, field: str) -> str | None:
    m = re.search(rf"^\|[ \t]*{field}[ \t]*=[ \t]*(\S[^\n]*)$", text, re.M)
    return re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>|\{\{[^}]*\}\}|'''|''", "", m.group(1)).strip() if m else None


def pct(votes: int, total: int) -> float:
    return round(votes / total * 100, 3) if total else 0.0


def party_rows(votes: dict[int, int], names: list[int], total: int) -> list[dict]:
    return sorted(({"number": n, "votes": votes.get(n, 0), "pct": pct(votes.get(n, 0), total)} for n in names), key=lambda p: -p["votes"])


def main() -> None:
    secs = client.sections()
    section_votes = client.votes()
    turnout = client.protocols()
    cik_names = client.party_names()
    numbers = sorted(cik_names)

    # ---- sums per unit / constituency / abroad
    units: dict[str, dict] = {}
    mmcs: dict[str, dict] = {}
    abroad = {"votes": collections.Counter(), "registered": 0, "voted": 0, "valid": 0, "nota": 0, "sections": 0}
    mmc_names = client.parse_mmc_names(fetch_wikitext(client.ELECTION_PARTY_PAGE) or "")
    if len(mmc_names) != 31:
        raise RuntimeError("could not read the 31 constituency names from Wikipedia")

    def add(entry: dict, sec_votes: dict[int, int], t: client.Turnout) -> None:
        for n, v in sec_votes.items():
            entry["votes"][n] += v
        entry["registered"] += t.registered
        entry["voted"] += t.voted
        entry["valid"] += t.valid
        entry["nota"] += t.nota
        entry["sections"] += 1

    def blank() -> dict:
        return {"votes": collections.Counter(), "registered": 0, "voted": 0, "valid": 0, "nota": 0, "sections": 0}

    for s in secs:
        t, v = turnout.get(s.code), section_votes.get(s.code)
        if t is None or v is None:
            raise RuntimeError(f"section {s.code} has no protocol or votes")
        if s.abroad:
            add(abroad, v, t)
            continue
        add(units.setdefault(s.unit, blank()), v, t)
        add(mmcs.setdefault(s.mmc, blank()), v, t)
    if len(mmcs) != 31:
        raise RuntimeError(f"expected 31 constituencies, found {len(mmcs)}")

    # ---- seats per constituency
    seats_by_mmc: dict[str, dict[int, int]] = {}
    for mmc in sorted(mmcs):
        page = (client.CACHE / f"mmc_{mmc}.txt").read_text(encoding="utf-8")
        seats_by_mmc[mmc] = client.parse_mmc_seats(page)

    national = collections.Counter()
    for e in mmcs.values():
        national.update(e["votes"])
    national.update(abroad["votes"])
    valid_total = sum(national.values())

    # ---- party metadata from Wikipedia (names by ballot number, tied to the results by exact vote totals)
    wikitext = fetch_wikitext(client.ELECTION_PARTY_PAGE) or ""
    contesting = client.parse_contesting_parties(wikitext)
    results_rows = client.parse_election_results(wikitext)
    abbrs = client.parse_parliamentary_abbreviations(wikitext)
    by_votes = {r["votes"]: r for r in results_rows}
    titles = sorted({r["title"] for r in results_rows if r["title"] and r["title"] != "Independent politician"})
    articles = article_texts(titles) if titles else {}
    colors = party_colors(titles) if titles else {}
    # Some party infoboxes list their leader as `leader2_name` (leader1 being an honorary or former post).
    leaders = {t: infobox_leaders(articles.get(t, "")) or infobox_leaders(re.sub(r"leader[2-4]_name", "leader1_name", articles.get(t, ""), count=1))
               for t in titles}
    photos = leader_photos({t: n for ls in leaders.values() for t, n in ls if t}, photo_dir=PHOTO_DIR,
                           url_prefix="/static/images/bulgaria_candidates")
    parties, seat_total = [], 0
    for n in numbers:
        votes = national[n]
        row = by_votes.get(votes)
        if row is None:
            raise RuntimeError(f"list {n} ({cik_names[n]}) with {votes} votes has no row in Wikipedia's results")
        title = row["title"] if row["title"] != "Independent politician" else None
        listing = contesting.get(n) or {}
        name = clean_name(title or row["name"] or listing.get("name") or cik_names[n])
        if n == 25:
            name = "Independent candidates"
        ls = leaders.get(title, []) if title else []
        abbr = abbrs.get(title) or (infobox_value(articles.get(title, ""), "abbreviation") if title else None)
        abbr = abbr.split("/")[0].strip() if abbr else None
        seats = sum(s.get(n, 0) for s in seats_by_mmc.values())
        if seats != row["seats"]:
            raise RuntimeError(f"list {n}: constituency seats {seats} != Wikipedia {row['seats']}")
        seat_total += seats
        parties.append({
            "number": n, "name": name, "nameBg": cik_names[n], "abbr": abbr, "color": colors.get(title) or row["colour"] or NEUTRAL,
            "leader": " & ".join(d for _t, d in ls) or None,
            "photo": photos.get(ls[0][0]) if ls and ls[0][0] else None, "coLeaders": co_leaders(ls, photos),
            "votes": votes, "pct": pct(votes, valid_total), "seats": seats, "seatChange": row["seatChange"],
        })
    parties.sort(key=lambda p: -p["votes"])
    if seat_total != TOTAL_SEATS:
        raise RuntimeError(f"seats add up to {seat_total}, not {TOTAL_SEATS}")

    # ---- consistency, then output
    for mmc, e in mmcs.items():
        assert sum(seats_by_mmc[mmc].values()) > 0, f"constituency {mmc} has no seats"
        members = [u for k, u in units.items() if k[:2] == mmc]
        assert sum(sum(u["votes"].values()) for u in members) == sum(e["votes"].values()), f"{mmc}: unit votes != constituency votes"

    def unit_json(e: dict) -> dict:
        return {"registered": e["registered"], "voted": e["voted"], "turnoutPct": pct(e["voted"], e["registered"]),
                "valid": sum(e["votes"].values()), "nota": e["nota"], "parties": party_rows(e["votes"], numbers, sum(e["votes"].values()))}

    constituencies = {}
    for i, mmc in enumerate(sorted(mmcs)):
        constituencies[mmc] = {"name": mmc_names[i], **unit_json(mmcs[mmc]), "seats": sum(seats_by_mmc[mmc].values()),
                               "seatsByParty": {str(n): s for n, s in sorted(seats_by_mmc[mmc].items())}}
        for p in constituencies[mmc]["parties"]:
            p["seats"] = seats_by_mmc[mmc].get(p["number"], 0)
    atomic_write_json(OUT, {
        "election": {"date": client.ELECTION_DATE, "seats": TOTAL_SEATS, "thresholdPct": THRESHOLD_PCT, "status": "final",
                     "sourceUrl": client.SOURCE_URL, "partiesSourceUrl": "https://en.wikipedia.org/wiki/2026_Bulgarian_parliamentary_election",
                     "builtAt": datetime.now(timezone.utc).isoformat(timespec="seconds")},
        "national": {"validVotes": valid_total, "nota": sum(e["nota"] for e in mmcs.values()) + abroad["nota"],
                     "registeredInBulgaria": sum(e["registered"] for e in mmcs.values()), "votedInBulgaria": sum(e["voted"] for e in mmcs.values()),
                     "votedAbroad": abroad["voted"]},
        "parties": parties, "constituencies": constituencies,
        "units": {k: unit_json(e) for k, e in sorted(units.items())},
        "abroad": {"voted": abroad["voted"], "valid": sum(abroad["votes"].values()), "sections": abroad["sections"],
                   "parties": party_rows(abroad["votes"], numbers, sum(abroad["votes"].values()))},
    })
    print(f"Wrote bulgaria_results.json: {len(parties)} lists, {len(constituencies)} constituencies, {len(units)} units, "
          f"{sum(1 for p in parties if p['photo'])} leader photos")


if __name__ == "__main__":
    main()
