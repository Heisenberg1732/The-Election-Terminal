"""Add official valid-vote denominators to the 2026 Scottish and Welsh results."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from openpyxl import load_workbook
import requests

from app.services import vote_shares
from ingestion.atomic_write import atomic_write_json

DATA = Path(__file__).resolve().parents[1] / "app/static/data"
SCOTLAND_URL = "https://spice-spotlight.scot/wp-content/uploads/2026/05/Election-2026-tools-data-2.xlsx"
WALES_URL = "https://vote.wales/election-results/"


def normalize(value):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower())


def scotland_valid_votes(content):
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    units = defaultdict(dict)
    try:
        for year, constituency, region, party, votes, total, share in list(workbook["Tool 4 Regional data"].values)[1:]:
            if year != 2026:
                continue
            if not isinstance(total, int) or total <= 0:
                raise ValueError(f"Invalid regional vote denominator for {constituency}")
            previous = units[region].setdefault(constituency, total)
            if previous != total:
                raise ValueError(f"Conflicting regional vote denominators for {constituency}")
    finally:
        workbook.close()
    if len(units) != 8 or sum(len(values) for values in units.values()) != 73:
        raise ValueError("Expected all eight regions and 73 constituency regional-vote totals")
    return {normalize(region): sum(values.values()) for region, values in units.items()}


def wales_valid_votes(html):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.find("h2", string="Total valid votes cast")
    value = title.parent.select_one(".results__meta-content") if title else None
    if not value or not re.fullmatch(r"[\d,]+", value.get_text(strip=True)):
        raise ValueError("Exact Welsh constituency valid-vote total unavailable")
    return int(value.get_text(strip=True).replace(",", ""))


def download(url):
    response = requests.get(url, timeout=40)
    response.raise_for_status()
    return response


# Independents and the parties that won nothing, together: the figure is the official total of valid votes less the parties listed.
WALES_OTHERS = {"code": "OTHERS", "name": "Others", "seats": 0}
SCOTLAND_OTHERS = {"code": "OTHERS", "name": "Others", "constituencySeats": 0, "listSeats": 0, "totalSeats": 0}


def build():
    scotland = json.loads((DATA / "scotland_parliament_region_results.json").read_bytes())
    denominators = scotland_valid_votes(download(SCOTLAND_URL).content)
    for region in scotland.values():
        total = denominators[normalize(region["name"])]
        if sum(p.get("regionalVotes", 0) for p in region["parties"]) > total:
            raise ValueError(f"Scottish party votes exceed valid ballots in {region['name']}")
        region.update(totalRegionalVotes=total, voteSourceUrl=SCOTLAND_URL)
        region["parties"] = vote_shares.add_others(region["parties"], total, row=SCOTLAND_OTHERS, votes_key="regionalVotes", pct_key="regionalPct")

    wales = json.loads((DATA / "senedd_constituency_results.json").read_bytes())
    soup = BeautifulSoup(download(WALES_URL).text, "html.parser")
    links = {normalize(a.get_text()): urljoin(WALES_URL, a["href"]) for a in soup.select("a[href^='/election-results/']")}
    jobs = [(constituency, links[normalize(constituency["name"])]) for constituency in wales.values()]
    if len(jobs) != 16:
        raise ValueError("Expected all 16 Welsh constituencies")
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(download, [url for constituency, url in jobs]))
    for (constituency, url), response in zip(jobs, responses):
        total = wales_valid_votes(response.text)
        if sum(p.get("votes", 0) for p in constituency["parties"]) > total:
            raise ValueError(f"Welsh party votes exceed valid ballots in {constituency['name']}")
        constituency.update(totalValidVotes=total, voteSourceUrl=url)
        constituency["parties"] = vote_shares.add_others(constituency["parties"], total, row=WALES_OTHERS)
    atomic_write_json(DATA / "scotland_parliament_region_results.json", scotland)
    atomic_write_json(DATA / "senedd_constituency_results.json", wales)
    print("Added official valid-vote totals for eight Scottish regions and 16 Welsh constituencies")


if __name__ == "__main__":
    build()
