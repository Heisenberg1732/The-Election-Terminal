"""One reader per state for the newest county voter-registration report on that state's own election office site.

A reader takes (today) and returns a Report -- the newest figures it can find, with the date the report itself says they
are as of -- or None when it finds nothing. Nothing here writes: app/services/registration_updater.py checks every
report against what is held before storing it. Each row is county name -> (registered, Democrats, Republicans), all
categories the state publishes included in "registered", on the same basis the Voter Registration Map already uses for
that state (see ingestion/county_voter_registration.csv's notes).

States whose sites refuse automated downloads (AZ, CO, GA, IA, ME, MT, NY, OH, SC, TN, WI, WY in December 2026) have no
reader and are not worked around.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable
from urllib.parse import urljoin

import requests

HEADERS = {"User-Agent": "TheElectionTerminal/1.0 (official aggregate registration refresh)"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


@dataclass
class Report:
    as_of: date
    url: str
    rows: dict[str, tuple[int, int | None, int | None]]
    basis: str


def fetch(url: str) -> bytes | None:
    """The file, or None when the state has not published it (or does not answer)."""
    try:
        response = requests.get(url, headers=HEADERS, timeout=(10, 60))
    except requests.RequestException:
        return None
    return response.content if response.status_code == 200 and response.content else None


def number(value) -> int:
    text = str(value if value is not None else "").strip().replace(",", "").replace("\n", "")
    if text in ("", "-"):
        return 0
    if not re.fullmatch(r"\d+(\.0)?", text):
        raise ValueError(f"not a count: {value!r}")
    return int(float(text))


def months_back(today: date, count: int = 8):
    """(year, month) for this month and the ones before it, newest first."""
    year, month = today.year, today.month
    for _ in range(count):
        yield year, month
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)


def _links(url: str) -> list[tuple[str, str]]:
    from bs4 import BeautifulSoup
    raw = fetch(url)
    if raw is None:
        return []
    soup = BeautifulSoup(raw, "html.parser")
    return [(a.get_text(" ", strip=True), urljoin(url, a["href"])) for a in soup.find_all("a", href=True)]


def _table_rows(raw: bytes):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(raw, "html.parser")
    return soup, [[cell.get_text(" ", strip=True) for cell in tr.find_all(["td", "th"])] for tr in soup.select("table tr")]


def _workbook(raw: bytes):
    import openpyxl
    return openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)


def _pdf_tables(raw: bytes, pages: int | None = None):
    import fitz
    with fitz.open(stream=raw, filetype="pdf") as document:
        for index in range(len(document) if pages is None else min(pages, len(document))):
            for table in document[index].find_tables().tables:
                yield from table.extract()


def pennsylvania(today: date) -> Report | None:
    url = "https://www.pa.gov/content/dam/copapwp-pagov/en/dos/resources/voting-and-elections/voting-and-election-statistics/currentvotestats.xlsx"
    raw = fetch(url)
    if raw is None:
        return None
    values = list(_workbook(raw)["Reg Voter"].values)
    stamp = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(values[0]))
    header = [str(v or "").strip() for v in values[1]]
    dem, rep, total = header.index("Dem"), header.index("Rep"), header.index("Total Count of All Voters")
    rows = {r[0]: (number(r[total]), number(r[dem]), number(r[rep])) for r in values[2:]
            if isinstance(r[0], str) and str(r[1] or "").isdigit()}
    return Report(date(int(stamp[3]), int(stamp[1]), int(stamp[2])), url, rows, "Department of State current registration statistics (active and inactive).")


def delaware(today: date) -> Report | None:
    for year, month in months_back(today):
        url = f"https://elections.delaware.gov/voter/registrationtotals/pdfs/vrt_PP{year}{month:02d}01.csv"
        raw = fetch(url)
        if raw is None or not raw.lstrip().startswith(b'"State"'):
            continue
        table = list(csv.reader(raw.decode("utf-8-sig").splitlines()))
        rows = {}
        for column, county in enumerate(table[0][2:], 2):
            parties = {r[1].strip().upper(): number(r[column]) for r in table[1:] if len(r) > column and r[1].strip()}
            rows[county] = (sum(parties.values()), parties["DEMOCRATIC"], parties["REPUBLICAN"])
        return Report(date(year, month, 1), url, rows, "County-by-party export, all party and no-party categories.")
    return None


def idaho(today: date) -> Report | None:
    for year, month in months_back(today):
        url = f"https://archive.voteidaho.gov/data/voter-registrations/{year}{month:02d}_CountyTotals.csv"
        raw = fetch(url)
        if raw is None or not raw.lstrip(b"\xef\xbb\xbf").startswith(b"County,"):
            continue
        rows = {r["County"]: (number(r["Total"]), number(r["DEM"]), number(r["REP"]))
                for r in csv.DictReader(raw.decode("utf-8-sig").splitlines()) if r["County"].strip().upper() not in ("TOTAL", "TOTALS", "STATEWIDE")}
        return Report(date(year, month, 1), url, rows, "County totals used by the VoteIdaho.gov dashboard.")
    return None


def oregon(today: date) -> Report | None:
    base = "https://data.oregon.gov/resource/8h6y-5uec.json"
    latest = fetch(base + "?$select=max(date)")
    if latest is None:
        return None
    stamp = json.loads(latest)[0]["max_date"]
    url = f"{base}?$where=date=%27{stamp}%27&$select=county,party,sum(sum_partycount)&$group=county,party&$limit=5000"
    raw = fetch(url)
    if raw is None:
        return None
    counties: dict[str, dict[str, int]] = {}
    for row in json.loads(raw):
        counties.setdefault(row["county"], {})[row["party"]] = number(row["sum_sum_partycount"])
    rows = {name: (sum(p.values()), p.get("Democrat", 0), p.get("Republican", 0)) for name, p in counties.items()}
    return Report(date.fromisoformat(stamp[:10]), url, rows, "Oregon Elections Division open data, summed by county and party.")


def nebraska(today: date) -> Report | None:
    for year, month in months_back(today):
        url = f"https://sos.nebraska.gov/sites/default/files/doc/elections/vrstats/{year}VR/Statewide-{MONTHS[month - 1]}-{year}.pdf"
        raw = fetch(url)
        if raw is None or not raw.startswith(b"%PDF"):
            continue
        header, rows = None, {}
        for r in _pdf_tables(raw):
            cells = [str(c or "").replace("\n", " ").strip() for c in r]
            if cells[0] == "Jurisdiction":
                header = cells
            elif header and cells[0] and cells[0].upper() not in ("GRAND TOTAL", "TOTAL"):
                rows[cells[0]] = (number(cells[header.index("Grand Total")]), number(cells[header.index("Democratic")]), number(cells[header.index("Republican")]))
        return Report(date(year, month, 1), url, rows, "Secretary of State monthly county report.")
    return None


def new_jersey(today: date) -> Report | None:
    for year, month in months_back(today):
        url = f"https://www.nj.gov/state/elections/assets/pdf/svrs-reports/{year}/{year}-{month:02d}-voter-registration-by-county.pdf"
        raw = fetch(url)
        if raw is None or not raw.startswith(b"%PDF"):
            continue
        header, rows = None, {}
        for r in _pdf_tables(raw):
            cells = [str(c or "").strip() for c in r]
            if cells[0].upper() == "COUNTY":
                header = [c.upper() for c in cells]
            elif header and cells[0] and cells[0].upper() not in ("TOTAL", "TOTALS", "STATEWIDE"):
                rows[cells[0]] = (number(cells[header.index("TOTAL")]), number(cells[header.index("DEM")]), number(cells[header.index("REP")]))
        return Report(date(year, month, 1), url, rows, "Statewide voter registration summary by county.")
    return None


def maryland(today: date) -> Report | None:
    for year, month in months_back(today):
        url = f"https://elections.maryland.gov/pdf/vrar/{year}/MSR-{year}_{month:02d}.pdf"
        raw = fetch(url)
        if raw is None or not raw.startswith(b"%PDF"):
            continue
        rows = {}
        for r in _pdf_tables(raw, pages=1):
            cells = [str(c or "").strip() for c in r]
            if len(cells) == 19 and cells[0] and cells[0].upper() not in ("COUNTY", "TOTAL", "TOTALS", "STATE TOTAL"):
                total = number(cells[16])
                if total != sum(number(c) for c in cells[10:16]):
                    raise ValueError(f"Maryland: {cells[0]} does not add up")
                rows[cells[0]] = (total, number(cells[10]), number(cells[11]))
        next_month = date(year + (month == 12), month % 12 + 1, 1)
        return Report(next_month - timedelta(days=1), url, rows, "Total active registration, monthly activity report (dated to the reporting month's end).")
    return None


def florida(today: date) -> Report | None:
    url = "https://dos.fl.gov/elections/data-statistics/voter-registration-statistics/voter-registration-reports/voter-registration-by-county-and-party/"
    raw = fetch(url)
    if raw is None:
        return None
    soup, table = _table_rows(raw)
    stamp = re.search(r"Data as of\s+([A-Z][a-z]+) (\d{1,2}), (\d{4})", soup.get_text(" ", strip=True))
    header = next(r for r in table if r and r[0] == "County")
    dem = next(i for i, c in enumerate(header) if "Democrat" in c)
    rep = next(i for i, c in enumerate(header) if "Republican" in c)
    rows = {r[0]: (number(r[header.index("Totals")]), number(r[dem]), number(r[rep])) for r in table
            if len(r) == len(header) and r[0] and r[0] != "County" and not r[0].lower().startswith("total")}
    return Report(date(int(stamp[3]), MONTHS.index(stamp[1]) + 1, int(stamp[2])), url, rows, "Active registered voters by county and party.")


def north_carolina(today: date) -> Report | None:
    saturday = today - timedelta(days=(today.weekday() - 5) % 7)
    for back in range(6):
        day = saturday - timedelta(weeks=back)
        url = f"https://vt.ncsbe.gov/RegStat/Results/?date={day.isoformat()}"
        raw = fetch(url)
        text = raw.decode("utf-8", "replace") if raw else ""
        start = text.find('"data":{"Data":')
        if start < 0:
            continue
        data = json.JSONDecoder().raw_decode(text[start + len('"data":{"Data":'):])[0]
        if not data:
            continue
        rows = {r["CountyName"]: (number(r["Total"]), number(r["Democrats"]), number(r["Republicans"])) for r in data}
        return Report(day, url, rows, "NCSBE weekly registration statistics.")
    return None


def utah(today: date) -> Report | None:
    import pypdf
    found = []
    for _, url in _links("https://vote.utah.gov/current-voter-registration-statistics/"):
        stamp = re.search(r"/(\d{1,2})\.(\d{1,2})\.(\d{4})-Active-Voters-by-County-and-Party\.pdf", url)
        if stamp:
            found.append((date(int(stamp[3]), int(stamp[1]), int(stamp[2])), url))
    if not found:
        return None
    as_of, url = max(found)
    raw = fetch(url)
    if raw is None:
        return None
    counties: dict[str, dict[str, int]] = {}
    for page in pypdf.PdfReader(io.BytesIO(raw)).pages:
        for line in page.extract_text(extraction_mode="layout").splitlines():
            match = re.match(r"^\s*([A-Za-z ]+?)\s{2,}([A-Za-z ]+?)\s{2,}([\d,]+)\s*$", line)
            if match and match[1].strip().lower() != "county":
                counties.setdefault(match[1].strip(), {})[match[2].strip()] = number(match[3])
    rows = {name: (sum(p.values()), p["Democratic"], p["Republican"]) for name, p in counties.items() if "Republican" in p and "Democratic" in p}
    return Report(as_of, url, rows, "Active voters by county and party, all affiliations.")


def kansas(today: date) -> Report | None:
    index = fetch("https://sos.ks.gov/elections/voter-registration-statistics.html")
    paths = sorted(set(re.findall(r"vr-statistics/\d{4}/\d\d-\d{4}-Voter-Registration-Numbers-by-County\.xlsx", (index or b"").decode("utf-8", "replace"))),
                   key=lambda p: (p.split("/")[1], p.split("/")[2][:2]))
    if not paths:
        return None
    url = "https://sos.ks.gov/elections/" + paths[-1]
    raw = fetch(url)
    if raw is None:
        return None
    values = list(_workbook(raw)["By County"].values)
    header = [str(v or "").strip() for v in values[0]]
    county, total, dem, rep = header.index("County"), header.index("Total"), header.index("Democratic"), header.index("Republican")
    data = [r for r in values[1:] if isinstance(r[county], str) and r[county].strip().lower() not in ("total", "totals", "grand total")]
    stamp = data[0][0]
    if isinstance(stamp, str):
        month, day, year = (int(x) for x in stamp.split("/"))
        stamp = date(year, month, day)
    rows = {r[county]: (number(r[total]), number(r[dem]), number(r[rep])) for r in data}
    return Report(date(stamp.year, stamp.month, stamp.day), url, rows, "Official by-county workbook.")


def kentucky(today: date) -> Report | None:
    import xlrd
    found = []
    for _, url in _links("https://elect.ky.gov/Resources/Pages/Registration-Statistics.aspx"):
        stamp = re.search(r"/voterstats-(?:[A-Za-z]+%20)?([A-Z][a-z]+)%20(\d{4})\.xls$", url)
        if stamp and stamp[1] in MONTHS:
            found.append((date(int(stamp[2]), MONTHS.index(stamp[1]) + 1, 1), url))
    if not found:
        return None
    month, url = max(found)
    raw = fetch(url)
    if raw is None:
        return None
    sheet = xlrd.open_workbook(file_contents=raw).sheet_by_name("By County")
    header = None
    rows = {}
    for index in range(sheet.nrows):
        r = sheet.row_values(index)
        if r and r[0] == "County":
            header = [str(v).strip() for v in r]
        elif header and re.match(r"^\d{3}\s+\S", str(r[0])):
            rows[re.sub(r"^\d+\s*", "", str(r[0])).strip()] = (number(r[header.index("Registered")]), number(r[header.index("Dem")]), number(r[header.index("Rep")]))
    return Report(month, url, rows, "State Board of Elections by-county workbook (dated to the reporting month's start).")


def oklahoma(today: date) -> Report | None:
    import pypdf
    found = []
    for _, url in _links("https://oklahoma.gov/elections/voter-registration/voter-registration-statistics.html"):
        stamp = re.search(r"/(\d{4})-(\d{2})-(\d{2})[-_%20 ]*vrstats-county\.pdf", url)
        if stamp:
            found.append((date(int(stamp[1]), int(stamp[2]), int(stamp[3])), url))
    if not found:
        return None
    as_of, url = max(found)
    raw = fetch(url)
    if raw is None:
        return None
    rows = {}
    columns = None
    for page in pypdf.PdfReader(io.BytesIO(raw)).pages:
        text = page.extract_text(extraction_mode="layout")
        # The party columns are numbered "(1) Libertarian (2) Republican ..." above the table: read their order from the report.
        names = re.findall(r"\(\d\)\s*([A-Za-z]+)", text)
        if names:
            columns = names
        for line in text.splitlines():
            match = re.match(r"^\s*(?:\d{2}\s+)?([A-Za-z .'-]+?)\s{2,}([\d,].*)$", line)
            if not match or columns is None or match[1].strip().lower().startswith(("total", "county", "statewide", "month")):
                continue
            values = [number(v) for v in re.findall(r"\d[\d,]*", match[2])]
            if len(values) == len(columns) + 1 and values[-1] == sum(values[:-1]):
                rows[match[1].strip()] = (values[-1], values[columns.index("Democrat" if "Democrat" in columns else "Democratic")], values[columns.index("Republican")])
    return Report(as_of, url, rows, "State Election Board registration by county.")


def louisiana(today: date) -> Report | None:
    import fitz
    for year, month in months_back(today):
        url = f"https://electionstatistics.sos.la.gov/Data/Registration_Statistics/statewide/{year}_{month:02d}01_sta_comb.pdf"
        raw = fetch(url)
        if raw is None or not raw.startswith(b"%PDF"):
            continue
        rows = {}
        with fitz.open(stream=raw, filetype="pdf") as document:
            # The first two pages are the parish totals: five blocks of total / white / black / other (all, D, R, no party, other).
            for index in (0, 1):
                for match in re.finditer(r"([A-Z][A-Z .'-]+?) - \d{2}\s*\n((?:[\d,]+[ \n]+){20})", document[index].get_text()):
                    values = [number(v) for v in re.findall(r"\d[\d,]*", match[2])]
                    if any(values[j] != sum(values[j + 1:j + 4]) for j in range(0, 20, 4)):
                        raise ValueError(f"Louisiana: {match[1]} does not add up")
                    rows[match[1].strip()] = (values[0], values[4], values[8])
        return Report(date(year, month, 1), url, rows, "Official parish totals, active plus inactive.")
    return None


def virginia(today: date) -> Report | None:
    found = []
    for year in (today.year, today.year - 1):
        page = f"https://www.elections.virginia.gov/resultsreports/registration-statistics/{year}-registration-statistics/"
        for _, url in _links(page):
            stamp = re.search(r"/Monthly_LocalityStatistics_(\d{4})_(\d{2})_(\d{2})_\d+\.csv$", url)
            if stamp:
                found.append((date(int(stamp[1]), int(stamp[2]), int(stamp[3])), url))
        if found:
            break
    if not found:
        return None
    as_of, url = max(found)
    raw = fetch(url)
    if raw is None:
        return None
    rows = {}
    for r in csv.DictReader(raw.decode("utf-8-sig").splitlines()):
        name = re.sub(r"^Locality:\s*\d+\s*-\s*", "", r["Locality"] or "").strip()
        if name and r["TotalRegisteredVoters"]:
            rows[name] = (number(r["TotalRegisteredVoters"]), None, None)
    # An independent city is "Alexandria" here, but "Richmond City" where a county of the same name exists.
    named = {name.upper() for name in rows}
    rows = {(name[:-7] if name.upper().endswith(" COUNTY") else
             name[:-5] if name.upper().endswith(" CITY") and name.upper()[:-5] + " COUNTY" not in named else name): values
            for name, values in rows.items()}
    return Report(as_of, url, rows, "Department of Elections monthly locality statistics, all registered voters (no party registration).")


def district_of_columbia(today: date) -> Report | None:
    found = []
    for _, url in _links("https://www.dcboe.org/data,-maps,-forms/voter-registration-statistics"):
        stamp = re.search(r"Data-Statistics-Report-(\d{1,2})_(\d{4})\.pdf", url)
        if stamp:
            year, month = int(stamp[2]), int(stamp[1])
            found.append((date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1), url))
    if not found:
        return None
    as_of, url = max(found)
    raw = fetch(url)
    if raw is None:
        return None
    rows = {}
    for r in _pdf_tables(raw, pages=1):
        cells = [str(v) for v in r if v is not None and str(v).strip()]
        if len(cells) == 7 and cells[0].strip().isdigit() and 1 <= int(cells[0]) <= 8:
            rows["Ward " + cells[0].strip()] = (number(cells[6]), number(cells[1]), number(cells[2]))
    return Report(as_of, url, rows, "Active registration by ward, monthly report.")


READERS: dict[str, Callable[[date], Report | None]] = {
    "DC": district_of_columbia, "DE": delaware, "FL": florida, "ID": idaho, "KS": kansas, "KY": kentucky, "LA": louisiana, "MD": maryland,
    "NC": north_carolina, "NE": nebraska, "NJ": new_jersey, "OK": oklahoma, "OR": oregon, "PA": pennsylvania, "UT": utah, "VA": virginia,
}
