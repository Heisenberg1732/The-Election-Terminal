"""Angola's results from the Comissao Nacional Eleitoral (CNE).

The CNE published the 24 August 2022 count on its own site (resultados2022eleicoesgerais.cne.ao): a page per constituency backed by one JSON file each
(/_next/data/<build>/resultados/<i>.json?scope=<i>), national, the 18 provinces and the consulates. This reads that format. `parse_scope` is proven on the archived 2022 files
(ingestion/angola_data/cne_2022_results.json, tests/test_angola.py). The live fetch is NOT proven for 2027: that election has no results site yet, so nothing is requested until
`resultsBase` is set in ingestion/angola_schedule.json, and the site it names has to be checked against this format (and from the live server) when it appears.

Municipal results: Lei Organica 3/25 requires the CNE to publish results by municipality, but none have been published to build against, so only provinces and the consulates are
read.

Every figure is the National Assembly count ("nac"). A file that does not add up is refused as a whole.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

import requests

from ingestion.build_angola_geography import ID_BY_NAME, PROVINCES, fold

HEADERS = {"User-Agent": "election-map-builder/1.0"}
MAX_BYTES = 4_000_000
ABROAD_NAMES = {"consulados", "diaspora", "exterior", "estrangeiro"}
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


class SourceError(ValueError):
    """The source's figures cannot be used."""


def _count(value, what: str) -> int:
    if isinstance(value, dict):
        value = value.get("nac")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SourceError(f"{what} is not a count: {value!r}")
    return value


def parse_scope(scope: dict) -> dict:
    """One constituency's (or the nation's) figures."""
    parties, seen = [], set()
    for row in scope["partidos"]:
        ident = str(row["siglas"]).strip().upper()
        if not ident or ident in seen:
            raise SourceError(f"missing or repeated list {ident!r} in {scope.get('name')}")
        seen.add(ident)
        colour = str(row.get("color") or "")
        parties.append({
            "id": ident, "sourceName": str(row.get("name") or ident), "color": colour if HEX.match(colour) else None,
            "votes": _count(row["votos"], f"{ident} votes"),
            "provincialSeats": _count(row.get("cargos", {"nac": 0}), f"{ident} provincial seats"),
            "nationalSeats": _count(row.get("cargosCirculo", {"nac": 0}), f"{ident} national seats"),
            "seats": _count(row.get("cargosTotales", {"nac": 0}), f"{ident} seats"),
        })
    valid = _count(scope["votosPartidos"], "valid votes")
    if sum(p["votes"] for p in parties) != valid:
        raise SourceError(f"the lists of {scope.get('name')} do not add up to its {valid} valid votes")
    stations, counted = _count(scope["numStation"], "stations"), _count(scope["pollingNumStation"], "stations counted")
    if counted > stations:
        raise SourceError(f"{scope.get('name')} has more stations counted than it has")
    return {
        "name": str(scope["name"]), "date": scope.get("date"), "registered": _count(scope["census"], "registered voters"), "stations": stations, "stationsCounted": counted,
        "valid": valid, "blank": _count(scope["votosBlancos"], "blank ballots"), "null": _count(scope["votosNulos"], "spoilt ballots"), "cast": _count(scope["votosTotales"], "ballots cast"),
        "parties": sorted(parties, key=lambda p: (-p["votes"], p["id"])),
    }


def check_sums(national: dict, parts: list[dict]) -> None:
    """The provinces and the consulates must add up to the national figures, list by list."""
    for field in ("valid", "cast", "registered"):
        if sum(p[field] for p in parts) != national[field]:
            raise SourceError(f"the constituencies' {field} do not add up to the national figure")
    for party in national["parties"]:
        if sum(row["votes"] for part in parts for row in part["parties"] if row["id"] == party["id"]) != party["votes"]:
            raise SourceError(f"{party['id']}'s constituencies do not add up to its national votes")


def arrange(scopes: list[dict]) -> dict:
    """{"national", "provinces": {id: row}, "abroad"} from the 2027 files: the national scope first, then one per province and the consulates. All 21 provinces must be there."""
    national, provinces, abroad = parse_scope(scopes[0]), {}, None
    for scope in scopes[1:]:
        row = parse_scope(scope)
        name = fold(row["name"])
        if name in ABROAD_NAMES:
            abroad = row
        elif name in ID_BY_NAME and ID_BY_NAME[name] not in provinces:
            provinces[ID_BY_NAME[name]] = row
        else:
            raise SourceError(f"unknown or repeated constituency {row['name']!r}")
    if set(provinces) != set(PROVINCES):
        raise SourceError(f"{len(provinces)} of {len(PROVINCES)} provinces published")
    # Figures part-way through a count can be published at slightly different moments; they are only required to add up when the count is complete.
    if national["stationsCounted"] == national["stations"]:
        check_sums(national, [*provinces.values(), *([abroad] if abroad else [])])
    return {"national": national, "provinces": provinces, "abroad": abroad}


def _checked_base(base: str) -> str:
    parsed = urlsplit(base)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not (host == "cne.ao" or host.endswith(".cne.ao")) or parsed.port not in (None, 443) or parsed.username or parsed.password:
        raise SourceError("the Angola results address must be an https address of cne.ao")
    return f"https://{host}"


def _get(address: str) -> bytes:
    with requests.get(address, headers=HEADERS, timeout=(5, 20), stream=True, allow_redirects=False) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise SourceError(f"{address} did not return data (status {response.status_code})")
        chunks, size = [], 0
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > MAX_BYTES:
                raise SourceError("the results file is larger than expected")
            chunks.append(chunk)
    return b"".join(chunks)


def fetch_scopes(base: str, get=_get) -> list[dict]:
    """The national scope and every constituency's, from the CNE results site at `base`."""
    root = _checked_base(base)
    found = re.search(r'"buildId"\s*:\s*"([A-Za-z0-9_-]{6,64})"', get(root + "/").decode("utf-8", "replace"))
    if not found:
        raise SourceError("the results site no longer has the expected layout")

    def page(index: int) -> dict:
        return json.loads(get(f"{root}/_next/data/{found.group(1)}/resultados/{index}.json?scope={index}").decode("utf-8-sig"))["pageProps"]

    first = page(0)
    children = [int(child["i"]) for child in first.get("scopeChildrenNav") or [] if child.get("l") == 2]
    if not len(PROVINCES) <= len(children) <= len(PROVINCES) + 3:
        raise SourceError(f"the site lists {len(children)} constituencies, not Angola's 21 provinces and abroad")
    return [first["scope"], *(page(index)["scope"] for index in children)]
