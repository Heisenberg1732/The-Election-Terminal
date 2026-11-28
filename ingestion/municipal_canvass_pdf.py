"""Precinct Results Report PDFs: reconcile ballot modes before aggregating towns."""
from collections import defaultdict
import re

from ingestion import municipal_expansion as expansion


def parse_pages(pages, scope):
    if not pages or "11/3/2026" not in pages[0] or "General Election" not in pages[0]:
        raise ValueError("Unexpected PDF election date/stage")
    reporting = re.search(r"Precincts Reporting\s+(\d+) of (\d+)\s*=", pages[0])
    if not reporting or reporting[1] != reporting[2]:
        raise ValueError("PDF must explicitly contain all reporting precincts")
    expected = int(reporting[2])
    labels, contests, completed = set(), defaultdict(list), set()
    current = None
    precinct = None
    for page in pages:
        for raw in page.splitlines():
            line = raw.strip()
            place = re.match(r"(.+?)\s+\d[\d,]* of [\d,]+ registered voters\s*=", line)
            if place:
                label = place[1].strip()
                if label != precinct and current is not None:
                    raise ValueError("Precinct changed before contest reconciliation")
                precinct = label
                labels.add(label)
                continue
            heading = re.match(r"(.+?)\s+- Vote for not more than (\d+)", line)
            proposal = re.fullmatch(r'Proposal 2026-\d+', line, re.I)
            if heading or proposal:
                if current is not None:
                    raise ValueError("New contest before previous Cast Votes footer")
                title = heading[1].strip() if heading else line
                current = {"title": title, "choices": [], "vectors": []} if scope(title) else None
                continue
            if current is None:
                continue
            pairs = list(re.finditer(r"(?<!\S)(\d[\d,]*)\s+\d+(?:\.\d+)?%", raw))
            if not pairs:
                if "****" in line:
                    raise ValueError("Withheld counts in supported PDF contest")
                continue
            vector = [expansion.vote_integer(p[1]) for p in pairs]
            prefix = raw[:pairs[0].start()].strip()
            if prefix.startswith("Cast Votes:"):
                if not current["choices"] or not precinct:
                    raise ValueError("Contest has no precinct/candidates")
                if any(len(v) != len(vector) for v in current["vectors"]):
                    raise ValueError("Ballot-mode column count changed")
                sums = [sum(v[i] for v in current["vectors"]) for i in range(len(vector))]
                if sums != vector or sum(vector[:-1]) != vector[-1]:
                    raise ValueError("Candidate votes do not reconcile to the Cast Votes ballot modes")
                key = (precinct, current["title"])
                if key in completed:
                    raise ValueError("Duplicate precinct/contest")
                completed.add(key)
                contests[current["title"]].append((precinct, current["choices"], [v[-1] for v in current["vectors"]]))
                current = None
                continue
            if prefix.startswith(("Overvotes", "Undervotes", "Cast Votes", "Choice")):
                continue
            party = re.search(r"\s+(DEM|REP|LIB|UST|GRN|WCP|NLP|IND|NON)\s*$", prefix)
            name = prefix[:party.start()].strip() if party else prefix
            write_in = bool(re.search(r"\(W\)$", name)) or "write-in" in name.lower()
            current["choices"].append({"name": re.sub(r"\s*\(W\)$", "", name),
                                       "party": party[1] if party else "", "write_in": write_in})
            current["vectors"].append(vector)
    if current is not None or len(labels) != expected:
        raise ValueError("PDF is incomplete or missing reporting precincts")
    output = []
    for title, records in contests.items():
        choices = records[0][1]
        if any(c != choices for _, c, _ in records):
            raise ValueError("Candidate columns differ between precincts in the same contest")
        office, _ = scope(title)
        if office.value not in {"HOUSE", "STATE_LEG_UPPER", "STATE_LEG_LOWER"} and len(records) != expected:
            raise ValueError("Statewide contest is missing precincts")
        totals = [sum(v[i] for _, _, v in records) for i in range(len(choices))]
        output.append({"title": title, "choices": choices, "totals": totals,
                       "precincts": [(label, values) for label, _, values in records],
                       "withheld": [], "progress": 1,
                       "validation": "Every ballot-mode Cast Votes footer reconciled; all reporting precincts present"})
    return output


def parse_pdf(body, scope):
    import fitz
    with fitz.open(stream=body, filetype="pdf") as document:
        return parse_pages([page.get_text(sort=True) for page in document], scope)
