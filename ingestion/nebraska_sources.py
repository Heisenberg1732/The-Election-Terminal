"""The files behind Nebraska's municipal map, cached in data/cache/nebraska_precinct/.

* Results: the Secretary of State's own "Precinct Level" export of each contest on https://electionresults.nebraska.gov (one sheet per county, one row per precinct). The site holds the
  November 3, 2026 general only, so there are no primary results by town.
* Precinct outlines of the four counties whose precincts are plain numbers or that split their cities: each county's own current GIS layer (Douglas, Sarpy, Lancaster, Hall).
* Residents: the 2020 Census PL 94-171 blocks.

    python -m ingestion.nebraska_sources          # fetch whatever is missing
"""
from __future__ import annotations

import html
import json
import re
import time
import zipfile
from pathlib import Path

import httpx
import openpyxl

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data/cache/nebraska_precinct"
RESULTS = "https://electionresults.nebraska.gov/resultsSW.aspx"
PAGES = ("type=SW&map=CTY", "type=CG&map=DIST", "type=PA&map=CTY")
BLOCKS = "https://www2.census.gov/programs-surveys/decennial/2020/data/01-Redistricting_File--PL_94-171/Nebraska/ne2020.pl.zip"
NEBRASKA_2020 = 1_961_504                                                         # the 2020 Census count for the state: the blocks must add up to it
# county -> (layer, the field that carries the precinct's name in the results)
LAYERS = {
    "Douglas": ("https://dcgis.org/server/rest/services/Hosted/Precincts_2026_Combined_View/FeatureServer/145", "ward_precinct"),
    "Sarpy": ("https://services.arcgis.com/OiG7dbwhQEWoy77N/arcgis/rest/services/ElectionAdmin_BV_vw/FeatureServer/2", "NAME"),
    "Lancaster": ("https://gis.lincoln.ne.gov/public/rest/services/Planning/Elections/MapServer/7", "PRECINCT"),
    "Hall": ("https://services3.arcgis.com/H1fomogcAqX4720J/arcgis/rest/services/Voting_Precincts_Updated_/FeatureServer/0", "Name"),
}
AGENT = {"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}


def download() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    with httpx.Client(headers=AGENT, follow_redirects=True, timeout=300) as client:
        if not (CACHE / "contests.json").exists():
            _download_results(client)
        for county, (url, _field) in LAYERS.items():
            path = CACHE / f"precincts_{county.lower()}.geojson"
            if not path.exists():
                r = client.get(url + "/query", params={"where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson", "resultRecordCount": 2000})
                r.raise_for_status()
                if not r.json().get("features"):
                    raise ValueError(f"No precincts in {county}'s layer")
                path.write_bytes(r.content)
        if not (CACHE / "ne2020.pl.zip").exists():
            r = client.get(BLOCKS)
            r.raise_for_status()
            (CACHE / "ne2020.pl.zip").write_bytes(r.content)


def _download_results(client: httpx.Client) -> None:
    """The export is the page's own download button: post the page's form back with that button's name."""
    contests = {}
    for query in PAGES:
        page = client.get(f"{RESULTS}?{query}").text
        titles = [" ".join(t.split()) for t in re.findall(r'class="display-results-box-a">\s*<h1>([^<]+)</h1>', page)]
        buttons = re.findall(r"""__doPostBack\('([^']+)',''\)" name="[^"]+" type="button" class="export-button" value="Precinct Level" raceid="(\d+)\"""", page)
        if not buttons or len(buttons) != len(titles):
            raise ValueError(f"{query}: {len(titles)} contests but {len(buttons)} precinct downloads")
        fields = {n: html.unescape(v) for n, v in re.findall(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', page)}
        for title, (target, race_id) in zip(titles, buttons):
            r = client.post(f"{RESULTS}?{query}", data={**fields, "__EVENTTARGET": target, "__EVENTARGUMENT": ""})
            if r.status_code != 200 or r.content[:2] != b"PK":
                raise ValueError(f"{title}: no spreadsheet came back ({r.status_code})")
            (CACHE / f"{race_id}.xlsx").write_bytes(r.content)
            contests[race_id] = {"title": title, "url": f"{RESULTS}?{query}"}
            time.sleep(1)
    (CACHE / "contests.json").write_text(json.dumps(contests, indent=1), encoding="utf-8")


def read_contest(race_id: str) -> tuple[list[str], dict[tuple[str, str], list[int]]]:
    """(candidate names, {(county, precinct): votes}) of one export. The county-wide and totals rows are not precincts."""
    book = openpyxl.load_workbook(CACHE / f"{race_id}.xlsx", read_only=True)
    names: list[str] = []
    rows: dict[tuple[str, str], list[int]] = {}
    try:
        for county in book.sheetnames:
            sheet = list(book[county].iter_rows(values_only=True))
            head = next(i for i, r in enumerate(sheet) if len(r) > 1 and r[1] == "Precinct")
            these = [" ".join(str(h).split()) for h in sheet[head][2:] if h not in (None, "")]
            if names and these != names:
                raise ValueError(f"{race_id}: {county} lists other candidates")
            names = these
            for row in sheet[head + 1:]:
                precinct = str(row[1] or "").strip()
                if not precinct or precinct.upper() == "TOTALS":
                    continue
                votes = [int(v or 0) for v in row[2:2 + len(names)]]
                if precinct.upper() == "COUNTYWIDE":
                    if any(votes):
                        raise ValueError(f"{race_id}: {county} counts votes outside its precincts")
                    continue
                rows[(county, precinct)] = votes
    finally:
        book.close()
    return names, rows


def contests() -> dict[str, dict]:
    return json.loads((CACHE / "contests.json").read_text(encoding="utf-8"))


def blocks() -> list[tuple[float, float, int]]:
    """(longitude, latitude, 2020 residents) of every lived-in Census block."""
    with zipfile.ZipFile(CACHE / "ne2020.pl.zip") as archive:
        text = archive.read("negeo2020.pl").decode("latin-1")
    out = []
    for line in text.splitlines():
        f = line.split("|")
        if len(f) > 93 and f[2] == "750" and int(f[90]):
            out.append((float(f[93]), float(f[92]), int(f[90])))
    if sum(p[2] for p in out) != NEBRASKA_2020:
        raise ValueError("The Census blocks do not add up to the 2020 count")
    return out


if __name__ == "__main__":
    download()
    print("cached:", len(contests()), "contests,", len(LAYERS), "precinct layers, Census blocks")
