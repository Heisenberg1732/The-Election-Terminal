"""Client for the Republic Electoral Commission's (RIK) own results service,
used for Serbia's parliamentary elections (the 2023 baseline now, and the
October 25, 2026 election as results come in).

Source: https://www.rik.parlament.gov.rs/542645/rezultati/ ("Резултати избора").
That page is a small JavaScript widget over a JSON service on the same host;
its endpoints and parameters were read from the page's own script
(/js/minified.*.js) and then called directly:

  POST /get-elections/      election_type              -> {"rounds": {id: name}}
  POST /get-regions/        election_type, election_round
                                                       -> {"regions": {id: name}, ...}
  POST /get-municipalities/ election_type, election_round, election_region
                                                       -> HTML <option> list
  POST /get_results/        type, election_round, region, municipality,
                            election_station, should_update_pies
                                                       -> national / region /
                                                          municipality totals

election_type 2 is parliamentary. "Rounds" is RIK's word for an election
event: 341140 is "Парламентарни 2023" and 680072 is "Парламентарни 2026" (the
2026 event already exists; its results are empty until counting starts). Its
units are 7 regions (Belgrade, Vojvodina, Šumadija and Western Serbia, Southern
and Eastern Serbia, Kosovo and Metohija, penal institutions, abroad) holding 192
municipalities (Belgrade's 17 city municipalities, Niš's five, and so on).

Verified against the real 2023 data: the national result (SNS list 1,783,701
votes, 46.75%) and per-municipality results (Ada) parse as expected. Nothing
here has seen a 2026 result row, so a list's name text in 2026 is only
assumed to follow 2023's "<number>. ИЗБОРНА ЛИСТА ..." form; the list number
is read from the row's own count_number.
"""
from __future__ import annotations

import html as html_lib
import json
import re
import time
from dataclasses import dataclass, field
from urllib.parse import quote

import requests

BASE = "https://www.rik.parlament.gov.rs"
RESULTS_PAGE = BASE + "/542645/rezultati/"
PARLIAMENTARY = 2
ROUND_2023 = 341140
HEADERS = {"User-Agent": "TheElectionTerminal/1.0 (election results map)", "X-Requested-With": "XMLHttpRequest"}
REQUEST_PAUSE_SECONDS = 0.1

# RIK region ids
REGION_BELGRADE = 1
REGION_VOJVODINA = 2
REGION_SUMADIJA_WEST = 3
REGION_SOUTH_EAST = 4
REGION_KOSOVO = 5
REGION_PENAL = 100
REGION_ABROAD = 101
SERBIA_REGIONS = (REGION_BELGRADE, REGION_VOJVODINA, REGION_SUMADIJA_WEST, REGION_SOUTH_EAST)


@dataclass
class ListResult:
    number: int
    name: str
    votes: int
    pct: float


@dataclass
class Results:
    electors: int  # registered voters (RIK: total_voters)
    voted: int  # voters who turned out (RIK: available)
    stations_total: int
    stations_processed: int
    as_of: str | None
    valid: int | None = None
    invalid: int | None = None
    lists: list[ListResult] = field(default_factory=list)

    @property
    def has_data(self) -> bool:
        return self.stations_processed > 0 or bool(self.lists)


@dataclass
class Unit:
    id: int
    name: str  # Cyrillic, as RIK gives it
    region: int


def _num(text) -> int:
    digits = re.sub(r"[^\d]", "", str(text or ""))
    return int(digits) if digits else 0


def parse_results(payload: dict) -> Results:
    """The JSON a /get_results/ call answers with -> Results."""
    stat = payload.get("stat_sum_numbers") or {}
    as_of = (stat.get("datetime") or "").strip()
    valid = invalid = None
    pie = (payload.get("sum_config") or {}).get("data", {}).get("datasets") or []
    if pie and len(pie[0].get("data") or []) == 2:
        valid, invalid = pie[0]["data"]
    return Results(
        electors=_num(stat.get("total_voters")),
        voted=_num(stat.get("available")),
        stations_total=_num(stat.get("number_of_stations")),
        stations_processed=_num(stat.get("processed_stations")),
        as_of=as_of if as_of and as_of != "-" else None,
        valid=valid,
        invalid=invalid,
        lists=[
            ListResult(
                number=int(row["count_number"]),
                name=re.sub(r"^\s*\d+\.\s*", "", row.get("list_name") or "").strip(),
                votes=_num(row.get("won_number")),
                pct=float(row.get("won_percent") or 0),
            )
            for row in payload.get("table_data") or []
        ],
    )


def decode_results(text: str) -> dict:
    """The results document in a /get_results/ answer. For the presidential election RIK sends TWO JSON documents back to back -- an empty placeholder and then the real one (seen
    2026-12-25) -- which an ordinary JSON read rejects, so every document in the text is read and the last one that carries figures is used. ValueError when there is none."""
    decoder = json.JSONDecoder()
    found: list[dict] = []
    pos = text.find("{")
    while pos != -1:
        try:
            document, end = decoder.raw_decode(text, pos)
        except ValueError:
            pos = text.find("{", pos + 1)
            continue
        if isinstance(document, dict) and "stat_sum_numbers" in document:
            found.append(document)
        pos = text.find("{", end)
    if not found:
        raise ValueError("RIK's reply holds no results document")
    real = [d for d in found if _num((d.get("stat_sum_numbers") or {}).get("number_of_stations")) or d.get("table_data")]
    return (real or found)[-1]


@dataclass
class Decision:
    title: str  # as published, Cyrillic
    published: int  # Unix time
    by_republic_commission: bool
    url: str | None


def parse_decisions(payload: dict) -> list[Decision]:
    """The JSON a /get-additional-documents call answers with -> decisions."""
    out = []
    for row in payload.get("records") or []:
        links = row.get("extfiles_link") or ""
        links = links if isinstance(links, str) else " ".join(links)
        href = re.search(r'href="([^"]+)"', links)
        title = html_lib.unescape(re.sub(r"<[^>]+>", " ", row.get("document_name") or ""))
        out.append(Decision(
            title=re.sub(r"\s+", " ", title).strip(),
            published=_num(row.get("datetime")),
            by_republic_commission=(row.get("document_bearer") or "").strip() == "Републичка изборна комисија",
            url=BASE + quote(href.group(1), safe="/%()") if href else None,
        ))
    return out


def parse_units(html: str, region: int) -> list[Unit]:
    return [
        Unit(id=int(value), name=re.sub(r"\s+", " ", name).strip(), region=region)
        for value, name in re.findall(r'<option[^>]*value="(\d+)"[^>]*>([^<]*)</option>', html)
        if int(value) > 0
    ]


class RikClient:
    def __init__(self, session: requests.Session | None = None, pause: float = REQUEST_PAUSE_SECONDS):
        self.session = session or requests.Session()
        self.pause = pause
        self._ready = False

    def _post(self, path: str, **data):
        if not self._ready:
            self.session.get(RESULTS_PAGE, headers=HEADERS, timeout=60).raise_for_status()
            self._ready = True
        resp = self.session.post(BASE + path, data=data, headers=HEADERS, timeout=60)
        resp.raise_for_status()
        time.sleep(self.pause)
        return resp

    def rounds(self, election_type: int = PARLIAMENTARY) -> dict[int, str]:
        payload = self._post("/get-elections/", election_type=election_type).json()
        # an election type with no events answers with an empty list, not an object
        rounds = payload.get("rounds") if isinstance(payload, dict) else None
        return {int(k): v for k, v in (rounds or {}).items()}

    def presidential_rounds(self) -> dict[int, tuple[int, str]]:
        """Presidential events RIK lists, as {event id: (election type, name)}.
        RIK's results page lists parliamentary (2), local (3) and provincial (7)
        elections only; a presidential type has not appeared yet, so every type
        id other than those three is searched for an event whose name says
        "Председнички" (presidential)."""
        found: dict[int, tuple[int, str]] = {}
        for election_type in range(1, 13):
            if election_type in (PARLIAMENTARY, 3, 7):
                continue
            for round_id, name in self.rounds(election_type).items():
                if "Председ" in name:
                    found[round_id] = (election_type, name)
        return found

    def decisions(self, round_id: int, election_type: int, since: int = 0, max_pages: int = 400) -> list[Decision]:
        """The decisions the commissions have published for one election, newest first, back to `since` (a Unix time).
        This is RIK's own documents service, the one behind its "Изборна документа" pages: ten decisions a page."""
        out: list[Decision] = []
        for page in range(1, max_pages + 1):
            resp = self.session.get(BASE + "/get-additional-documents", headers=HEADERS, timeout=60, params={
                "page": page, "filters[document-type]": 1, "filters[election-round]": round_id, "filters[municipality-id]": "",
                "filters[election_station]": 0, "filters[additional-document]": 0, "order": 0, "sort": 0, "election_type": election_type,
            })
            resp.raise_for_status()
            time.sleep(self.pause)
            found = parse_decisions(resp.json())
            out.extend(d for d in found if d.published >= since)
            if not found or all(d.published < since for d in found):
                return out
        raise RuntimeError(f"more than {max_pages} pages of RIK decisions since {since}")

    def find_round(self, year: int) -> int | None:
        """The event id of the parliamentary election held in `year`."""
        for round_id, name in self.rounds().items():
            if str(year) in name:
                return round_id
        return None

    def units(self, round_id: int, election_type: int = PARLIAMENTARY) -> list[Unit]:
        out: list[Unit] = []
        for region in (REGION_BELGRADE, REGION_VOJVODINA, REGION_SUMADIJA_WEST, REGION_SOUTH_EAST, REGION_KOSOVO, REGION_PENAL, REGION_ABROAD):
            html = self._post(
                "/get-municipalities/", election_type=election_type, election_round=round_id, election_region=region
            ).text
            out.extend(parse_units(html, region))
        return out

    def results(self, round_id: int, region: int = 0, municipality: int = 0, election_type: int = PARLIAMENTARY) -> Results:
        reply = self._post(
            "/get_results/",
            should_update_pies=1,
            type=election_type,
            election_round=round_id,
            region=region,
            municipality=municipality,
            election_station=0,
        )
        return parse_results(decode_results(reply.content.decode("utf-8-sig", errors="replace")))
