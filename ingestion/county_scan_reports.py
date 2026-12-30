"""Precinct reports that county offices publish only as scans, read from recognised words (2026 general).

The county_precinct_reports loader calls parse() with data/county_precinct_reports/{fips}.ocr.json:
  {"28": [page, ...], "35": [...], "42": [...]}   one list per rendering scale, a page being [{"t","x","y","w","h"}, ...]

Recognition loses characters (a lone "0" above all), differently at each size, so nothing is taken on trust: a precinct's contest
counts only when a reading adds up to the total the report prints for it (where it prints no total, when every percentage printed
matches the votes), and no other reading that also adds up says something else. A precinct with no such reading is "withheld", so
its municipality is left out rather than shown short.

Layouts:
  scan-cards    two columns of boxed contests with "Total Votes N" (Clay County, IL)
  scan-detail   "Prec Report - Group Detail": one column, a "Total" row under each contest (Stark County, IL)
  scan-percent  "Precinct Report": two columns, votes and percent, no total (Hamilton County, IL)
  scan-summary  "Election Summary Report" per precinct, a table per contest with a "Total Votes" row (Warren County, PA)
"""
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

LAYOUTS = ("scan-cards", "scan-detail", "scan-percent", "scan-summary")
PARTY_TOKENS = ("DEM", "REP", "LIB", "GRN", "IND", "WRITE-IN")
ORDINAL = r"(?:TH|ST|ND|RD)?"


def office(title):
    """A recognised state or federal contest as the title the importers read; None for county, local and judicial ones."""
    text = re.sub(r"[^A-Z0-9]", "", title.upper())
    if re.match(r"(UNITEDSTATES|US)SENATOR", text):
        return "U.S. Senator"
    if re.match(r"(STATE)?(GOVAND|GOVERNORAND|GOVERNOR)", text):
        return "Governor"
    if re.match(r"(STATE)?(ATTYGEN|ATTORNEYGENERAL)", text):
        return "Attorney General"
    if re.match(r"(STATE)?(SECOFST|SECRETARYOFSTATE)", text):
        return "Secretary of State"
    if re.match(r"(STATE)?COMPTROLLER", text):
        return "State Comptroller"
    if re.match(r"(STATE)?TREASURER", text):
        return "State Treasurer"
    for pattern, name in (
        (rf"(?:(\d+){ORDINAL}REPINCONGRESS|CONGRESSIONAL(\d+)|REPRESENTATIVEINCONGRESS(\d+))", "Representative in Congress {} District"),
        (rf"(?:(\d+){ORDINAL}REPINTHEGA|STATEREPRESENTATIVE(\d+)|REPRESENTATIVEINTHEGENERALASSEMBLY(\d+))", "State Representative {} District"),
        (rf"(?:(\d+){ORDINAL}STATESENATOR|STATESENATOR(\d+)|SENATORINTHEGENERALASSEMBLY(\d+))", "State Senator {} District"),
    ):
        found = re.match(pattern, text)
        if found:
            number = int(next(g for g in found.groups() if g))
            suffix = "th" if 11 <= number % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
            return name.format(f"{number}{suffix}")
    return None


def lines(words, split=None, tolerance=0.35):
    """The page's words as text lines, top to bottom (left column first when the page is split at x = split)."""
    columns = [words] if split is None else [[w for w in words if w["x"] < split], [w for w in words if w["x"] >= split]]
    out = []
    for column in columns:
        rows = []
        for word in sorted(column, key=lambda w: (w["y"] + w["h"] / 2, w["x"])):
            middle = word["y"] + word["h"] / 2
            if rows and abs(middle - rows[-1][0]) <= max(6, word["h"] * (1 + tolerance) / 2):
                rows[-1][1].append(word)
            else:
                rows.append([middle, [word]])
        out += [" ".join(w["t"] for w in sorted(row, key=lambda w: w["x"])) for _, row in rows]
    return out


def whole(token):
    return int(token.replace(",", "")) if re.fullmatch(r"\d{1,3}(?:,\d{3})*|\d+", token) else None


def letters(name):
    return re.sub(r"[^a-z]", "", name.lower())


def letters_and_digits(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def merged_keys(seen):
    """{misread key: the much more frequent key it is a misreading of}."""
    kept, out = [], {}
    for key, _ in sorted(seen.items(), key=lambda item: (-item[1], item[0])):
        near = next((k for k in kept if SequenceMatcher(None, key, k).ratio() >= 0.85), None)
        if near:
            out[key] = near
        else:
            kept.append(key)
    return out


def trailing_numbers(tokens):
    """The number-like tokens at the end of a line (dots and percent signs kept apart from words)."""
    at = len(tokens)
    while at and re.fullmatch(r"[\d.,%•·-]+", tokens[at - 1]):
        at -= 1
    return tokens[:at], [t for t in tokens[at:] if re.search(r"\d", t)]


def page_width(words):
    return max((w["x"] + w["w"] for w in words), default=0)


def blocks(kind, pages, width):
    """[(precinct, [body line, ...])] for one scale, a precinct's pages joined in order."""
    found, precinct = [], None
    for words in pages:
        flat = lines(words)
        if kind == "scan-summary":
            start = next((re.search(r"Summary for:? All Contests, (.+?), All", line) for line in flat if "Summary for" in line), None)
            name, body = start[1] if start else None, flat
        elif kind == "scan-cards":
            at = next((i for i, line in enumerate(flat) if re.search(r"UNOFFICIAL RESULTS|OFFICIAL RESULTS", line, re.I)), None)
            name = flat[at - 1].strip() if at else None
            top = next((w["y"] + w["h"] for w in words if w["t"].upper().startswith("RESULTS")), 0)
            body = lines([w for w in words if w["y"] > top], split=width / 2)
        else:
            head = next((re.match(r"\d{4} (.+)$", line) for line in flat[:12] if re.match(r"\d{4} \D", line)), None)
            name = head[1].strip() if head else None
            body = lines(words, split=width / 2) if kind == "scan-percent" else flat
        if name:
            name = re.sub(r"\bTW P\b", "TWP", re.sub(r"\s+ELECT DAY.*$", "", name).strip())
            if precinct is None or letters_and_digits(name) != letters_and_digits(precinct):
                precinct = name
        if precinct is None:
            raise ValueError("A page does not name its precinct")
        if not found or found[-1][0] != precinct:
            found.append((precinct, []))
        found[-1][1].extend(body)
    return found


def contests_in(kind, body):
    """{contest title: (choices [(name, votes, percent digits)], printed total or None)} of one precinct's lines."""
    out, current, waiting = {}, None, []
    for index, line in enumerate(body):
        if kind == "scan-summary":
            vote_for = re.search(r"\(Vote for", line, re.I)
            if vote_for:
                title = office(" ".join(waiting[-2:] + [line[:vote_for.start()]]) if not line[:vote_for.start()].strip() else line[:vote_for.start()])
                title = title or office(" ".join([*waiting[-1:], line[:vote_for.start()]]))
                current = title
                if title:
                    out[title] = ([], None)
                waiting = []
                continue
        elif re.match(r"\(?\s*VOTE FOR", line, re.I):
            title = next((found for found in (office(" ".join(waiting[-n:])) for n in (1, 2)) if found), None)
            current = title
            if title:
                out.setdefault(title, ([], None))
            waiting = []
            continue
        waiting.append(line)
        if not current:
            continue
        choices, total = out[current]
        tokens = line.split()
        if kind == "scan-summary":
            if re.search(r"Total Votes", line):
                numbers = [whole(t) for t in tokens if whole(t) is not None]
                out[current] = (choices, numbers[-1] if numbers else 0)
                current = None
                continue
            party = next((i for i, t in enumerate(tokens) if t in ("DEM", "REP", "LIB", "GRN", "IND")), None)
            if party is None:
                continue
            own = [t for t in tokens[:party] if len(t) > 1]                # a table rule reads as a stray "I" or "{"
            numbers = [whole(t) for t in tokens[party + 1:] if whole(t) is not None]
            name = " ".join(own)
            figures, votes = numbers, numbers[-1] if numbers else 0
            if not own or (current == "Governor" and "/" not in name):
                # A two-line name: the party sits between its halves and the row's figures are spread over all three lines.
                # The total is the largest of them (it is never smaller than one voting method); the contest's sum proves it.
                above = body[index - 1] if index else ""
                below = body[index + 1] if index + 1 < len(body) else ""
                if re.search(r"Total Votes|\b(DEM|REP|LIB|GRN|IND)\b", below):
                    below = ""
                head, above_numbers = trailing_numbers(above.split())
                name = " ".join(t for t in head if len(t) > 1)
                spread = [whole(t) for t in above_numbers + trailing_numbers(below.split())[1]]
                figures = numbers + [n for n in spread if n is not None]
                votes = max(figures, default=0)
            name = re.sub(r"^[^A-Za-z]+", "", name).split("/")[0].strip()
            if name:
                # Proven by its own row: the voting methods add up to the total.
                proven = len(figures) > 1 and votes > 0 and sum(figures) == 2 * votes
                choices.append((name, votes, proven))
            continue
        if kind == "scan-cards":
            if "Total Votes" in line:
                numbers = [whole(t) for t in tokens if whole(t) is not None]
                out[current] = (choices, numbers[-1] if numbers else 0)
                continue
            words_part, numbers = trailing_numbers(tokens)
            text = " ".join(words_part).lstrip("(").strip()
            if "(" not in text or letters(text).startswith("nocandidate"):
                continue
            name = text.split("(")[0].strip()
        else:
            if re.match(r"(Total\b|Total\s*\.)", line):
                numbers = [whole(t) for t in tokens if whole(t) is not None]
                if kind == "scan-detail":
                    out[current] = (choices, numbers[0] if numbers else 0)
                    current = None
                continue
            if re.match(r"(Over|Under)\b", line):
                continue
            party = next((i for i, t in enumerate(tokens) if t.startswith("(")), None)
            write_in = re.match(r"WRITE\W*IN", line, re.I)
            if party is None and not write_in:
                continue
            name = "Write-in" if write_in else " ".join(tokens[:party])
            if letters(name) == "nocandidate":
                continue
            numbers = [t for t in tokens[(party if party is not None else 0) + 1:] if re.search(r"\d", t)]
            if kind == "scan-percent":
                name = re.split(r"\s+and\s+", name)[0]
        if not name:
            continue
        votes = whole(numbers[0].strip(".")) if numbers else 0
        if votes is None:
            votes = -1  # unreadable: this reading cannot add up
        percent = re.sub(r"\D", "", "".join(numbers[1:])) if kind == "scan-percent" else None
        choices.append((name, votes, percent))
    return out


def adds_up(kind, choices, total):
    if not choices or any(votes < 0 for _, votes, _ in choices):
        return False
    if len({letters(name) for name, _, _ in choices}) != len(choices):
        return False
    summed = sum(votes for _, votes, _ in choices)
    if kind == "scan-summary" and total is not None and summed != total:
        # "Total Votes" also counts the write-ins the report lists apart: allow that small remainder only when every candidate's
        # own row proves its figure.
        return all(proven for _, _, proven in choices) and 0 < total - summed <= max(2, total // 200)
    if kind != "scan-percent":
        return total is not None and summed == total
    if not summed:
        return False
    return all(not votes or (percent and abs(int(percent) - votes * 10000 / summed) <= 0.5001) for _, votes, percent in choices)


def check_heading(county, readings):
    heading = " ".join(line for pages in readings.values() for line in lines(pages[0])[:14]).upper()
    if f"{county.upper()} COUNTY" not in heading or not re.search(r"NOVEMBER\s*0?3\W+2026", heading) or "PRIMARY" in heading:
        raise ValueError("Unexpected county, election date or stage")


def parse(kind, readings, county):
    """The contest shape municipal_rows reads, from several recognitions of the same scan."""
    check_heading(county, readings)
    width = {scale: page_width([w for page in pages for w in page]) for scale, pages in readings.items()}
    scales = {scale: blocks(kind, pages, width[scale]) for scale, pages in readings.items()}
    count = Counter(len(found) for found in scales.values()).most_common(1)[0][0]
    scales = {scale: found for scale, found in scales.items() if len(found) == count}
    precincts = [Counter(found[i][0] for found in scales.values()).most_common(1)[0][0] for i in range(count)]
    if len(set(precincts)) != len(precincts):
        raise ValueError("A precinct appears twice")
    read = [{scale: contests_in(kind, found[i][1]) for scale, found in scales.items()} for i in range(count)]
    titles = sorted({title for per_scale in read for contests in per_scale.values() for title in contests})
    spellings: dict[str, Counter] = {}
    chosen = {}
    for title in titles:
        same = merged_keys(Counter(letters(name) for per_scale in read for contests in per_scale.values()
                                   for name, _, _ in contests.get(title, ([], None))[0]))
        key_of = lambda name: same.get(letters(name), letters(name))
        for i, precinct in enumerate(precincts):
            present, good = False, []
            for contests in read[i].values():
                if title not in contests:
                    continue
                present = True
                choices, total = contests[title]
                if adds_up(kind, choices, total) and len({key_of(name) for name, _, _ in choices}) == len(choices):
                    good.append({key_of(name): (name, votes) for name, votes, _ in choices})
            answers = {tuple(sorted((key, votes) for key, (_, votes) in reading.items() if votes)) for reading in good}
            if len(answers) == 1:
                chosen[(title, i)] = {key: votes for reading in good for key, (_, votes) in reading.items()}
                for reading in good:
                    for key, (name, _) in reading.items():
                        spellings.setdefault(key, Counter())[name] += 1
            elif present:
                chosen[(title, i)] = None
    built = []
    for title in titles:
        keys = sorted({key for (t, _), votes in chosen.items() if t == title and votes for key in votes})
        if not keys:
            continue
        # The spelling most often read with the fewest stray spaces.
        names = [min(spellings[key], key=lambda n: (-spellings[key][n], n.count(" "))) for key in keys]
        vectors, withheld = [], []
        for i, precinct in enumerate(precincts):
            if (title, i) not in chosen:
                continue
            votes = chosen[(title, i)]
            if votes is None:
                withheld.append(precinct)
            else:
                vectors.append((precinct, [votes.get(key, 0) for key in keys]))
        built.append({"title": title, "progress": 1.0, "precincts": vectors, "withheld": withheld,
                      "choices": [{"name": name, "party": "", "write_in": name.lower().startswith("write")} for name in names],
                      "totals": [sum(v[i] for _, v in vectors) for i in range(len(keys))]})
    if not built:
        raise ValueError("No state or federal contest found")
    return built
