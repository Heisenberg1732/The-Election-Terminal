"""Builds app/static/data/bulgaria_president_results.json: Bulgaria's presidential election (first round 25 October 2026, runoff 1 November if nobody wins a majority of the valid votes), in the
same shape and with the same calling as Brazil's presidential results (ingestion/build_brazil_results.py): ranked candidates with votes and shares, the 31 constituencies and the vote abroad,
the share of polling-station protocols processed, the estimated votes still to come, and the calls (outright majority; advancing to the runoff) with their basis.

Source: the Central Election Commission's results site (app/services/bulgaria_pvr_client.py), using public HTTP with Chrome as a fallback. Candidate names,
photos and colours come from bulgaria_candidates.json (ballot number is the key). Percentages are the CIK's own: the share of ALL valid votes, "I do not support anyone" included (it counts
as valid for the majority).

Municipalities: the commission publishes the numeric protocol of every polling section (app/services/bulgaria_pvr_client.py); each section's candidate distribution is read and summed per
municipality (Sofia: per district), the id of bulgaria_units.geojson. Round-specific caches (data/bg_cik/pvr_sections_*.json) reuse unchanged protocols and re-read changed revisions. The
sums are checked against each constituency's own total, and a constituency whose municipalities do not add up to it publishes none (never an approximation).

Calls: a decision-desk projection (app/services/vote_projection.py) over the constituencies, called at 99.5%, and the CIK's own 100% processed as the final stage. Nothing is called
while the count is "too early".

Usage: python -m ingestion.build_bulgaria_president_results
"""
from __future__ import annotations

import collections
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests

from app.services import bulgaria_pvr_client as cik
from app.services import call_characterization as characterization
from app.services import vote_projection
from ingestion import batch_log
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
OUT = DATA / "bulgaria_president_results.json"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
PROTOCOL_UNITS = 10_000          # processed share is carried as hundredths of a percent of a constituency's protocols
NONE_KEY = "none"


SECTION_BATCH = 300
SECTION_CONCURRENCY = 8
_FETCH_MANY = """async ({paths, conc}) => {
  const out = {}; let i = 0;
  async function worker() { while (i < paths.length) { const p = paths[i++]; try { const r = await fetch(p); out[p] = r.ok ? await r.text() : null; } catch (e) { out[p] = null; } } }
  await Promise.all(Array.from({length: conc}, worker));
  return out;
}"""


@dataclass
class Fetched:
    """One round's pages as read from the CIK: each results page's text, the section codes each constituency lists, and the votes of every section whose protocol is published."""
    pages: dict[str, str]
    listed: dict[str, list[str]] = field(default_factory=dict)
    sections: dict[str, dict] = field(default_factory=dict)      # section code -> {"v": {ballot number: votes}, "n": none-of-the-above votes}
    source_url: str | None = None
    pending_sections: int = 0


def _cache_path(base: str) -> Path:
    token = base.removeprefix("https://results.cik.bg/").replace("/", "_")
    return ROOT / "data" / "bg_cik" / f"pvr_sections_{token}.json"


def _load_cache(base: str) -> dict[str, dict]:
    path = _cache_path(base)
    if not path.exists():
        return {}
    try:
        return {code: {**rec, "v": {int(n): v for n, v in rec["v"].items()}} for code, rec in json.loads(path.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError, KeyError):
        return {}


def _save_cache(base: str, sections: dict[str, dict]) -> None:
    path = _cache_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, sections)


def read_section_protocols(page, base: str, codes_by_mmc: dict[str, list[str]], cache: dict[str, dict], *, round_number: int = 1) -> dict[str, dict]:
    """The votes of every listed section whose numeric protocol is published, fetching only those not cached yet. A section with a protocol this module does not read, or a page that does
    not parse, is simply absent (so its constituency's municipalities fail the totals check below and are not published)."""
    has = cik.parse_has_proto(page.evaluate("async (u) => (await fetch(u)).text()", f"{base.replace('https://results.cik.bg', '')}/protokoli/data.js"))
    base_path = base.replace("https://results.cik.bg", "")
    wanted: dict[str, list[str]] = {}
    for mmc, codes in codes_by_mmc.items():
        for code in codes:
            if code in cache:
                continue
            forms = (has.get(mmc) or {}).get(code[2:].lstrip("0"))
            ks = cik.protocol_requests(code, forms) if forms else None
            if ks:
                wanted[code] = [f"{base_path}/protokoli/256/{mmc}/{code}.{k}.html" for k in ks]
    sections = dict(cache)
    todo = list(wanted.items())
    for start in range(0, len(todo), SECTION_BATCH):
        batch = todo[start:start + SECTION_BATCH]
        paths = [path for _, ps in batch for path in ps]
        html = page.evaluate(_FETCH_MANY, {"paths": paths, "conc": SECTION_CONCURRENCY})
        for code, ps in batch:
            votes: collections.Counter = collections.Counter()
            none = 0
            try:
                for path in ps:
                    if html.get(path) is None:
                        raise cik.CikFormatError("protocol not available")
                    v, n = cik.parse_section_protocol(html[path], round_number=round_number)
                    votes.update(v)
                    none += n
            except cik.CikFormatError:
                continue
            sections[code] = {"v": dict(votes), "n": none}
    return sections


def _fetch_round_browser(base: str) -> Fetched:
    """The national total, the 31 constituencies and the vote abroad, plus every section protocol, read through Chrome."""
    from playwright.sync_api import sync_playwright

    fetched = Fetched(pages={}, source_url=f"{base}/rezultati/index.html")
    with sync_playwright() as p:
        browser = p.chromium.launch(**({"executable_path": str(CHROME)} if CHROME.exists() else {}))
        ctx = browser.new_context(user_agent=USER_AGENT, locale="bg-BG")
        page = ctx.new_page()
        for name in ["index", *cik.MMC_IDS, cik.ABROAD_PAGE]:
            page.goto(f"{base}/rezultati/{name}.html", wait_until="domcontentloaded", timeout=30000)
            fetched.pages[name] = page.inner_text("body")
            if name in cik.MMC_IDS:
                fetched.listed[name] = cik.listed_sections(page.content())
        browser.close()
    fetched.sections = _load_cache(base)
    fetched.pending_sections = sum(len(codes) for codes in fetched.listed.values())
    return fetched


def _fetch_root_browser() -> str:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(**({"executable_path": str(CHROME)} if CHROME.exists() else {}))
        page = browser.new_context(user_agent=USER_AGENT, locale="bg-BG").new_page()
        page.goto(cik.ROOT_URL, wait_until="domcontentloaded", timeout=30000)
        html = page.content()
        browser.close()
    return html


def _http_text(url: str, session) -> str:
    response = session.get(url, timeout=(5, 25))
    response.raise_for_status()
    response.encoding = "utf-8"
    return response.text


def fetch_root_html() -> str:
    try:
        with requests.Session() as session:
            return _http_text(cik.ROOT_URL, session)
    except requests.RequestException:
        return _fetch_root_browser()


def fetch_round(base: str) -> Fetched:
    """Read the public aggregate pages first; publish before loading protocols."""
    try:
        fetched = Fetched(pages={}, source_url=f"{base}/rezultati/index.html")
        with requests.Session() as session:
            for name in ["index", *cik.MMC_IDS, cik.ABROAD_PAGE]:
                html = _http_text(f"{base}/rezultati/{name}.html", session)
                fetched.pages[name] = cik.results_html_text(html)
                if name in cik.MMC_IDS:
                    fetched.listed[name] = cik.listed_sections(html)
        fetched.sections = _load_cache(base)
        fetched.pending_sections = sum(code not in fetched.sections for codes in fetched.listed.values() for code in codes)
        return fetched
    except (requests.RequestException, cik.CikFormatError):
        return _fetch_round_browser(base)


def enrich_round(fetched: Fetched, base: str, *, round_number: int) -> None:
    """Load real municipal protocols, keeping round-specific caches and revisions.

    A changed protocol-form signature invalidates a cached section. No first-
    round protocol can be reused for the runoff, and corrections are re-read.
    """
    cache = _load_cache(base)
    try:
        with requests.Session() as session:
            has = cik.parse_has_proto(_http_text(f"{base}/protokoli/data.js", session))
        kept, wanted = {}, []
        for mmc, codes in fetched.listed.items():
            for code in codes:
                forms = (has.get(mmc) or {}).get(code[2:].lstrip("0"))
                ks = cik.protocol_requests(code, forms) if forms else None
                if not ks:
                    continue
                signature = json.dumps(forms, sort_keys=True)
                if code in cache and cache[code].get("signature") == signature:
                    kept[code] = cache[code]
                else:
                    wanted.append((code, [f"{base}/protokoli/256/{mmc}/{code}.{k}.html" for k in ks], signature))
        local = threading.local()
        sessions = []

        def download(item):
            code, urls, signature = item
            if not hasattr(local, "session"):
                local.session = requests.Session()
                sessions.append(local.session)
            votes, none = collections.Counter(), 0
            try:
                for url in urls:
                    v, n = cik.parse_section_protocol(_http_text(url, local.session), round_number=round_number)
                    votes.update(v)
                    none += n
            except (requests.RequestException, cik.CikFormatError):
                return code, None
            return code, {"v": dict(votes), "n": none, "signature": signature}

        try:
            with ThreadPoolExecutor(max_workers=SECTION_CONCURRENCY) as pool:
                for start in range(0, len(wanted), SECTION_BATCH):
                    for code, record in pool.map(download, wanted[start:start + SECTION_BATCH]):
                        if record:
                            kept[code] = record
                    _save_cache(base, kept)
                    print(f"  round {round_number}: cached {len(kept)} municipality section protocols", flush=True)
        finally:
            for session in sessions:
                session.close()
        fetched.sections = kept
    except (requests.RequestException, cik.CikFormatError) as exc:
        print(f"  protocol discovery unavailable; retaining verified cache ({exc})", file=sys.stderr)
        fetched.sections = cache
    fetched.pending_sections = sum(code not in fetched.sections for codes in fetched.listed.values() for code in codes)


def load_candidates() -> dict[int, dict]:
    data = json.loads((DATA / "bulgaria_candidates.json").read_text(encoding="utf-8"))
    return {c["number"]: c for c in data["candidates"]}


def constituency_names() -> dict[str, str]:
    results = json.loads((DATA / "bulgaria_results.json").read_text(encoding="utf-8"))
    return {k: v["name"] for k, v in results["constituencies"].items()}


def _entry(result: cik.PageResult, roster: dict[int, dict]) -> dict:
    ranked = sorted(result.candidates.items(), key=lambda kv: -kv[1][1])
    total = result.total_valid
    rows = [{"number": n, "name": (roster.get(n) or {}).get("name") or f"Candidate {n}", "votes": votes, "pct": pct} for n, (_, votes, pct) in ranked]
    leader, runner = (rows[0], rows[1]) if len(rows) > 1 and total else (None, None)
    return {
        "candidates": rows, "none": {"votes": result.none_votes, "pct": result.none_pct}, "totalValid": total, "reportingPct": result.processed_pct,
        "leadingNumber": leader["number"] if leader and leader["votes"] else None, "margin": round(leader["pct"] - runner["pct"], 3) if leader and runner and leader["votes"] else None,
        "votesLeft": 0 if result.processed_pct >= 100 else (round(total * (100 - result.processed_pct) / result.processed_pct) if result.processed_pct > 0 else None),
    }


def entry_from_counts(votes: dict[int, int], none: int, processed_pct: float, roster: dict[int, dict]) -> dict:
    """The same entry shape as `_entry`, from summed votes (a municipality's), with shares of all valid votes computed here."""
    total = sum(votes.values()) + none
    rows = sorted(({"number": n, "name": (roster.get(n) or {}).get("name") or f"Candidate {n}", "votes": v, "pct": round(v / total * 100, 3) if total else 0.0}
                   for n, v in votes.items() if v > 0), key=lambda r: -r["votes"])
    leader, runner = (rows[0], rows[1]) if len(rows) > 1 else (rows[0] if rows else None, None)
    return {
        "candidates": rows, "none": {"votes": none, "pct": round(none / total * 100, 3) if total else 0.0}, "totalValid": total, "reportingPct": round(processed_pct, 2),
        "leadingNumber": leader["number"] if leader else None, "margin": round(leader["pct"] - runner["pct"], 3) if leader and runner else None,
        "votesLeft": 0 if processed_pct >= 100 else (round(total * (100 - processed_pct) / processed_pct) if processed_pct > 0 else None),
    }


def unit_blocks(fetched: Fetched, roster: dict[int, dict], *, round_number: int = 1) -> dict[str, dict]:
    """{unit id: entry} for the municipalities (Sofia: districts) of every constituency whose municipalities add up exactly to the constituency's own published total -- the check that
    keeps a partly read or misread constituency from publishing wrong numbers. Reporting is the share of the unit's sections whose protocol is published."""
    units: dict[str, dict] = {}
    for mmc in cik.MMC_IDS:
        codes = fetched.listed.get(mmc) or []
        per_unit: dict[str, dict] = collections.defaultdict(lambda: {"votes": collections.Counter(), "none": 0, "have": 0, "listed": 0})
        for code in codes:
            u = per_unit[cik.unit_of(code)]
            u["listed"] += 1
            rec = fetched.sections.get(code)
            if rec:
                u["votes"].update(rec["v"])
                u["none"] += rec["n"]
                u["have"] += 1
        page = cik.parse_page(fetched.pages[mmc], round_number=round_number)
        summed = collections.Counter()
        for u in per_unit.values():
            summed.update(u["votes"])
        total_none = sum(u["none"] for u in per_unit.values())
        if set(summed) - set(page.candidates) or (page.processed_pct >= 100 and (any(summed.get(n, 0) != v for n, (_, v, _) in page.candidates.items()) or total_none != page.none_votes)):
            print(f"  constituency {mmc}: municipality sums do not match the constituency total; its municipalities are not published", file=sys.stderr)
            continue
        for unit_id, u in per_unit.items():
            if u["have"]:
                units[unit_id] = entry_from_counts(dict(u["votes"]), u["none"], u["have"] / u["listed"] * 100, roster)
    return units


def _units(pages: dict[str, str], *, round_number: int = 1) -> list[vote_projection.ProjectionUnit]:
    units = []
    for name in [*cik.MMC_IDS, cik.ABROAD_PAGE]:
        r = cik.parse_page(pages[name], round_number=round_number)
        counted = {str(n): v for n, (_, v, _) in r.candidates.items()}
        counted[NONE_KEY] = r.none_votes
        units.append(vote_projection.ProjectionUnit(name, "abroad" if name == cik.ABROAD_PAGE else "bg", counted, round(r.processed_pct * PROTOCOL_UNITS / 100), PROTOCOL_UNITS))
    return units


def calls_for_round(national: cik.PageResult, pages: dict[str, str], previous: dict | None, *, round_number: int = 1) -> dict:
    """The outright-majority call and the two advancing places for a first round, plus the Too Early / Too Close label."""
    units = _units(pages, round_number=round_number)
    totals = {str(n): v for n, (_, v, _) in national.candidates.items()}
    totals[NONE_KEY] = national.none_votes
    final = national.processed_pct >= 100 and all(u.done >= u.total for u in units)
    ranked = sorted(((int(k), v) for k, v in totals.items() if k != NONE_KEY), key=lambda kv: -kv[1])
    counted_votes = national.total_valid
    batches = batch_log.record_batch(f"bulgaria_president_r{round_number}", f"{national.processed_pct}:{national.total_valid}")
    common = dict(live=national.processed_pct > 0, is_final=final, counted_votes=counted_votes, fraction_counted=national.processed_pct / 100, batches=batches, contenders=len(ranked))
    early = characterization.characterize(called=False, **common)
    too_early = bool(early and early.state == characterization.TOO_EARLY)

    prior = (previous or {}).get("projection") or {}
    projection_key = "runoff" if round_number == 2 else "majority"
    contenders = {k: v for k, v in totals.items() if k != NONE_KEY} if round_number == 2 else totals
    majority = vote_projection.decide(vote_projection.project(units, contenders, target="plurality" if round_number == 2 else "majority"), previous=prior.get(projection_key), too_early=too_early)
    winner = None
    if final and ranked and (ranked[0][1] > ranked[1][1] if round_number == 2 else ranked[0][1] * 2 > counted_votes):
        winner = ranked[0][0]
    elif not final and majority and majority["state"] == "PROJECTED":
        winner = int(majority["candidate"])

    advancing: list[int] = []
    if winner is None and len(ranked) >= 3:
        first, second, third = ranked[0][0], ranked[1][0], ranked[2][0]
        if final:
            advancing = [first, second]
        else:
            for lead_n, other_n in ((second, third), (first, third)):
                pair = [vote_projection.ProjectionUnit(u.key, u.stratum, {str(lead_n): u.counted.get(str(lead_n), 0), str(other_n): u.counted.get(str(other_n), 0)}, u.done, u.total) for u in units]
                proj = vote_projection.decide(vote_projection.project(pair, {str(lead_n): totals[str(lead_n)], str(other_n): totals[str(other_n)]}), too_early=too_early)
                if proj and proj["state"] == "PROJECTED" and proj["candidate"] == str(lead_n):
                    advancing.append(lead_n)
    settled = winner is not None or len(advancing) >= 2
    label = characterization.as_json(characterization.characterize(called=settled, **common))
    remaining = sum(round(sum(u.counted.values()) * (u.total - u.done) / u.done) for u in units if 0 < u.done < u.total)
    return {
        "winner": winner, "advancing": sorted(advancing), "projection": {projection_key: majority}, "callCharacterization": label, "stage": "final" if final else "counting",
        "remaining": {"estimate": remaining},
    }


def build_round(fetched: Fetched | dict[str, str], roster: dict[int, dict], names: dict[str, str], previous: dict | None, *, round_number: int = 1) -> dict:
    pages = fetched.pages if isinstance(fetched, Fetched) else fetched
    pages = cik.final_pages(pages, round_number=round_number, previous=previous)
    if isinstance(fetched, Fetched):
        fetched.pages = pages                                  # unit_blocks() reads them from here
    national = cik.parse_page(pages["index"], round_number=round_number)
    if set(national.candidates) - set(roster):
        raise cik.CikFormatError("unknown presidential candidate numbers")
    block = _entry(national, roster)
    block["asOf"] = national.as_of
    block["constituencies"] = {}
    for mmc in cik.MMC_IDS:
        local = cik.parse_page(pages[mmc], round_number=round_number)
        if set(local.candidates) != set(national.candidates):
            raise cik.CikFormatError("constituency candidates differ from national candidates")
        entry = _entry(local, roster)
        entry["name"] = names.get(mmc, mmc)
        block["constituencies"][mmc] = entry
    abroad_page = cik.parse_page(pages[cik.ABROAD_PAGE], round_number=round_number)
    if set(abroad_page.candidates) != set(national.candidates):
        raise cik.CikFormatError("abroad candidates differ from national candidates")
    abroad = _entry(abroad_page, roster)
    abroad["name"] = "Abroad"
    block["abroad"] = abroad
    block.update(calls_for_round(national, pages, previous, round_number=round_number))
    if isinstance(fetched, Fetched):
        block["sourceUrl"] = fetched.source_url
        block["municipalitiesPending"] = fetched.pending_sections > 0
        block["sectionCoverage"] = {"read": sum(code in fetched.sections for codes in fetched.listed.values() for code in codes), "listed": sum(map(len, fetched.listed.values()))}
        block["units"] = unit_blocks(fetched, roster, round_number=round_number) if fetched.sections else {}
    return block


def build(round1_pages, runoff_pages, previous: dict | None) -> dict:
    roster = load_candidates()
    names = constituency_names()
    old = previous or {}
    round1 = build_round(round1_pages, roster, names, old.get("round1")) if round1_pages else old.get("round1")
    if not round1:
        raise cik.CikFormatError("no first-round results available")
    data = {
        "generatedBy": "cik-pvr202610", "fetchedAt": datetime.now(timezone.utc).isoformat(), "electionDate": "2026-10-25", "runoffDate": "2026-11-01",
        "sourceUrl": f"{cik.BASE_URL}/tur1/rezultati/index.html", "round1": round1, "round2": old.get("round2"),
    }
    if runoff_pages:
        data["round2"] = build_round(runoff_pages, roster, names, old.get("round2"), round_number=2)
        pair = set(round1.get("advancing") or [])
        if pair and {c["number"] for c in data["round2"]["candidates"]} != pair:
            raise cik.CikFormatError("runoff candidates do not match first-round finalists")
    return data


def publish(data: dict) -> None:
    """Retry brief Windows sharing locks without ever truncating live results."""
    for attempt, delay in enumerate((0, 0.1, 0.25, 0.5, 1.0)):
        if delay:
            time.sleep(delay)
        try:
            atomic_write_json(OUT, data)
            return
        except PermissionError:
            if attempt == 4:
                raise


def main() -> bool:
    """One refresh. Returns True while a count is still in progress (the updater then polls quickly)."""
    previous = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else None
    first_base = f"{cik.BASE_URL}/tur1"
    pages = None if previous and previous.get("round1", {}).get("stage") == "final" else fetch_round(first_base)
    runoff_pages = None
    try:
        runoff_base = cik.discover_runoff_base(fetch_root_html())
    except Exception as exc:
        print(f"  runoff discovery unavailable ({exc}); retaining last good results", file=sys.stderr)
        runoff_base = None
    if runoff_base:
        try:
            runoff_pages = fetch_round(runoff_base)
        except Exception as exc:                                  # the runoff site may exist before it has any page: keep the first round, never blank it
            print(f"  runoff pages at {runoff_base} not readable yet ({exc})", file=sys.stderr)
    data = build(pages, runoff_pages, previous)
    publish(data)
    if runoff_pages:
        enrich_round(runoff_pages, runoff_base, round_number=2)
        data = build(pages, runoff_pages, previous)
        publish(data)
    if pages:
        enrich_round(pages, first_base, round_number=1)
        data = build(pages, runoff_pages, previous)
        publish(data)
    counting = any(r and (r["stage"] != "final" or r.get("municipalitiesPending")) for r in (data["round1"], data["round2"]))
    print(f"Wrote bulgaria_president_results.json (round 1 {data['round1']['reportingPct']}% processed, stage {data['round1']['stage']}"
          f"{', runoff ' + data['round2']['stage'] if data['round2'] else ''})")
    return counting


if __name__ == "__main__":
    main()
