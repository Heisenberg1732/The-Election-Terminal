"""Daily public aggregate supplements for counties missing early-voter party data.

Texas: observed March *early/mail* primary participation, NOT registered party
or November candidate votes. Louisiana: registered party of all early/mail voters.
These profiles never replace, add to, or rescale the existing turnout counts.
Only aggregate counts are downloaded; no names, addresses or voter IDs.
"""
from __future__ import annotations

import io
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

import requests

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app/static/data/early_vote_county_parties.json"
TX_URL = "https://raw.githubusercontent.com/sujaynadkarni/texas-senate-forecast-2026/main/data/primary_layer.json"
TX_PAGE = "https://sujaynadkarni.github.io/texas-senate-forecast-2026/early.html"
LA_URL = "https://electionstatistics.sos.la.gov/Data/Early_Voting_Statistics/statewide/2026_1103_StatewideStats.pdf"
MAX_BYTES = 4 * 1024 * 1024
COUNTS = ("total", "dem", "rep", "ind", "unknown")


class ProfileError(ValueError):
    """An invalid or unavailable source must leave the last good profile intact."""


def _count(value) -> int:
    if type(value) is not int or value < 0:
        raise ProfileError("Expected a nonnegative integer count")
    return value


def validate_counts(row: dict) -> dict:
    counts = {key: _count(row[key]) for key in COUNTS}
    if sum(counts[key] for key in COUNTS[1:]) != counts["total"]:
        raise ProfileError("Party counts do not sum to the profile total")
    return counts


def _date(value: str, *, now: datetime | None = None) -> str:
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ProfileError("Missing/invalid source date") from exc
    today = (now or datetime.now(timezone.utc)).date()
    if not date(2026, 10, 1) <= day <= min(today, date(2026, 11, 3)):
        raise ProfileError("Source date is outside the 2026 general early-voting window")
    return day.isoformat()


def parse_texas(document: dict, *, now: datetime | None = None) -> dict:
    try:
        day = datetime.strptime(document["through"], "%m/%d/%Y").date().isoformat()
        day = _date(day, now=now)
        fetched = datetime.fromisoformat(document["fetched"])
        if fetched.tzinfo is None or fetched.date().isoformat() < day:
            raise ProfileError("Texas retrieval date precedes its roster date")
        counties = {}
        sums = dict.fromkeys(("voters", "dem", "rep", "both", "none"), 0)
        for name, row in document["counties"].items():
            for key in sums:
                sums[key] += _count(row[key])
            counts = validate_counts({"total": row["voters"], "dem": row["dem"], "rep": row["rep"], "ind": 0,
                                      "unknown": row["none"] + row["both"]})
            # Empty/unposted rosters provide no evidence of a county's party mix.
            if counts["total"]:
                counties[name] = {**counts, "no_history": row["none"], "conflicting_history": row["both"]}
        if len(document["counties"]) != 254 or not counties or any(sums[k] != document["total"][k] for k in sums):
            raise ProfileError("Texas county coverage/statewide reconciliation failed")
    except (KeyError, TypeError, ValueError) as exc:
        raise ProfileError(f"Invalid Texas aggregate: {exc}") from exc
    return {"asOfDate": day, "basis": "primary_history", "basisLabel": "2026 primary early/mail history", "scope": "early_rosters",
            "source": {"name": "Sujay Nadkarni / Texas SOS roster aggregates", "url": TX_PAGE, "dataUrl": TX_URL},
            "note": "Observed March 2026 early/mail primary participation, not registration or November votes. "
                    "Primary Election Day voters are absent from the free history lists. No match or conflicting history stays unknown. "
                    "Roster retrieval date; individual counties may report with a lag.",
            "counties": counties}


def parse_louisiana_text(text: str, *, now: datetime | None = None) -> dict:
    headers = re.findall(r"Election Date\s+(\d+/\d+/\d+)\s+AND Begin Date.*?AND End Date\s+(\d+/\d+/\d+)", text)
    if not headers or any(election != "11/03/2026" for election, _ in headers):
        raise ProfileError("Not Louisiana's November 3, 2026 general-election report")
    dates = {datetime.strptime(day, "%m/%d/%Y").date().isoformat() for _, day in headers}
    if len(dates) != 1:
        raise ProfileError("Louisiana report pages have conflicting dates")
    day = _date(dates.pop(), now=now)
    counties, parish_ids, totals = {}, set(), []
    for line in text.splitlines():
        match = re.fullmatch(r"([A-Z .'-]+)-(\d{2})\s+([\d, ]+)", line.strip())
        if match:
            name, parish_id, values = match.groups()
            numbers = [int(n.replace(",", "")) for n in values.split()]
            if len(numbers) != 16 or name in counties or parish_id in parish_ids:
                raise ProfileError("Changed/duplicate Louisiana parish row")
            total, white, black, race_other, male, female, dem, rep, no_party, other, _, _, inperson, mail, _, _ = numbers
            if total != white + black + race_other or total != inperson + mail or male + female > total:
                raise ProfileError("Louisiana parish counts do not reconcile")
            counties[name] = validate_counts({"total": total, "dem": dem, "rep": rep, "ind": no_party + other, "unknown": 0})
            parish_ids.add(parish_id)
        elif re.match(r"STATE TOTAL\s+[\d,]", line.strip()):
            totals.append([int(n.replace(",", "")) for n in line.split()[2:]])
    if parish_ids != {f"{n:02}" for n in range(1, 65)} or len(totals) != 1 or len(totals[0]) != 16:
        raise ProfileError("Louisiana report must cover all 64 parishes and a statewide total")
    summed = {k: sum(row[k] for row in counties.values()) for k in COUNTS}
    state = totals[0]
    if (summed["total"], summed["dem"], summed["rep"], summed["ind"]) != (state[0], state[6], state[7], state[8] + state[9]):
        raise ProfileError("Louisiana parish/statewide party totals do not reconcile")
    return {"asOfDate": day, "basis": "registration", "basisLabel": "Party registration", "scope": "cast",
            "source": {"name": "Louisiana Secretary of State", "url": LA_URL},
            "note": "Registered party of early in-person and received absentee voters combined; not votes for candidates.", "counties": counties}


def parse_louisiana(content: bytes, *, now: datetime | None = None) -> dict:
    import pdfplumber

    if not content.startswith(b"%PDF-"):
        raise ProfileError("Louisiana source is not a PDF")
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        if not 1 <= len(pdf.pages) <= 4:
            raise ProfileError("Unexpected Louisiana report length")
        return parse_louisiana_text("\n".join(p.extract_text() or "" for p in pdf.pages), now=now)


def download(url: str, previous: dict, *, get: Callable = requests.get) -> tuple[bytes | None, dict]:
    headers = {"User-Agent": "TheElectionTerminal/1.0 (public aggregate early-voter profiles)"}
    if previous.get("etag"):
        headers["If-None-Match"] = previous["etag"]
    elif previous.get("lastModified"):
        headers["If-Modified-Since"] = previous["lastModified"]
    with get(url, headers=headers, timeout=(5, 35), stream=True) as response:
        if response.status_code == 304:
            cached_county = all(type(previous.get(key)) is int and previous[key] >= 0 for key in COUNTS)
            if not previous.get("counties") and not cached_county:
                raise ProfileError("304 without a previous profile")
            return None, {}
        response.raise_for_status()
        chunks, size = [], 0
        for chunk in response.iter_content(64 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ProfileError("Public aggregate exceeds download size limit")
            chunks.append(chunk)
        return b"".join(chunks), {"etag": response.headers.get("ETag"), "lastModified": response.headers.get("Last-Modified")}


def main(only: list[str] | None = None, *, out: Path = OUT, get: Callable = requests.get, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"states": {}}
    states = data.setdefault("states", {})
    report = {"failed": [], "updated": [], "errors": {}}
    for abbr, url, parser in (("TX", TX_URL, lambda body: parse_texas(json.loads(body), now=now)),
                               ("LA", LA_URL, lambda body: parse_louisiana(body, now=now))):
        if only is not None and abbr not in only:
            continue
        old = states.get(abbr, {})
        try:
            body, tokens = download(url, old, get=get)
            entry = parser(body) if body is not None else dict(old)
            if old and entry["asOfDate"] < old["asOfDate"]:
                raise ProfileError("Source date regressed; keeping last good profile")
            # Missing counties on a *new* snapshot remain missing, never backfilled
            # with an older county under the new global source date.
            states[abbr] = {**entry, **tokens, "checkedAt": now.isoformat(), "status": "ok"}
            if body is not None:
                report["updated"].append(abbr)
        except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
            report["failed"].append(abbr)
            report["errors"][abbr] = str(exc)[:250]
            if old:
                states[abbr] = {**old, "checkedAt": now.isoformat(), "status": "kept_unavailable"}
    data.update(builtAt=now.isoformat(), report=report)
    atomic_write_json(out, data)
    return data


if __name__ == "__main__":
    print(json.dumps(main()["report"]))
