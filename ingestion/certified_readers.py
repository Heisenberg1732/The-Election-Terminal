"""One reader per state for the certified returns of an election (used by app/services/certified_results.py).

Each reader fetches the state's OWN certified file, checks it against the totals printed in it where there are any, and returns the contests with
their county (in Massachusetts, town) figures. File addresses follow from the election date. A layout the reader does not recognise raises, and the
state is reported as waiting; nothing is estimated.

Georgia, Rhode Island, Utah, Virginia and Washington publish through Enhanced Voting, whose election carries the authority's own
"official results" flag (EnhancedVoting).

Not here because their sites refuse automated downloads (checked 2026-12-12): Arizona, Maine, Michigan, New Hampshire, Ohio, Tennessee, Texas.
Nevada's refuses too (CLAUDE.md). Illinois, Missouri and New York answered the owner's computer but refuse the live server (2026-12-12): the hourly
pass records the 403. A saved copy of Missouri's or New York's file is loaded with --file; Illinois is many pages, so it is not. Wisconsin's certified
ward report has no address that follows from the date: also --file.
"""
from __future__ import annotations

import csv
import html
import io
import re
import time
import urllib.parse
import warnings
import zipfile
from datetime import date

import requests

from app.services.certified_results import Contest, NOT_VOTES

USER_AGENT = "ElectionTerminal/1.0"


class NotPublished(Exception):
    pass


class Fetcher:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT

    def _check(self, response, url: str) -> bytes:
        if response.status_code == 404:
            raise NotPublished(url)
        if response.status_code == 202 and not response.content:          # a bot check in place of the file: a refusal, never worked around
            response.status_code, response.reason = 403, "answered with a bot check"
        response.raise_for_status()
        return response.content

    def get(self, url: str, params: dict | None = None) -> bytes:
        time.sleep(0.3)
        return self._check(self.session.get(url, params=params, timeout=120), url)

    def post(self, url: str, data: dict) -> bytes:
        time.sleep(0.5)
        return self._check(self.session.post(url, data=data, timeout=120), url)

    def text(self, url: str, params: dict | None = None) -> str:
        return self.get(url, params).decode("utf-8", errors="replace")


class Recording(Fetcher):
    """Keeps every answer, so a state whose site answers this computer but refuses the live server can be loaded there from the saved copy."""

    def __init__(self, inner: Fetcher | None = None) -> None:
        super().__init__()
        self.inner, self.answers = inner or Fetcher(), {}

    def get(self, url: str, params: dict | None = None) -> bytes:
        self.answers[self._key(url, params)] = data = self.inner.get(url, params)
        return data

    def post(self, url: str, data: dict) -> bytes:
        self.answers[self._key(url, data)] = answer = self.inner.post(url, data)
        return answer

    @staticmethod
    def _key(url: str, params: dict | None) -> str:
        return url if not params else url + "?" + urllib.parse.urlencode(sorted(params.items()))

    def save(self, path) -> None:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for i, (url, data) in enumerate(self.answers.items()):
                archive.writestr(f"{i:05d}", data)
                archive.writestr(f"{i:05d}.url", url)


class Replay(Fetcher):
    """Answers from a saved copy only; an address it does not hold is not fetched."""

    def __init__(self, path) -> None:
        super().__init__()
        with zipfile.ZipFile(path) as archive:
            self.answers = {archive.read(n).decode(): archive.read(n[:-4]) for n in archive.namelist() if n.endswith(".url")}

    def get(self, url: str, params: dict | None = None) -> bytes:
        key = Recording._key(url, params)
        if key not in self.answers:
            raise NotPublished(f"the saved copy does not hold {key}")
        return self.answers[key]

    def post(self, url: str, data: dict) -> bytes:
        return self.get(url, data)


def november_general(day: date) -> bool:
    return day.year % 2 == 0 and day.month == 11 and 2 <= day.day <= 8


def number(value) -> int:
    return int(re.sub(r"[^\d]", "", str(value).split("(")[0].split(".")[0]) or 0)


def add(contests: dict, title: str, label: str, county: str, votes: int) -> None:
    row = contests.setdefault(title, {}).setdefault(label, {})
    row[county] = row.get(county, 0) + votes


def done(contests: dict, source: str, url: str, statewide: dict | None = None, elsewhere: dict | None = None) -> list[Contest]:
    if not contests:
        raise NotPublished(f"no contests in {url}")
    return [Contest(title, choices, source, url, (statewide or {}).get(title, {}), (elsewhere or {}).get(title, {})) for title, choices in contests.items()]


def check_sums(rows: dict[str, list[int]], total: list[int], what: str) -> None:
    got = [sum(column) for column in zip(*rows.values())]
    if got != total:
        raise ValueError(f"{what}: counties add to {got}, the file's total is {total}")


def cells(row: str) -> list[str]:
    return [html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).strip() for c in re.findall(r"<t[dh].*?</t[dh]>", row, re.S)]


def table_rows(table: str) -> list[list[str]]:
    return [cells(r) for r in re.findall(r"<tr.*?</tr>", table, re.S)]


def workbook(data: bytes):
    import openpyxl
    warnings.filterwarnings("ignore", module="openpyxl")
    return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)


def pdf_pages(data: bytes) -> list[list[str]]:
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [(page.extract_text() or "").split("\n") for page in pdf.pages]


class Reader:
    needs_certification = False          # True: the file is posted before the canvass ends, so wait until the state is recorded as certified

    def covers(self, day: date) -> bool:
        return november_general(day)

    def read(self, day: date, fetch) -> list[Contest]:
        raise NotImplementedError

    single_file = False                  # True: the state's whole certified result is one file, so a saved copy can be read instead

    def read_file(self, data: bytes, day: date) -> list[Contest]:
        if not self.single_file:
            raise NotImplementedError
        saved = type("Saved", (), {"get": staticmethod(lambda url, params=None: data), "text": staticmethod(lambda url, params=None: data.decode("utf-8", "replace"))})
        return self.read(day, saved)


class Louisiana(Reader):
    source = "Louisiana Secretary of State (official results)"

    def covers(self, day):
        return True

    def read(self, day, fetch):
        import json

        from app.services.louisiana_results import BASE, CROSSWALK, items

        def blob(name):
            return json.loads(fetch.get(BASE, {"blob": name}).decode("utf-8-sig"))

        dates = items(blob("ElectionDates.htm")["Dates"]["Date"])
        wanted = {day.strftime("%m/%d/%Y"), f"{day.month}/{day.day}/{day.year}"}
        entry = [d for d in dates if d["ElectionDate"] in wanted]
        if len(entry) != 1 or str(entry[0].get("ResultsOfficial")) != "1":
            raise NotPublished("Louisiana has not marked these results official")
        folder = day.strftime("%Y%m%d") + "/"
        meta = items(blob(folder + "RacesCandidates_Multiparish.htm")["Races"]["Race"])
        stated = {str(r["ID"]): r for r in items(blob(folder + "Votes_Multiparish.htm")["Races"]["Race"])}
        codes = {r["source_code"]: r["county_fips"] for r in csv.DictReader(open(CROSSWALK, encoding="utf-8"))}
        parishes = {}
        for parish in items(blob(folder + "ParishesInElection.htm")["ParishesInElection"]["Parish"]):
            code = str(parish["ParishValue"]).zfill(2)
            if code in codes:
                data = blob(folder + f"VotesParish/Votes_{code}.htm")
                parishes[codes[code]] = {str(r["ID"]): r for r in items((data or {}).get("Races", {}).get("Race"))}
        out = {}
        for contest in meta:
            cid = str(contest["ID"])
            names = {str(ch["ID"]): ch["Desc"].rsplit("(", 1)[0].replace('"', "").strip() for ch in items(contest["Choice"])}
            total = {str(ch["ID"]): number(ch["VoteTotal"]) for ch in items(stated.get(cid, {}).get("Choice"))}
            if not total:
                continue
            title = contest.get("SpecificTitle") or contest.get("GeneralTitle") or cid
            title = title if title not in out else f"{title} #{cid}"
            for parish, races in parishes.items():
                for ch in items(races.get(cid, {}).get("Choice")):
                    add(out, title, names[str(ch["ID"])], parish, number(ch["VoteTotal"]))
            for chid, value in total.items():
                got = sum(out.get(title, {}).get(names[chid], {}).values())
                if got != value:
                    raise ValueError(f"Louisiana {title}: parishes add to {got}, the total is {value}")
        return done(out, self.source, "https://voterportal.sos.la.gov/graphical")


class NorthCarolina(Reader):
    needs_certification = True
    single_file = True

    def read(self, day, fetch):
        stamp = day.strftime("%Y_%m_%d")
        url = f"https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/{stamp}/results_pct_{day.strftime('%Y%m%d')}.zip"
        archive = zipfile.ZipFile(io.BytesIO(fetch.get(url)))
        out = {}
        for row in csv.DictReader(io.TextIOWrapper(archive.open(archive.namelist()[0]), encoding="utf-8", errors="replace"), delimiter="\t"):
            title = row["Contest Name"]
            if re.match(r"US (SENATE|HOUSE)|NC (SUPREME|COURT OF APPEALS)|.*CONSTITUTIONAL", title):
                who = row["Choice"].strip()
                add(out, title, "Write-in" if who.lower().startswith("write-in") else who, row["County"].strip(), int(row["Total Votes"] or 0))
        return done(out, "North Carolina State Board of Elections (certified precinct results)", f"https://dl.ncsbe.gov/?prefix=ENRS/{stamp}/")


class Alabama(Reader):
    needs_certification = True
    single_file = True

    def read(self, day, fetch):
        import xlrd
        url = f"https://www.sos.alabama.gov/sites/default/files/election-data/{day:%Y-%m}/{day.year}GeneralElectionPrecinctResults.zip"
        archive = zipfile.ZipFile(io.BytesIO(fetch.get(url)))
        out = {}
        for name in archive.namelist():
            county = re.sub(r"^.*ELECTION-|\.xlsx?$", "", name).strip().replace("_", " ")
            county = "St. Clair" if re.sub(r"[^a-z]", "", county.lower()).startswith("stclair") else county
            sheet = xlrd.open_workbook(file_contents=archive.read(name)).sheet_by_index(0)
            for i in range(1, sheet.nrows):
                row = sheet.row_values(i)
                title, who = row[0].strip(), row[2].strip()
                if NOT_VOTES.match(who):
                    continue
                if re.search(r"UNITED STATES|GOVERNOR|ATTORNEY GENERAL|SECRETARY OF STATE|TREASURER|AUDITOR|AMENDMENT", title):
                    add(out, title, "Write-in" if "write" in who.lower() else who, county, int(sum(float(v or 0) for v in row[3:])))
        return done(out, "Alabama Secretary of State (certified precinct results)", "https://www.sos.alabama.gov/alabama-votes/voter/election-data")


class California(Reader):
    def read(self, day, fetch):
        base = f"https://elections.cdn.sos.ca.gov/statewide-elections/{day.year}-general/sov"
        out = {}
        for row in list(workbook(fetch.get(base + "/csv-voter-nominated.xlsx")).worksheets[0].iter_rows(values_only=True))[1:]:
            title = str(row[5] or "")
            if re.search(r"Representative|^Governor$|Senator \(?|United States Senator|Lieutenant|Secretary of State|Controller|Treasurer|Attorney General|Insurance|Superintendent", title) \
                    and not re.search(r"State (Senator|Assembly)|Member of", title):
                add(out, title, "Write-in" if row[9] == "Y" else row[7].strip(), row[3].strip(), int(row[12]))
        for row in list(workbook(fetch.get(base + "/csv-ballot-measures.xlsx")).worksheets[0].iter_rows(values_only=True))[1:]:
            if row[5] and row[7] is not None:
                add(out, row[5], "Yes", row[3].strip(), int(row[7]))
                add(out, row[5], "No", row[3].strip(), int(row[8]))
        return done(out, "California Secretary of State (certified Statement of Vote)",
                    f"https://www.sos.ca.gov/elections/prior-elections/statewide-election-results/general-election-november-{day.day}-{day.year}/statement-vote")


class Massachusetts(Reader):
    needs_certification = True           # the site does not say its figures are certified, so wait for the certification record
    SITE = "https://electionstats.state.ma.us"
    OFFICES = {"U.S. Senate", "U.S. House", "Governor", "Attorney General", "Secretary of the Commonwealth", "Treasurer", "Auditor"}

    def _contest(self, out, title, text):
        rows = list(csv.reader(io.StringIO(text)))
        head, total = rows[0], next(r for r in rows if r and r[0] == "TOTALS")
        keep = [k for k in range(3, len(head)) if head[k] not in ("Blanks", "Total Votes Cast")]
        labels = {k: "Write-in" if head[k] == "All Others" else head[k] for k in keep}
        towns = {r[0].strip(): [number(r[k]) for k in keep] for r in rows[1:] if r and r[0] and r[0] != "TOTALS"}
        check_sums(towns, [number(total[k]) for k in keep], f"Massachusetts {title}")
        for town, values in towns.items():
            for k, value in zip(keep, values):
                add(out, title, labels[k], town, value)

    def read(self, day, fetch):
        out = {}
        search = f"year_from:{day.year}/year_to:{day.year}"
        page = fetch.text(f"{self.SITE}/elections/search/{search}/stage:General")
        for block in page.split('<tr id="election-id-')[1:]:
            eid = re.match(r"\d+", block).group(0)
            td = cells(block.split('class="candidates_container_cell', 1)[0] + "</tr>")
            if len(td) >= 3 and td[1] in self.OFFICES:
                title = f"{td[1]} {td[2]} #{eid}"
                self._contest(out, title, fetch.get(f"{self.SITE}/elections/download/{eid}/precincts_include:0/").decode("utf-8-sig"))
        questions = fetch.text(f"{self.SITE}/ballot_questions/search/{search}")
        for qid in sorted(set(re.findall(r"ballot_questions/view/(\d+)", questions))):
            self._contest(out, f"Question #{qid}", fetch.get(f"{self.SITE}/ballot_questions/download/{qid}/precincts_include:0/").decode("utf-8-sig"))
        return done(out, "Massachusetts Secretary of the Commonwealth (official results)", f"{self.SITE}/elections/search/{search}/stage:General")


class Maryland(Reader):
    def _table(self, fetch, url) -> list[list[str]]:
        page = fetch.text(url)
        if "Official" not in page or "Unofficial" in page:
            raise NotPublished("Maryland has not marked these results official")
        return table_rows(re.findall(r"<table.*?</table>", page, re.S)[0])

    def _county_table(self, out, title, rows):
        head, body, total = rows[0], rows[1:-1], rows[-1]
        if total[0] != "Totals":
            raise ValueError(f"Maryland {title}: no totals row")
        table = {r[0]: [number(v) for v in r[1:]] for r in body}
        check_sums(table, [number(v) for v in total[1:]], f"Maryland {title}")
        for i, name in enumerate(head[1:]):
            name = re.sub(r" (Democratic|Republican|Green|Unaffiliated|Working Class Party|Other Candidates)$", "", name)
            name = re.sub(r"\s*\(Write-In\)", "", name)
            for county, values in table.items():
                add(out, title, "Write-in" if name == "Other Write-Ins" else name, county, values[i])

    def read(self, day, fetch):
        base = f"https://elections.maryland.gov/elections/{day.year}/general_results"
        stem = f"{base}/gen_detail_results_{day.year}"
        out = {}
        for title, page in (("Governor", "1_1"), ("Comptroller", "2_1"), ("Attorney General", "3_1")):
            self._county_table(out, title, self._table(fetch, f"{stem}_{page}.html"))
        for district in range(1, 9):
            self._county_table(out, f"Congress {district}", self._table(fetch, f"{stem}_4_{district}_District%20{district}.html"))
        for county_number in range(1, 25):
            page = fetch.text(f"{base}/gen_qresults_{day.year}_by_county_{county_number}.html")
            county = html.unescape(re.search(r"General Election Results for (.*?)</h", page, re.S).group(1)).strip()
            for table in re.findall(r"<table.*?</table>", page, re.S):
                rows = table_rows(table)
                if rows and re.fullmatch(r"Question \d+", rows[0][0]):
                    column = rows[0].index("Total")
                    for row in rows[1:3]:
                        add(out, rows[0][0], row[0].split()[0], re.sub(r" County$", "", county), number(row[column]))
        return done(out, "Maryland State Board of Elections (official results)", base + "/")


class Oregon(Reader):
    single_file = True
    def read(self, day, fetch):
        url = f"https://sos.oregon.gov/elections/Documents/statistics/{day.year}-November-General-Election-Official-Results.pdf"
        found, key, office = {}, None, None
        for lines in pdf_pages(fetch.get(url)):
            office, header, body = None, [], False
            for line in lines[1:]:
                if line in ("US Senator", "Governor") or line.startswith(("US Representative", "Secretary of State", "State Treasurer", "Attorney General")):
                    office = line.split(",")[0]
                    key, header, body = office, [], False
                    continue
                district = re.fullmatch(r"(\d)(?:st|nd|rd|th) District", line)
                if district and office and office.startswith("US Rep"):
                    key, header, body = f"US Representative {district.group(1)}", [], False
                    continue
                if office is None:
                    continue
                row = re.fullmatch(r"([A-Za-z][A-Za-z ]*?) ((?:[\d,]+ ?)+)", line)
                if row:
                    values = [number(x) for x in row.group(2).split()]
                    entry = found.setdefault(key, {"header": header, "rows": {}, "total": None})
                    if row.group(1) == "TOTALS":
                        entry["total"] = values
                    else:
                        entry["rows"][row.group(1)] = values
                    body = True
                elif not body:
                    header.append(line)
        out = {}
        for title, entry in found.items():
            if entry["total"] is None:
                continue
            check_sums(entry["rows"], entry["total"], f"Oregon {title}")
            labels = headed_columns(entry["header"], len(entry["total"]))
            for i, label in enumerate(labels):
                for county, values in entry["rows"].items():
                    add(out, title, label, county, values[i])
        return done(out, "Oregon Secretary of State (official results)", url)


def headed_columns(header: list[str], columns: int) -> list[str]:
    """Oregon prints the candidates' names as stacked headings, which the text layer interleaves. Each column is labelled with all the heading words, so a
    column is told apart by its figure; the matcher still needs the surname to be printed. The last column is the write-ins."""
    text = " ".join(header)
    return [f"{text} [{i + 1}]" for i in range(columns - 1)] + ["Write-in"]


class NewYork(Reader):
    single_file = True
    def read(self, day, fetch):
        url = f"https://elections.ny.gov/certified-november-{day.day}-{day.year}-general-election-results"
        answer = fetch.get(url)                              # redirects straight to the certified workbook (a page linking it is read too)
        if answer[:2] != b"PK":
            links = re.findall(r'href="([^"]+\.xlsx[^"]*)"', answer.decode("utf-8", errors="replace"))
            if not links:
                raise NotPublished("New York's certified workbook is not linked yet")
            books = [fetch.get(urllib.parse.urljoin(url, html.unescape(link))) for link in links]
        else:
            books = [answer]
        out = {}
        for book in books:
            for sheet in workbook(book).worksheets:
                district = re.fullmatch(r"CD (\d+)", sheet.title)
                if district or re.search(r"Governor|Comptroller|Attorney|Senat|Proposal", sheet.title):
                    if not re.search(r"State Senat|^SD", sheet.title):
                        self._sheet(out, sheet.title, list(sheet.iter_rows(values_only=True)), bool(district))
            if out:
                break
        return done(out, "New York State Board of Elections (certified results)", url)

    def _sheet(self, out, title, rows, by_candidate_rows):
        """A candidate has a line or a column for each party that nominated them; they are added together."""
        if by_candidate_rows:
            start = next(i for i, r in enumerate(rows) if r and str(r[0]).startswith("Candidate Name"))
            heads = [re.sub(r"\s+", " ", str(v or "")).strip() for v in rows[start]]
            columns = {k: re.sub(r"^(Part of )?| (County )?Vote Results$| County$", "", v).strip() for k, v in enumerate(heads) if "Vote Results" in v}
            columns = {k: re.sub(r" County$", "", v) for k, v in columns.items()}
            for row in rows[start + 1:]:
                name = re.sub(r"\s+", " ", str(row[0] or "")).strip()
                if name.startswith("Total Votes"):
                    break
                if not name or re.match(r"(blank|void)", name, re.I):
                    continue
                name = "Write-in" if re.match(r"scattering|write", name, re.I) else re.sub(r"\s*\([A-Z]+\)\s*$", "", name).strip()
                for k, county in columns.items():
                    add(out, title, name, county, int(row[k] or 0))
            return
        start = next(i for i, r in enumerate(rows) if r and str(r[0]).strip().lower().startswith("county"))
        heads = [str(v or "").replace("\n", " ").strip() for v in rows[start]]
        labels = {}
        for k, head in enumerate(heads[1:], 1):
            if head and not re.match(r"(blank|void|total|over|under)", head, re.I):
                labels[k] = "Write-in" if re.match(r"scattering|write", head, re.I) else re.sub(r"\s*\([A-Z]+\)\s*$", "", head).split("/")[0].strip()
        for row in rows[start + 1:]:
            county = str(row[0] or "").strip()
            if not county:
                continue
            if county.lower().startswith("total"):
                break
            if county.lower().startswith("new york city"):
                continue
            for k, label in labels.items():
                add(out, title, label, re.sub(r" County$", "", county), int(row[k] or 0))


class Kansas(Reader):
    OFFICES = ("United-States-Senate", "United-States-House-of-Representatives", "Governor", "Attorney-General", "Secretary-of-State", "State-Treasurer",
               "Commissioner-of-Insurance")

    def read(self, day, fetch):
        base = f"https://sos.ks.gov/elections/{day:%y}elec"
        stem = f"{base}/{day.year}-General-Election"
        official, key = {}, None
        for line in pdf_pages(fetch.get(f"{stem}-Official-Vote-Totals.pdf"))[0]:
            found = re.fullmatch(r"(?:[A-Z]+)-(.+?) ([\d,]+) [\d.]+%", line)
            if found and key:
                official[key].append((found.group(1).split(" / ")[0].strip(), number(found.group(2))))
            elif not re.search(r"\d%$", line):
                key = line.strip()
                official[key] = []
        out, statewide = {}, {}
        for office in self.OFFICES:
            book = workbook(fetch.get(f"{stem}-{office}-Precinct-Level-Results.xlsx"))
            labels = {}
            for row in list(book.worksheets[0].iter_rows(values_only=True))[1:]:
                if not row[0]:
                    continue
                district = str(row[2]).rsplit(" ", 1)[-1] if "House" in office else ""
                who = re.sub(r"^(DEM|REP|LIB|IND) ", "", str(row[3]).split(" / ")[0].strip())
                title = f"{office} {district}".strip()
                labels.setdefault(title, {})[surname(who)] = who
                add(out, title, who, row[0], int(row[5]))
            for sheet in book.worksheets[1:]:              # counties that report apart from the precinct list
                rows = list(sheet.iter_rows(values_only=True))
                head = next(i for i, r in enumerate(rows) if isinstance(r[0], int)) - 1
                total = next(r for r in rows if r[0] == "ZZZ" or r[1] == "COUNTY TOTALS")
                district = re.search(r"(\d+)\s*$", str(rows[head - 1][0] or "")) if "House" in office else None
                for k, name in enumerate(rows[head]):
                    if k < 1 or not name:
                        continue
                    word = surname(re.sub(r"^(DEM|REP|LIB|IND) ", "", str(name).split(" / ")[0].strip()))
                    titles = [t for t, known in labels.items() if word in known and (not district or t.endswith(f" {district.group(1)}"))]
                    if len(titles) == 1:
                        add(out, titles[0], labels[titles[0]][word], sheet.title.title(), int(total[k]))
        for title, choices in out.items():                 # the certified statewide totals: the block naming exactly these people, within a vote or two
            for lines in official.values():
                by_surname = {surname(re.sub(r"^[RDL]-", "", name)): value for name, value in lines}
                if set(by_surname) == {surname(label) for label in choices} and all(abs(by_surname[surname(k)] - sum(v.values())) <= 2 for k, v in choices.items()):
                    statewide[title] = {label: by_surname[surname(label)] for label in choices}
                    break
        return done(out, "Kansas Secretary of State (official results)", "https://sos.ks.gov/elections/election-results.html", statewide)


def surname(name: str) -> str:
    last_first = "," in name
    parts = re.sub(r"[^a-z ]", " ", name.split(",")[0].lower() if last_first else name.lower()).split()
    parts = [p for p in parts if p not in {"jr", "sr", "ii", "iii", "iv"}]
    return parts[-1] if parts else ""


class Missouri(Reader):
    single_file = True
    def read(self, day, fetch):
        url = f"https://www.sos.mo.gov/CMSImages/ElectionResultsStatistics/ActualResults-November{day.day}{day.year}.pdf"
        pages = pdf_pages(fetch.get(url))
        out, title, labels = {}, None, []
        district, blocks = None, {}
        for lines in pages:
            title = None
            for i, line in enumerate(lines):
                if line.startswith("U.S. Representative"):
                    district = int(re.match(r"District (\d+)", lines[i + 1]).group(1))
                    blocks.setdefault(district, [(line, lines[i + 1])])
                    continue
                if line.startswith("State "):
                    district = None
                measure = re.fullmatch(r"(Amendment \d+|Proposition [A-Z]) YES NO Total", line)
                if measure:
                    title, labels, district = measure.group(1), ["Yes", "No"], None
                    continue
                if re.fullmatch(r"(\S+ \S+ ){2,}Total", line) and i and "Auditor" in " ".join(lines[max(0, i - 4):i]):
                    parts = line.split()[:-1]
                    title, labels, district = "Auditor", [" ".join(parts[k:k + 2]) for k in range(0, len(parts), 2)], None
                    continue
                if line.startswith(("State Senator", "Circuit Judge", "Associate Circuit", "Nonpartisan")):
                    title = None
                    continue
                if district and not line.startswith(("District ", "State ", "Missouri Office", "OFFICIAL", "General Election", "Republican")):
                    blocks[district].append(line)
                row = re.fullmatch(r"(.+?)((?: \d+){3,4})", line)
                if title and row and row.group(1) != "Total":
                    values = [int(x) for x in row.group(2).split()]
                    if len(values) != len(labels) + 1:
                        continue
                    if sum(values[:-1]) != values[-1]:
                        raise ValueError(f"Missouri: {line}")
                    county = "Jackson" if row.group(1) == "Kansas City" else row.group(1)
                    for label, value in zip(labels, values):
                        add(out, title, label, county, value)
        for number_, block in sorted(blocks.items()):
            heading, names = block[0]
            count = len(heading.replace("U.S. Representative ", "").split())
            rows, total = {}, None
            for line in block[1:]:
                found = re.fullmatch(r"(.+?)((?: \d+){%d})" % (count + 1), line)
                if not found:
                    continue
                values = [int(x) for x in found.group(2).split()]
                if sum(values[:-1]) != values[-1]:
                    raise ValueError(f"Missouri District {number_}: {line}")
                if found.group(1) == "Total":
                    total = values[:-1]
                    continue
                county = "Jackson" if found.group(1) in ("Jackson", "Kansas City") else found.group(1)
                rows[county] = [a + b for a, b in zip(rows.get(county, [0] * count), values[:-1])]
            if not total:
                continue
            check_sums(rows, total, f"Missouri District {number_}")
            printed = names.replace(f"District {number_} ", "").replace(" Total", "")
            title = f"Congress {number_}"
            for i in range(count):
                label = "Write-in" if heading.endswith("Write-In") and i == count - 1 else f"{printed} [{i + 1}]"
                for county, values in rows.items():
                    add(out, title, label, county, values[i])
        return done(out, "Missouri Secretary of State (official results)", url)


class Kentucky(Reader):
    single_file = True
    def read(self, day, fetch):
        url = f"https://elect.ky.gov/results/2020-2029/Documents/{day.year}%20General%20Certification%20of%20Vote%20Totals%20Final.pdf"
        found, key = {}, None
        for lines in pdf_pages(fetch.get(url))[:15]:
            text = " ".join(lines[:12])
            if "State Senator" in text:
                break
            if "For the office of" in text:                  # a title page: it names the office its tables follow
                key = "United States Senator" if "United States Senator" in text else None
                continue
            district = re.search(r"(\d)(?:st|nd|rd|th) Congressional District", text)
            if district:
                key = f"Congress {district.group(1)}"
            elif "United States Senator" in text and key is None:
                key = "United States Senator"
            if key is None:
                continue
            entry = found.setdefault(key, {"header": "", "rows": {}, "total": None})
            for line in lines:
                row = re.fullmatch(r"([A-Za-z][A-Za-z .']*?) ((?:[\d,]+ ?)+)", line.strip())
                if not row:
                    entry["header"] += " " + line
                    continue
                values = [number(x) for x in row.group(2).split()]
                if row.group(1) == "Total Votes":
                    entry["total"] = values
                elif not row.group(1).endswith(("Election Results", "November")):
                    entry["rows"][row.group(1)] = values
        out = {}
        for title, entry in found.items():
            total = entry["total"]
            if not total:
                continue
            rows = {k: v for k, v in entry["rows"].items() if len(v) == len(total)}
            check_sums(rows, total, f"Kentucky {title}")
            write_in = "Write-In" in entry["header"]
            for i in range(len(total)):
                label = "Write-in" if write_in and i == len(total) - 1 else f"{entry['header']} [{i + 1}]"
                for county, values in rows.items():
                    add(out, title, label, county, values[i])
        return done(out, "Kentucky Secretary of State (certified results)", url)


class Illinois(Reader):
    PAGE = "https://www.elections.il.gov/electionoperations/ElectionVoteTotalsCounty.aspx"
    CITIES = {"CITY OF BLOOMINGTON": "McLean", "CITY OF CHICAGO": "Cook", "CITY OF DANVILLE": "Vermilion", "CITY OF EAST ST. LOUIS": "St. Clair",
              "CITY OF GALESBURG": "Knox", "CITY OF ROCKFORD": "Winnebago"}
    OFFICES = re.compile(r"UNITED STATES SENATOR|\d+(ST|ND|RD|TH) CONGRESS|GOVERNOR.*|ATTORNEY GENERAL|SECRETARY OF STATE|COMPTROLLER|TREASURER")

    def _contests(self, page: str) -> dict[str, dict[str, int]]:
        out = {}
        for title, table in re.findall(r"<asp:Label[^>]*>([^<]+)</asp:Label>.*?<table[^>]*SearchListTable[^>]*>(.*?)</table>", page, re.S):
            title = html.unescape(title).strip()
            if not self.OFFICES.fullmatch(title):
                continue
            for row in re.findall(r"<tr.*?</tr>", table, re.S):
                td = [html.unescape(re.sub(r"<[^>]+>", " ", c)).strip() for c in re.findall(r"<td.*?</td>", row, re.S)]
                if len(td) >= 3 and td[0] not in ("Vote Totals", ""):
                    votes = out.setdefault(title, {})
                    votes[td[0]] = votes.get(td[0], 0) + number(td[2])
        return out

    @staticmethod
    def _state(page: str) -> dict:
        return {n: html.unescape(v) for n, v in re.findall(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', page)}

    def read(self, day, fetch):
        index = fetch.text("https://www.elections.il.gov/electionoperations/ElectionVoteTotals.aspx")
        link = re.search(r'href="(ElectionVoteTotalsCounty\.aspx\?ID=[^"]+)"', index)
        url = urllib.parse.urljoin(self.PAGE, html.unescape(link.group(1))) if link else self.PAGE
        page = fetch.text(url)
        chosen = re.search(r'<select[^>]*name="ctl00\$ContentPlaceHolder1\$ddlElections".*?</select>', page, re.S)
        options = dict((label.strip(), value) for value, label in re.findall(r'value="([^"]*)"[^>]*>([^<]*)<', chosen.group(0) if chosen else ""))
        election = next((value for label, value in options.items() if re.search(rf"\b{day.year}\b", label) and "GENERAL ELECTION" in label.upper()), None)
        if election is None:
            raise NotPublished(f"Illinois does not list the {day.year} general election yet")
        if not re.search(rf'<option selected="selected" value="{re.escape(election)}"', chosen.group(0)):
            form = {**self._state(page), "__EVENTTARGET": "ctl00$ContentPlaceHolder1$ddlElections", "__EVENTARGUMENT": "", "ctl00$ContentPlaceHolder1$ddlElections": election}
            page = fetch.post(url, form).decode("utf-8", errors="replace")
        jurisdictions = re.search(r'<select[^>]*name="ctl00\$ContentPlaceHolder1\$ddlJurisdictions".*?</select>', page, re.S)
        if jurisdictions is None:
            raise NotPublished("Illinois has no jurisdiction list for this election")
        first = self._contests(page)                        # the default jurisdiction answers an empty page when posted back
        out = {}
        for attributes, name in re.findall(r"<option([^>]*)>([^<]*)<", jurisdictions.group(0)):
            value = re.search(r'value="([^"]*)"', attributes).group(1)
            name = html.unescape(name).strip()
            if "selected" in attributes:
                found = first
            else:
                form = {**self._state(page), "__EVENTTARGET": "ctl00$ContentPlaceHolder1$ddlJurisdictions", "__EVENTARGUMENT": "",
                        "ctl00$ContentPlaceHolder1$ddlElections": election, "ctl00$ContentPlaceHolder1$ddlJurisdictions": value}
                found = self._contests(fetch.post(url, form).decode("utf-8", errors="replace"))
            for title, votes in found.items():
                for who, count in votes.items():
                    add(out, title, who, self.CITIES.get(name, name), count)
        return done(out, "Illinois State Board of Elections (official vote totals)", "https://www.elections.il.gov/electionoperations/ElectionVoteTotals.aspx")


class Wisconsin(Reader):
    """By hand only: `python -m ingestion.certified_results --state WI --file <the certified ward-by-ward report> --apply`."""

    def covers(self, day):
        return False

    single_file = True

    def read_file(self, data: bytes, day: date) -> list[Contest]:
        import tempfile
        from pathlib import Path

        from ingestion import load_wisconsin_ward_results as wards
        out = {}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:          # the ward reader leaves the workbook open
            path = Path(folder) / "wards.xlsx"
            path.write_bytes(data)
            for contest in wards.contests(str(path)):
                title = contest["title"]
                if re.search(r"STATE SENATOR|ASSEMBLY", title):
                    continue
                labels = [re.sub(r"\s+", " ", n).strip() for n in contest["names"]]          # the running mate stays in the label (lieutenant governor)
                labels = ["Write-in" if n.upper() == "SCATTERING" or "write-in" in n.lower() else n for n in labels]
                for county, _ward, values in contest["rows"]:
                    for label, value in zip(labels, values[1:]):
                        add(out, title, label, county.strip(), value)
        return done(out, "Wisconsin Elections Commission (certified ward results)", "https://elections.wi.gov/elections/election-results")


def english(texts) -> str:
    return next((t.get("text") or "" for t in texts or [] if t.get("languageId") == "en"), "")


class EnhancedVoting(Reader):
    """The states whose own results site runs on Enhanced Voting. The election says for itself whether its results are official (isOfficialResults);
    until it does, nothing is read. Each contest's counties (towns in Rhode Island) come from its own breakdown and must add up to its statewide figure."""

    WANTED = re.compile(r"senat|congress|house of representatives|u\.?s\.? (house|representative)|governor|attorney general|secretary of state|treasurer|auditor|"
                        r"commissioner|superintendent|comptroller|public service|^psc|amendment|referendum|initiative|question|measure|proposition|supreme court|court of appeals|"
                        r"^\d+\. ", re.I)
    LOCAL = re.compile(r"state senat|state house|state representative|general assembly|legislative district|house of delegates|county|city|town\b|council|school board|"
                       r"sheriff|mayor|superior court|district court|circuit court|water|fire|:", re.I)

    def __init__(self, base: str, jurisdiction: str, source: str, fips_prefix: str | None = None):
        self.base, self.jurisdiction, self.source, self.fips_prefix = base, jurisdiction, source, fips_prefix

    def covers(self, day):
        return True

    def _json(self, fetch, path: str):
        import json
        return json.loads(fetch.get(self.base + path).decode("utf-8-sig"))

    def read(self, day, fetch):
        listed = self._json(fetch, f"/jurisdictions/{self.jurisdiction}").get("elections") or []
        elections = [e for e in listed if str(e.get("electionDate", ""))[:10] == day.isoformat() and not re.search("primary", english(e.get("name")), re.I)]
        if not elections:
            raise NotPublished(f"{self.source}: no election listed for {day}")
        out, statewide, elsewhere = {}, {}, {}
        for entry in elections:
            root = f"/elections/{self.jurisdiction}/{entry['publicElectionId']}/data"
            data = self._json(fetch, root)
            flags = data.get("election") or {}
            if flags.get("isOfficialResults") is not True or flags.get("isProduction") is not True:
                raise NotPublished(f"{self.source}: these results are not marked official yet")
            for item in data.get("ballotItems") or []:
                title = english(item.get("name"))
                if not self.WANTED.search(title) or self.LOCAL.search(title):
                    continue
                title = title if title not in out else f"{title} #{item['id']}"
                detail = self._json(fetch, f"{root}/ballot-item/{item['id']}")
                for place in (detail.get("ballotItemWithBreakdown") or detail).get("breakdownResults") or []:
                    locality = place.get("locality") or {}
                    county = self.fips_prefix + str(locality.get("mapFeatureId")) if self.fips_prefix else english(locality.get("name"))
                    for option in place.get("ballotOptions") or []:
                        label, votes = self._label(option), int(option.get("voteCount") or 0)
                        if english(locality.get("name")).startswith("Federal"):       # overseas and military ballots Rhode Island counts in no town
                            row = elsewhere.setdefault(title, {})
                            row[label] = row.get(label, 0) + votes
                        else:
                            add(out, title, label, county, votes)
                for option in (item.get("summaryResults") or {}).get("ballotOptions") or []:
                    statewide.setdefault(title, {})[self._label(option)] = int(option.get("voteCount") or 0)
        return done(out, self.source, self.base.split("/api")[0], statewide, elsewhere)

    @staticmethod
    def _label(option) -> str:
        name = english(option.get("name")).strip()
        while re.search(r"\s*\([^)]*\)$", name):
            name = re.sub(r"\s*\([^)]*\)$", "", name)
        return "Write-in" if re.match(r"write", name, re.I) else name


class Clarity(Reader):
    """A state whose own results site is Clarity. The site carries no "official" mark, so nothing is read until the state is recorded as certified."""

    needs_certification = True
    BASE = "https://results.enr.clarityelections.com"

    def __init__(self, state: str, source: str):
        self.state, self.source = state, source

    def covers(self, day):
        return True

    def read(self, day, fetch):
        import json

        def read_json(url):
            return json.loads(fetch.get(url).decode("utf-8-sig"))

        wanted = f"{day.month}/{day.day}/{day.year}"
        listed = [e for e in read_json(f"{self.BASE}/{self.state}/elections.json")
                  if str(e.get("Date", "")).split(" ")[0] == wanted and not e.get("County") and not re.search("primary", e.get("ElectionName", ""), re.I)]
        if len(listed) != 1:
            raise NotPublished(f"{self.source}: {len(listed)} elections listed for {day}")
        root = f"{self.BASE}/{self.state}/{listed[0]['EID']}"
        version = fetch.get(f"{root}/current_ver.txt").decode().strip()
        summary = read_json(f"{root}/{version}/json/en/summary.json")
        details = {c["K"]: c for c in read_json(f"{root}/{version}/json/details.json").get("Contests") or []}
        out, statewide = {}, {}
        for contest in summary:
            title, places = contest["C"].strip(), details.get(contest.get("K"))
            if re.search(r"state senat|state representative|state house", title, re.I) or places is None:
                continue
            title = title if title not in out else f"{title} #{contest['K']}"
            names = ["Write-in" if re.match("write", n, re.I) else n.strip() for n in contest["CH"]]
            for county, votes in zip(places["P"], places["V"]):
                for name, count in zip(names, votes):
                    add(out, title, name, county, int(count))
            for name, count in zip(names, contest["V"]):
                statewide.setdefault(title, {})[name] = int(count)
        return done(out, self.source, root, statewide)


class Minnesota(Reader):
    """The Secretary of State's county and statewide result files. They carry no "official" mark, so they wait for the state to be recorded as certified."""

    needs_certification = True

    def read(self, day, fetch):
        from ingestion.load_minnesota_precinct_results import parse

        base = f"https://electionresultsfiles.sos.mn.gov/{day:%Y%m%d}/"

        def rows(name):
            return parse(fetch.get(base + name).decode("utf-8-sig", "replace"))

        def title(office, district):
            return office if not district or office.endswith(district) else f"{office} {district}"

        out, statewide = {}, {}
        for county, _precinct, office, district, candidate, votes, _total in rows("allracesbycounty.txt"):
            if office.startswith(("State Senator", "State Representative", "Judge - ", "County ", "Soil and Water")) and not office.startswith("Judge - Court of Appeals"):
                continue
            label = "Write-in" if re.match("write", candidate, re.I) else candidate
            add(out, title(office, district), label, f"27{2 * int(county) - 1:03d}", votes)      # the state numbers its counties in FIPS order
        for name in ("ussenate.txt", "governor.txt", "ushouse.txt"):
            for _county, _precinct, office, district, candidate, votes, _total in rows(name):
                label = "Write-in" if re.match("write", candidate, re.I) else candidate
                if sum(out.get(title(office, district), {}).get(label, {}).values()) != votes:
                    raise ValueError(f"Minnesota {office} {district}: the counties do not add up to the statewide figure for {label}")
                statewide.setdefault(title(office, district), {})[label] = votes
        return done(out, "Minnesota Secretary of State (certified results)", base, statewide)


class ResultsSW(Reader):
    """The Secretary of State sites with a "County Level" download for each contest (resultsSW.aspx). The page heads itself "Official Results" or
    "Unofficial Results"; only the first is read, and only once the state is recorded as certified (the download's own first line says "Unofficial" on
    every one of these sites, official or not). A contest's counties must add up to its totals row."""

    needs_certification = True
    PAGES = ("type=SW&map=CTY", "type=CG&map=DIST", "type=PA&map=CTY")          # statewide offices, Congress, ballot measures

    def __init__(self, site: str, source: str, pages: tuple[str, ...] | None = None):
        self.site, self.source, self.PAGES = site, source, pages or self.PAGES

    def read(self, day, fetch):
        out = {}
        url = f"{self.site}/resultsSW.aspx"
        for query in self.PAGES:
            page = fetch.text(f"{url}?{query}")
            seen = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)))
            if "Unofficial Results" in seen or not re.search(rf"\bOfficial Results\b.{{0,60}}?\b{day.year}\b", seen):
                raise NotPublished(f"{self.source}: the site does not mark these results official")
            titles = [" ".join(t.split()) for t in re.findall(r'class="display-results-box-a">\s*<h1>([^<]+)</h1>', page)]
            buttons = re.findall(r"""__doPostBack\('([^']+)',''\)" [^>]*?value="County Level" raceid="(\d+)\"""", page)
            if len(buttons) != len(titles):
                raise ValueError(f"{self.source} {query}: {len(titles)} contests but {len(buttons)} county downloads")
            fields = {n: html.unescape(v) for n, v in re.findall(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', page)}
            for title, (target, race) in zip(titles, buttons):
                title = html.unescape(title)
                title = title if title not in out else f"{title} #{race}"
                book = workbook(fetch.post(f"{url}?{query}", {**fields, "__EVENTTARGET": target, "__EVENTARGUMENT": ""}))
                self._sheet(out, title, list(book.worksheets[0].iter_rows(values_only=True)))        # the first sheet is the total of all ways of voting
        return done(out, self.source, url)

    def _sheet(self, out, title, rows):
        head = next(i for i, r in enumerate(rows) if len(r) > 1 and r[1] == "County")
        names = [" ".join(str(h).split()) for h in rows[head][2:] if h not in (None, "")]
        counties, total = {}, None
        for row in rows[head + 1:]:
            county = str(row[1] or "").strip()
            if not county:
                continue
            values = [number(v if v is not None else 0) for v in row[2:2 + len(names)]]
            if county.upper() == "TOTALS":
                total = values
            else:
                counties[county] = values
        if total is None:
            raise ValueError(f"{self.source} {title}: no totals row")
        check_sums(counties, total, f"{self.source} {title}")
        for i, name in enumerate(names):
            for county, values in counties.items():
                add(out, title, "Write-in" if re.match("write", name, re.I) else name, county, values[i])


READERS: dict[str, Reader] = {
    "AL": Alabama(), "CA": California(), "IL": Illinois(), "KS": Kansas(), "KY": Kentucky(), "LA": Louisiana(), "MA": Massachusetts(), "MD": Maryland(),
    "MO": Missouri(), "NC": NorthCarolina(), "NY": NewYork(), "OR": Oregon(), "WI": Wisconsin(),
    "CO": Clarity("CO", "Colorado Secretary of State (certified results)"),
    "IA": Clarity("IA", "Iowa Secretary of State (certified results)"),
    "MN": Minnesota(),
    "NE": ResultsSW("https://electionresults.nebraska.gov", "Nebraska Secretary of State (official results)"),
    "NM": ResultsSW("https://electionresults.sos.nm.gov", "New Mexico Secretary of State (official results)",
                    ("type=FED&map=CTY", "type=SW&map=CTY", "type=SWX&map=CTY", "type=JMC&map=CTY", "type=CLX&map=CTY")),
    "GA": EnhancedVoting("https://results.sos.ga.gov/results/public/api", "Georgia", "Georgia Secretary of State (official results)"),
    "RI": EnhancedVoting("https://electionresults.ri.gov/results/public/api", "RhodeIsland", "Rhode Island Board of Elections (official results)"),
    "UT": EnhancedVoting("https://electionresults.utah.gov/results/public/api", "Utah", "Utah Lieutenant Governor's Office (official results)"),
    "VA": EnhancedVoting("https://enr.elections.virginia.gov/results/public/api", "virginia", "Virginia Department of Elections (official results)", "51"),
    "WA": EnhancedVoting("https://results.votewa.gov/results/public/api", "washington", "Washington Secretary of State (official results)"),
}
