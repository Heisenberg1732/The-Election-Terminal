"""The Northern Mariana Islands' 2026 governor election by election district, from the Commonwealth Election Commission's own results page (votecnmi.gov.mp).

The page publishes, for each contest, every candidate's votes in each election district (ED) plus the early-voting (EV) and absentee (ABS) ballots, which the commission counts for the whole
Commonwealth rather than by island. It shows two elections:
  * the 3 Nov 2026 general election -- OFFICIAL, certified 6 Nov 2026 (no ticket won the majority the Constitution requires);
  * the 20 Nov 2026 runoff -- UNOFFICIAL: absentee ballots may arrive until 4 Dec 2026, so it is not final.
Election districts belong to islands as the commission's own per-island contests show (Tinian's Senate contest is counted in ED6 alone, Rota's in ED7 alone, Saipan's in ED1A-ED5 apart from ED4D, the
Northern Islands' mayor by EV and absentee only). Candidate photos the commission itself publishes (data-photo) are recorded for the portrait tool.

Run: python -m ingestion.extract_cnmi_2026_governor
"""
from __future__ import annotations

import html
import json
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ingestion" / "territory_data" / "cnmi_2026_governor.json"
URL = "https://votecnmi.gov.mp/general-election-2026.php"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
EDS = ["ED1A", "ED1B", "ED1C", "ED2", "ED3A", "ED3B", "ED4A", "ED4B", "ED4C", "ED4D", "ED5", "ED6", "ED7"]
ISLAND = {**{ed: "Saipan" for ed in ["ED1A", "ED1B", "ED1C", "ED2", "ED3A", "ED3B", "ED4A", "ED4B", "ED4C", "ED5"]}, "ED6": "Tinian", "ED7": "Rota"}


def page_text() -> tuple[str, str]:
    request = urllib.request.Request(URL, headers={"User-Agent": UA})
    raw = urllib.request.urlopen(request, timeout=120).read().decode("utf-8", "replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", "", raw, flags=re.S)
    return raw, html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)))


def contest(section: str) -> list[dict]:
    """The candidates of the Governor/Lt. Governor contest in one section of the page text."""
    start = section.index("Governor/Lt. Governor")
    end = min(i for i in (section.find("Attorney General", start), section.find("Washington Delegate", start)) if i > 0)
    block = section[start:end]
    table = re.compile(r"(?:ED\w+ )+EV ABS Total (?P<numbers>(?:[\d,]+|—)(?: (?:[\d,]+|—)){15})")
    head = re.compile(
        r".*\s[A-Z] (?P<ticket>[^/]+?) ?/ ?(?P<mate>.+?) (?P<party>Independent|Republican|Democrat|Non-Partisan)(?: Winner)?(?: (?P<rank>\d)(?:st|nd|rd|th))? (?P<votes>[\d,]+) votes (?P<pct>[\d.]+)% $")
    out, at = [], 0
    for m in table.finditer(block):
        segment = block[at:m.start()]
        at = m.end()
        h = head.match(segment)
        assert h, segment[-200:]
        numbers = [None if n == "—" else int(n.replace(",", "")) for n in m.group("numbers").split()]
        assert numbers[15] == int(h.group("votes").replace(",", "")) == sum(n for n in numbers[:15] if n), (h.group("ticket"), numbers)
        out.append({"ticket": h.group("ticket").strip(), "running_mate": h.group("mate").strip(), "party": h.group("party"), "rank": int(h.group("rank")) if h.group("rank") else None, "total": numbers[15],
                    "districts": dict(zip(EDS, numbers[:13])), "early_voting": numbers[13], "absentee": numbers[14]})
    return out


def photos(raw: str) -> dict[str, str]:
    return {html.unescape(name): url for url, name in re.findall(r'data-photo="([^"]+Governor[^"]*)"\s+aria-label="([^"&]+?) ?(?:&mdash;|—)', raw)}


def extract() -> dict:
    raw, text = page_text()
    runoff_at, general_at = text.index("UNOFFICIAL RUN-OFF ELECTION RESULTS"), text.index("OFFICIAL GENERAL ELECTION RESULTS")
    runoff, general = contest(text[runoff_at:general_at]), contest(text[general_at:])
    assert len(runoff) == 2 and len(general) == 3, (len(runoff), len(general))
    certified = re.search(r"OFFICIAL GENERAL ELECTION RESULTS November 3, 2026 (Certified [A-Za-z]+ \d+, \d{4})", text)
    return {"source": URL, "island_of_district": ISLAND, "photos": photos(raw),
            "general": {"date": "2026-11-03", "status": certified.group(1) if certified else None, "candidates": general},
            "runoff": {"date": "2026-11-20", "status": "UNOFFICIAL -- " + (re.search(r"Awaiting ABS ballots due by [A-Za-z]+ \d+", text) or re.search(r"ZZZ|", text)).group(0), "candidates": runoff}}


if __name__ == "__main__":
    data = extract()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    for key in ("general", "runoff"):
        print(key, data[key]["status"], [(c["ticket"], c["total"]) for c in data[key]["candidates"]])
    print(data["photos"])
