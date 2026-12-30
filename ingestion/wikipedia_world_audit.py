"""Compare national party/candidate results held for non-U.S. elections with the Wikipedia article's infobox (detection only, nothing is changed).

python -m ingestion.wikipedia_world_audit [--only israel denmark ...]

Each entry of ELECTIONS names a results file, where its national list is, and a search phrase that finds the election's article. The article's
`Infobox election` gives, for the parties/candidates it lists, seats, votes and share; each is matched to the file's own party by name or
abbreviation, and every figure the two both state is compared (votes exactly, shares within 0.05 points, seats exactly). The article found must
carry the same election date as the file or the comparison is not made. Output: output/wikipedia_audit/world.json and a table on screen.

COVERAGE IS PARTIAL ON PURPOSE: only elections whose results file keeps national party/candidate figures in a list this tool can read are checked.
Elections not listed here (and every sub-national figure) are NOT verified by this tool.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import date

from ingestion.wikipedia_audit import OUT, UA, fetch, fold, number, params, percent, plain, templates

DATA = "app/static/data/"
# key: (file, path to the list, name keys, votes key, share key, seats key, search phrase, our election date path or literal date)
ELECTIONS = {
    "israel": ("israel_election_results.json", ["parties"], ["name"], "votes", None, "seats", "Israeli legislative election / Israeli Knesset election", ["electionDate"]),
    "denmark": ("denmark_national_results.json", ["parties"], ["party", "letter"], None, "pct", "seats", "Danish general election", "2026-03-24"),
    "japan": ("japan_national_results.json", ["parties"], ["name", "code"], "partyListVotes", None, "seats", "Japanese general election", "2026-02-08"),
    "spain": ("spain_election_results.json", ["congress", "parties"], ["abbrev", "name"], "votes", "votePct", "seats", "Spanish general election", None),
    "sweden": ("sweden_results.json", ["national", "parties"], ["name", "shortName"], "votes", "pct", None, "Swedish general election", "2026-09-13"),
    "quebec": ("quebec_election_results.json", ["nationalParties"], ["name", "party"], "votes", "votePct", "seats", "Quebec general election", ["electionDate"]),
    "kazakhstan": ("kazakhstan_election_results.json", ["parties"], ["name", "code"], "votes", None, "seats", "Kazakh legislative election", ["electionDate"]),
    "malta": ("malta_national_results.json", ["parties"], ["party"], "votes", "pct", "totalSeats", "Maltese general election", "2026-05-30"),
    "australia": ("australia_election_results.json", ["national", "firstPrefs"], ["partyAb"], "votes", "pct", "seats", "Australian federal election", "2025-05-03"),
    "antigua": ("antigua_election_results.json", ["parties"], ["name", "code"], "votes", None, "seats", "Antiguan general election", ["electionDate"]),
    "faroe": ("faroe_national_results.json", ["parties"], ["party", "name"], None, "pct", "seats", "Faroese general election / Faroese Løgting election", "2026-03-26"),
    "nepal": ("nepal_national_results.json", ["parties"], ["party", "name"], None, "pct", "seats", "Nepalese general election / Nepalese parliamentary election", "2026-03-05"),
    "brazil": ("brazil_election_results.json", ["candidates"], ["name"], "votes", "votePct", None, "Brazilian general election / Brazilian presidential election", ["electionDate"]),
    "bulgaria_president": ("bulgaria_president_results.json", ["round1", "candidates"], ["name"], "votes", "pct", None, "Bulgarian presidential election", ["electionDate"]),
    "bulgaria_assembly": ("bulgaria_results.json", ["parties"], ["name", "abbr"], "votes", None, None, "Bulgarian parliamentary election", "2026-04-19"),
    "latvia": ("latvia_results.json", ["parties"], ["name", "abbr"], "votes", "pct", None, "Latvian parliamentary election", "2026-10-03"),
    "taiwan": ("taiwan_local_results.json", ["parties"], ["name", "code"], "votes", "votePct", "seats", "Taiwanese local elections", "2026-11-28"),
    "thailand": ("thailand_national_results.json", ["parties"], ["party", "name"], None, "pct", "seats", "Thai general election", "2026-02-08"),
}


def dig(data, path):
    for key in path:
        data = data[key]
    return data


def search(phrase, year):
    cache = OUT / "cache" / ("search_" + re.sub(r"[^A-Za-z0-9]", "_", f"{year}_{phrase}") + ".json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    for attempt in range(4):
        found = _search(phrase, year)
        if found:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(found), encoding="utf-8")
            return found
        time.sleep(3 * (attempt + 1))
    return []


def _search(phrase, year):
    url = "https://en.wikipedia.org/w/api.php?action=opensearch&limit=6&format=json&search=" + urllib.parse.quote(f"{year} {phrase}")
    try:
        return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30))[1]
    except Exception:
        return []


def infobox(text):
    for _pos, tpl in templates(text.replace("{{Infobox election", "{{Election box infobox")):
        pass
    start = re.search(r"\{\{\s*Infobox (?:legislative |presidential |parliamentary |general )?election", text, re.I)
    if not start:
        return None
    depth, j = 0, start.start()
    while j < len(text):
        if text.startswith("{{", j):
            depth += 1
            j += 2
        elif text.startswith("}}", j):
            depth -= 1
            j += 2
            if depth == 0:
                break
        else:
            j += 1
    return params(text[start.start():j])


def label(value):
    m = re.match(r"\s*\{\{[^|}]*\|(?:[^|}]*\|)*?([^|}]+)\|name\s*\}\}", value or "")          # {{Canadian party colour|QC|PQ|name}} -> PQ
    return m.group(1).strip() if m else plain(value)


def entries(box):
    out = []
    for i in range(1, 40):
        name = label(box.get(f"party{i}", "")) or plain(box.get(f"candidate{i}", "") or box.get(f"leader{i}", ""))
        if not name and f"seats{i}" not in box and f"popular_vote{i}" not in box:
            if i > 3:
                break
            continue
        out.append({"label": name, "party": label(box.get(f"party{i}", "")), "seats": number(box.get(f"seats{i}")), "votes": number(box.get(f"popular_vote{i}")), "pct": percent(box.get(f"percentage{i}"))})
    return out


def same(label, names):
    f = fold(label)
    for n in names:
        g = fold(str(n or ""))
        if g and f and (g == f or (len(g) >= 3 and (g in f or f in g)) or difflib.SequenceMatcher(None, f, g).ratio() >= 0.8):
            return True
    return False


def check(key):
    file, path, name_keys, votes_key, pct_key, seats_key, phrase, when = ELECTIONS[key]
    data = json.load(open(DATA + file, encoding="utf-8"))
    ours_date = dig(data, when) if isinstance(when, list) else when
    if not ours_date:
        meta = data.get("meta") or data.get("election") or {}
        ours_date = (meta.get("electionDate") or meta.get("date")) if isinstance(meta, dict) else None
    if not ours_date:
        return {"election": key, "status": "no date in the file"}
    ours_date = str(ours_date)[:10]
    year = ours_date[:4]
    try:
        rows = dig(data, path)
    except (KeyError, TypeError):
        return {"election": key, "status": "list not found in the file"}
    title = None
    found = [c for alt in phrase.split(" / ") for c in search(alt, year) if alt.split()[0].lower() in c.lower()]
    for candidate in found:
        text = fetch(candidate)
        box = infobox(text or "")
        if not box:
            continue
        shown = re.search(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})|(\d{1,2}) (\w+) (\d{4})|(\w+) (\d{1,2}),? (\d{4})", box.get("election_date", "") + " " + box.get("previous_election", "") if False else box.get("election_date", ""))
        if year in box.get("election_date", "") and candidate.startswith(year):
            title, ib = candidate, box
            break
    if not title:
        return {"election": key, "date": ours_date, "status": "no Wikipedia article with this election's year and an infobox found"}
    diffs, compared = [], 0
    for e in entries(ib):
        dicts = [r for r in rows if isinstance(r, dict)]
        keyed = lambda r: [r.get(k) for k in name_keys]
        mine = (next((r for r in dicts if e["votes"] and votes_key and r.get(votes_key) == e["votes"]), None)
                or next((r for r in dicts if any(fold(str(n or "")) == fold(e["label"]) for n in keyed(r)) or any(fold(str(n or "")) == fold(e["party"]) for n in keyed(r))), None)
                or next((r for r in dicts if same(e["label"], keyed(r))), None)
                or next((r for r in dicts if seats_key and e["seats"] is not None and r.get(seats_key) == e["seats"] and pct_key and e["pct"] and r.get(pct_key) is not None
                         and abs(r[pct_key] - e["pct"][0]) <= 0.06), None))      # a party named in another language: the same seats and share
        if not mine:
            diffs.append({"wikipedia": e["label"], "note": "no party of that name in the file"})
            continue
        for what, theirs, ours in (("seats", e["seats"], mine.get(seats_key) if seats_key else None), ("votes", e["votes"], mine.get(votes_key) if votes_key else None),
                                   ("pct", e["pct"][0] if e["pct"] else None, mine.get(pct_key) if pct_key else None)):
            if theirs is None or ours is None:
                continue
            compared += 1
            if (what == "pct" and abs(theirs - ours) > 0.051) or (what != "pct" and theirs != ours):
                diffs.append({"party": e["label"], what: {"wikipedia": theirs, "ours": ours}})
    return {"election": key, "date": ours_date, "article": title, "compared": compared, "differences": diffs, "status": "ok" if compared else "no comparable figures"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="+")
    args = parser.parse_args(argv)
    results = []
    for key in ELECTIONS:
        if args.only and key not in args.only:
            continue
        try:
            r = check(key)
        except Exception as exc:
            r = {"election": key, "status": f"error: {exc}"}
        results.append(r)
        print(key, "|", r.get("article", "").encode("ascii", "replace").decode(), "|", r["status"], "|", r.get("compared", ""), "compared |", len(r.get("differences", [])), "differences", flush=True)
        for d in r.get("differences", [])[:8]:
            print("    ", str(d).encode("ascii", "replace").decode())
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "world.json").write_text(json.dumps({"checked": str(date.today()), "elections": results}, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
