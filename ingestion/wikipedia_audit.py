"""Compare the votes this app holds with Wikipedia's election result boxes (2026 U.S. Senate, Governor, House) and list every difference.

python -m ingestion.wikipedia_audit [--office SENATE GOVERNOR HOUSE] [--state CO ...] [--refresh]

DETECTION ONLY. Wikipedia is not a source of figures here: it finds the races worth looking at, and the box's own cited official document (the
`<ref>` in its title, usually the state's abstract of votes) is what a correction is read from. Nothing in the database is changed.
Pages are cached under output/wikipedia_audit/cache (one fetch per page, 0.5 s apart, backing off when the site is busy).
Result: output/wikipedia_audit/differences.json and .csv, largest difference first.

Matching: a box is placed by its section headings (district, "Democratic primary", "General election"); candidates are matched by surname
(and first initial when two share one); a Wikipedia candidate with the same name on several lines (fusion parties) is added up. A race is
only compared when the box's own votes add up to its printed total, so a damaged box is reported instead of trusted.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/wikipedia_audit"
CACHE = OUT / "cache"
UA = {"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}
YEAR = 2026

TEMPLATE = re.compile(r"\{\{\s*Election box\s+(begin|candidate|winning candidate|total|turnout|hold|gain|write-in|end)[^|}]*", re.I)


def fetch(title, refresh=False):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / (re.sub(r"[^A-Za-z0-9_.-]", "_", title) + ".txt")
    if path.exists() and not refresh:
        return path.read_text(encoding="utf-8") or None
    url = "https://en.wikipedia.org/w/index.php?action=raw&title=" + urllib.parse.quote(title.replace(" ", "_"))
    for attempt in range(5):
        try:
            time.sleep(0.5)
            text = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode("utf-8", "replace")
            path.write_text(text, encoding="utf-8")
            return text
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                path.write_text("", encoding="utf-8")
                return None
            time.sleep(4 * (attempt + 1))
        except (urllib.error.URLError, TimeoutError):
            time.sleep(4 * (attempt + 1))
    return None


def templates(text):
    """Every {{...}} whose name starts 'Election box', with nested braces kept whole, and its position."""
    out, i = [], 0
    while True:
        m = re.compile(r"\{\{\s*Election box", re.I).search(text, i)
        if not m:
            return out
        depth, j = 0, m.start()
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
        out.append((m.start(), text[m.start():j]))
        i = j


def params(template):
    body = template[2:-2]
    parts, depth, cur = [], 0, ""
    k = 0
    while k < len(body):
        two = body[k:k + 2]
        if two in ("{{", "[["):
            depth += 1
            cur += two
            k += 2
        elif two in ("}}", "]]"):
            depth -= 1
            cur += two
            k += 2
        elif body[k] == "|" and depth == 0:
            parts.append(cur)
            cur = ""
            k += 1
        else:
            cur += body[k]
            k += 1
    parts.append(cur)
    out = {"_name": parts[0].strip().lower()}
    for part in parts[1:]:
        key, eq, value = part.partition("=")
        if eq:
            out[key.strip().lower()] = value.strip()
    return out


def number(value):
    value = re.sub(r"<ref.*?(</ref>|/>)", "", value or "", flags=re.S)
    value = re.sub(r"\{\{[^}]*\}\}", lambda m: m.group(0).split("|")[-1].rstrip("}") if "formatnum" in m.group(0).lower() else "", value)
    digits = re.sub(r"[^\d]", "", value.split(".")[0] if re.search(r"\d,\d{3}", value) is None and "." in value and len(value.split(".")[1]) < 3 else value)
    return int(digits) if digits else None


def percent(value):
    m = re.search(r"\d+(?:\.\d+)?", re.sub(r"<ref.*?(</ref>|/>)", "", value or "", flags=re.S))
    return (float(m.group(0)), len(m.group(0).partition(".")[2])) if m else None


OFFICIAL_HOST = re.compile(r"(\.gov|\.us|sos\.|election|vote|ballot|canvass|results\.)", re.I)
WRITE_IN = re.compile(r"write|scatter|all others|^other", re.I)


def official(url):
    host = urllib.parse.urlparse(url).netloc.lower()
    return bool(OFFICIAL_HOST.search(host)) and not re.search(r"wikipedia|ballotpedia|politico|nytimes|washingtonpost|cnn|nbc|abc|cbs|fox|ap\.org|apnews|axios|patch\.com|\.news|times|post|tribune|journal|herald|gazette|register|dispatch|star|sun", host)


def plain(name):
    name = re.split(r"<br\s*/?>", re.sub(r"<ref.*?(</ref>|/>)", "", name or "", flags=re.S))[0]      # a ticket on two lines: the first name is the candidate
    for _ in range(3):
        name = re.sub(r"\{\{\s*(?:nowrap|nobr|small|big|nowrap begin)\s*\|([^{}]*)\}\}", r"\1", name, flags=re.I)         # {{nowrap|[[Name]] (incumbent)}}
    ticket = re.match(r"\s*\{\{\s*(?:ubl|plainlist|unbulleted list|flatlist)\s*\|\s*(\[\[.*?\]\]|[^|}]*)", name, re.I)
    name = ticket.group(1) if ticket else name                       # a governor's ticket: the candidate for governor is the first name
    name = re.sub(r"\{\{[^}]*\}\}", "", name)
    name = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", name)
    name = re.sub(r"\(.*?\)", "", name).replace("'''", "").replace("''", "")
    return re.sub(r"\s+", " ", name).strip(" '\"")


def fold(text):
    return re.sub(r"[^a-z ]", "", unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().replace("-", " "))


def surname(name):
    name = re.sub(r"\(.*?\)", "", name)
    tokens = [t for t in fold(name).split() if t not in ("jr", "sr", "ii", "iii", "iv")]
    return tokens[-1] if tokens else ""


def boxes(text):
    """Result boxes in page order: {"headings": [...], "title": str, "candidates": [{name, party, votes}], "total": int|None, "refs": [urls]}."""
    heads = [(m.start(), len(m.group(1)), plain(m.group(2))) for m in re.finditer(r"^(={2,6})\s*(.*?)\s*\1\s*$", text, re.M)]
    out, current = [], None
    for pos, tpl in templates(text):
        p = params(tpl)
        kind = p["_name"]
        if kind.startswith("election box begin"):
            stack = {}
            for at, level, name in heads:
                if at > pos:
                    break
                stack = {l: n for l, n in stack.items() if l < level}
                stack[level] = name
            title_ref = p.get("title", "")
            current = {"headings": [stack[l] for l in sorted(stack)], "title": plain(title_ref), "candidates": [], "total": None,
                       "refs": re.findall(r"https?://[^\s|}<\]]+", title_ref)}
            out.append(current)
        elif current is None:
            continue
        elif kind.startswith("election box total"):
            current["total"] = number(p.get("votes"))
        elif kind.startswith("election box end"):
            current = None
        elif "candidate" in kind or "write-in" in kind:
            name = plain(p.get("candidate", ""))
            current["candidates"].append({"name": name, "party": plain(p.get("party", "")), "votes": number(p.get("votes")), "pct": percent(p.get("percentage")), "write_in": "write-in" in kind or "write-in" in name.lower() or name.lower() in ("other", "others", "scattering")})
    return out


def classify(box):
    words = " ".join(box["headings"][-3:] + [box["title"]]).lower()
    if "convention" in words or "caucus" in words:
        return None
    runoff = "runoff" in words or "run-off" in words
    district = None
    for h in box["headings"]:
        m = re.search(r"district (\d+)", h, re.I) or re.search(r"(\d+)(?:st|nd|rd|th)? (?:congressional )?district", h, re.I)
        if m:
            district = int(m.group(1))
    party = "DEM" if re.search(r"democrat", words) else "REP" if re.search(r"republican", words) else None
    if runoff:
        return ("RUNOFF", party, district)
    if re.search(r"general election|general results|^general$", words) or ("general" in words and "primary" not in words):
        return ("GENERAL", None, district)
    if "primary" in words:
        return ("PRIMARY", party, district)
    return None


def val(x):
    return getattr(x, "value", x) if x is not None else None


STATEWIDE = {"ATTORNEY_GENERAL": (["attorney general"], "Attorney General"), "SECRETARY_OF_STATE": (["secretary of state"], "Secretary of State"),
             "LIEUTENANT_GOVERNOR": (["lieutenant governor", "lieutenant gubernatorial"], "lieutenant gubernatorial"), "OTHER_STATEWIDE": ([], "")}


def pages_for(office, state_name):
    if office == "BALLOT_MEASURE":
        return [f"{YEAR} {state_name} elections", f"{YEAR} {state_name} ballot measures", f"{YEAR} {state_name} ballot propositions"]
    if office in STATEWIDE:
        return [f"{YEAR} {state_name} elections", f"{YEAR} {state_name} {STATEWIDE[office][1]} election"]
    if office == "SENATE":
        return [f"{YEAR} United States Senate election in {state_name}", f"{YEAR} United States Senate special election in {state_name}"]
    if office == "GOVERNOR":
        return [f"{YEAR} {state_name} gubernatorial election"]
    return [f"{YEAR} United States House of Representatives elections in {state_name}"]


def audit(office, state, db, refresh):
    from app.models.election import Candidate, ElectionType, Office, OfficeType, Race
    from app.services import race_calling_service
    from sqlalchemy import select
    wanted = {"BALLOT_MEASURE": [OfficeType.BALLOT_MEASURE], "ATTORNEY_GENERAL": [OfficeType.ATTORNEY_GENERAL], "SECRETARY_OF_STATE": [OfficeType.SECRETARY_OF_STATE], "LIEUTENANT_GOVERNOR": [OfficeType.LIEUTENANT_GOVERNOR], "OTHER_STATEWIDE": [OfficeType.OTHER_STATEWIDE], "SENATE": [OfficeType.SENATE, OfficeType.SENATE_SPECIAL], "GOVERNOR": [OfficeType.GOVERNOR], "HOUSE": [OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL]}[office]
    rows = db.execute(select(Race, Office).join(Office, Office.id == Race.office_id).where(Office.state_fips == state.fips, Office.type.in_(wanted),
              Race.election_date >= f"{YEAR}-01-01", Race.election_date <= f"{YEAR}-12-31")).all()
    if not rows:
        return [], []
    found, notes = [], []
    pages = [(t, fetch(t, refresh)) for t in pages_for(office, state.name)]
    by_key = {}
    for title, text in pages:
        if not text:
            continue
        for box in boxes(text):
            key = classify(box)
            if key and box["candidates"]:
                by_key.setdefault(key, []).append({**box, "page": title})
    YESNO = {"yes", "no", "for", "against"}
    measure_boxes = []
    if office == "BALLOT_MEASURE":
        for title, text in pages:
            for box in boxes(text or ""):
                if box["candidates"] and {fold(c["name"]) for c in box["candidates"] if not c["write_in"] and c["name"]} <= YESNO:
                    measure_boxes.append({**box, "page": title})
    STOP = {"the", "and", "for", "act", "measure", "amendment", "proposition", "question", "state", "of", "to", "on", "a", "an", "in", "constitutional", "initiative", "referendum"}
    used = set()
    for race, off in rows:
        if office == "BALLOT_MEASURE":
            tokens = {t for t in fold(off.title or "").split() if len(t) > 3 and t not in STOP}
            scored = sorted(((len(tokens & set(fold(" ".join(b["headings"]) + " " + b["title"]).split())) / max(len(tokens), 1), i) for i, b in enumerate(measure_boxes) if i not in used), reverse=True)
            if not scored or scored[0][0] < 0.5 or (len(scored) > 1 and scored[1][0] > scored[0][0] - 0.2):
                notes.append({"race_id": race.id, "state": state.abbr, "office": office, "district": off.title, "type": "GENERAL", "party": None, "note": "no unique Wikipedia box for this measure"})
                continue
            used.add(scored[0][1])
            cands = [measure_boxes[scored[0][1]]]
            etype = "GENERAL"
        else:
            etype = "RUNOFF" if race.is_runoff else "GENERAL" if val(race.election_type) == "GENERAL" else "PRIMARY"
        district = None
        if off.district not in (None, ""):
            digits = re.sub(r"\D", "", str(off.district))
            district = int(digits) if digits else None
        cands = cands if office == "BALLOT_MEASURE" else [b for k, v in by_key.items() for b in v if k[0] == etype and (k[1] == (val(race.party)) or etype == "GENERAL" or k[1] is None)
                 and (k[2] == district or (k[2] is None and (district in (None, 0, 1) or office != "HOUSE")) or (k[2] == 1 and district in (None, 0)))]
        text = lambda b: (b["page"] + " " + " ".join(b["headings"]) + " " + b["title"]).lower()
        if office == "GOVERNOR":
            cands = [b for b in cands if "lieutenant" not in text(b)]
        elif office in STATEWIDE:
            words = STATEWIDE[office][0] or [re.sub(r"^(state|elected) ", "", (off.title or "").lower())]
            cands = [b for b in cands if any(w and w in text(b) for w in words)]
        race_special = bool(val(off.type) in ("HOUSE_SPECIAL", "SENATE_SPECIAL") or off.is_special_election or race.is_special)
        if office != "BALLOT_MEASURE":
            cands = [b for b in cands if ("special" in (b["page"] + " " + " ".join(b["headings"]) + " " + b["title"]).lower()) == race_special]
        if not cands:
            notes.append({"race_id": race.id, "state": state.abbr, "office": office, "district": off.district, "type": etype, "party": val(race.party), "note": "no Wikipedia box found"})
            continue
        box = max(cands, key=lambda b: sum(c["votes"] or 0 for c in b["candidates"]))
        ours = {s.candidate_id: s for s in race_calling_service.statewide_latest_snapshots(db, race.id)}      # the rows the race's results page shows
        names = {c.id: c.name for c in db.execute(select(Candidate).where(Candidate.race_id == race.id)).scalars()}
        wiki_votes, wiki_write, parties, missing = {}, 0, {}, []
        for c in box["candidates"]:
            if office == "BALLOT_MEASURE":
                c["name"] = {"for": "Yes", "yes": "Yes", "against": "No", "no": "No"}.get(fold(c["name"]), c["name"])
            if c["votes"] is None or not c["name"]:
                continue
            if c["write_in"]:
                wiki_write += c["votes"]
                continue
            wiki_votes.setdefault(fold(c["name"]), [c["name"], 0, None])[1] += c["votes"]
            parties[fold(c["name"])] = c["party"]
        listed = sum(v[1] for v in wiki_votes.values())
        why = []
        total = box["total"] or (listed + wiki_write)
        lines = [(c["votes"], c["pct"]) for c in box["candidates"] if c["votes"] is not None and c["name"]]
        checked = [(v, pct) for v, pct in lines if pct is not None]
        pct_ok = bool(checked) and total and all(abs(pct[0] - 100 * v / total) <= (0.06 if pct[1] >= 2 else 0.11 if pct[1] == 1 else 0.51) for v, pct in checked)
        rest = total - (listed + wiki_write)
        if box["total"] and (rest < -max(2, total * 0.0005) or (rest > max(2, total * 0.0005) and not (pct_ok and rest <= 0.03 * total))):
            why.append("the box's votes do not add up to its total")
        elif checked and not pct_ok:
            why.append("a percentage in the box does not match its votes")
        refs = box["refs"]
        diffs, plan, matched = [], [], set()
        for fname, (name, votes, _pct) in wiki_votes.items():
            same = [cid for cid, n in names.items() if surname(n) == surname(name)]
            if len(same) > 1:
                same = [cid for cid in same if fold(names[cid])[:1] == fname[:1]] or same
            cid = next((c for c in same if c in ours), same[0] if same else None)
            if cid is None:                                   # a spelling variant of the same person ("Krichner" / "Kirchner")
                close = [c for c, n in names.items() if fold(n)[:1] == fname[:1] and difflib.SequenceMatcher(None, fold(re.sub(r"\(.*?\)", "", n)), fname).ratio() >= 0.88]
                cid = close[0] if len(close) == 1 and close[0] not in {c for c, _ in plan} else None
            if cid is None:
                diffs.append({"candidate": name, "wiki": votes, "ours": None, "note": "candidate not held"})
                missing.append({"name": name, "party": parties.get(fname, ""), "votes": votes})
                why.append("a candidate in the box is not in the app")
                continue
            matched.add(cid)
            plan.append((cid, votes))
            mine = ours[cid].votes if cid in ours else None
            if mine is None or mine != votes:
                diffs.append({"candidate": name, "wiki": votes, "ours": mine, "diff": None if mine is None else mine - votes, **({"note": "no statewide votes held"} if mine is None else {})})
        writes = [cid for cid, n in names.items() if WRITE_IN.search(n)]
        if wiki_write and len(writes) == 1 and writes[0] not in matched:
            matched.add(writes[0])
            plan.append((writes[0], wiki_write))
            if writes[0] not in ours or ours[writes[0]].votes != wiki_write:
                diffs.append({"candidate": names[writes[0]], "wiki": wiki_write, "ours": ours[writes[0]].votes if writes[0] in ours else None, "diff": None})
        for cid, snap in ours.items():
            if cid not in matched and (snap.votes or 0) > 0 and cid in names and not WRITE_IN.search(names[cid]):
                diffs.append({"candidate": names[cid], "wiki": None, "ours": snap.votes, "note": "held, not in the Wikipedia box"})
                why.append("the app holds a candidate the box lacks")
        total_wiki = listed + wiki_write
        total_ours = sum(s.votes or 0 for s in ours.values())
        if not diffs:
            continue
        top_wiki = max(wiki_votes.values(), key=lambda v: v[1])[0] if wiki_votes else None
        top_ours = max((s for s in ours.values() if s.votes is not None), key=lambda s: s.votes, default=None)
        if top_wiki and top_ours and surname(names.get(top_ours.candidate_id, "")) != surname(top_wiki) and total_ours:
            why.append("the leader would change")
        if total_ours and total_ours > total_wiki * 1.0005:
            why.append("the app holds MORE votes than the box")
        if total_ours == 0:
            why.append("the app holds no votes for this race")
        found.append({"race_id": race.id, "state": state.abbr, "office": office, "district": off.district, "type": etype, "party": val(race.party),
                      "date": str(race.election_date), "kind": "no votes held" if total_ours == 0 else "figures differ", "box_ok": "; ".join(sorted(set(why))),
                      "wiki_total": total_wiki, "our_total": total_ours, "relative": round(abs(total_ours - total_wiki) / max(total_wiki, 1), 5),
                      "box_total": total, "source_cited": refs[:1], "cited_official": bool(refs and official(refs[0])), "page": box["page"], "safe": not why, "plan": plan, "missing": missing, "differences": diffs})
    return found, notes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--office", nargs="+", default=["SENATE", "GOVERNOR", "HOUSE"])
    parser.add_argument("--state", nargs="+")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--tag", default="", help="write differences<tag>.json/.csv instead, so a second run does not replace the first")
    args = parser.parse_args(argv)
    from app.db import SessionLocal
    from app.models.election import State
    from sqlalchemy import select
    OUT.mkdir(parents=True, exist_ok=True)
    allf, alln = [], []
    with SessionLocal() as db:
        states = [s for s in db.execute(select(State).order_by(State.abbr)).scalars() if int(s.fips) <= 56 and (not args.state or s.abbr in args.state)]
        for state in states:
            for office in args.office:
                try:
                    f, n = audit(office, state, db, args.refresh)
                except Exception as exc:                      # one state's page must not stop the sweep
                    n, f = [{"state": state.abbr, "office": office, "note": f"error: {exc}"}], []
                allf += f
                alln += n
                print(state.abbr, office, len(f), "differ,", len(n), "not compared", flush=True)
    allf.sort(key=lambda r: -r["relative"])
    (OUT / f"differences{args.tag}.json").write_text(json.dumps({"differences": allf, "not_compared": alln}, indent=1), encoding="utf-8")
    with (OUT / f"differences{args.tag}.csv").open("w", newline="", encoding="utf-8") as handle:
        w = csv.writer(handle)
        w.writerow(["kind", "race_id", "state", "office", "district", "type", "party", "date", "ours_total", "wiki_total", "relative", "box_ok", "source", "candidate", "ours", "wiki", "note"])
        for r in allf:
            for d in r["differences"]:
                w.writerow([r["kind"], r["race_id"], r["state"], r["office"], r["district"], r["type"], r["party"], r["date"], r["our_total"], r["wiki_total"], r["relative"], r["box_ok"],
                            (r["source_cited"] or [""])[0], d["candidate"], d.get("ours"), d.get("wiki"), d.get("note", "")])
    print("races that differ:", len(allf), "| not compared:", len(alln), "->", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
