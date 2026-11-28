"""Daily, free U.S. poll collection. No AI calls, forecasts or inferred polls.

PollResults/NYT provides individual survey questions, including generic ballot
and approval. Original YouGov releases supply national topics. Wikipedia's
cited tables extend coverage to state chambers, statewide offices and measures.
Race imports require an unambiguous race/candidate match. Reviewed original
weighted State Navigate releases may seed their explicitly named district
contests. Unresolved questions are reported, never guessed.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from sqlalchemy import func, inspect
from sqlalchemy.orm import joinedload, selectinload

from app.db import SessionLocal
from app.models.election import Candidate, ElectionType, GenericBallotPoll, GenericBallotResponse, Office, OfficeType, Poll, PollResponse, PollSourceRecord, Race, RaceStatus, State, TopicPoll, TopicPollResponse
from app.services import polling_review_queue, survey_identity as identity
from ingestion import load_wikipedia_polls as wiki
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "data/us_polling_review"
REPORT = ROOT / "data/us_poll_collection_report.json"
CHECKPOINTS = ROOT / "data/us_poll_checkpoints.json"      # per-provider/category: the source records already seen (id -> content hash) and when each was last fully reconciled
API = "https://api.pollresults.org/v1.0/politics/results/"
logger = logging.getLogger(__name__)
YOUGOV = "https://yougov.com/en-us/content/the-economist"
GALLUP_DSA = "https://news.gallup.com/poll/715523/democrats-advantage-party-image-issues.aspx"
KINDS = ("senate", "house", "governor", "other", "approval")
WIKI_PAGE_LIMIT = 250
WIKI_BUDGET_SECONDS = 600
LEG_TYPES = {OfficeType.STATE_HOUSE, OfficeType.STATE_LEG_LOWER, OfficeType.STATE_LEG_UPPER}
TYPE_MAP = {"U.S. Senate": {OfficeType.SENATE}, "U.S. House": {OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL}, "Governor": {OfficeType.GOVERNOR},
    "Attorney General": {OfficeType.ATTORNEY_GENERAL}, "Lieutenant Governor": {OfficeType.LIEUTENANT_GOVERNOR}, "Secretary of State": {OfficeType.SECRETARY_OF_STATE},
    "State Senate": {OfficeType.STATE_LEG_UPPER}, "State House": {OfficeType.STATE_LEG_LOWER, OfficeType.STATE_HOUSE}, "Ballot Issue": {OfficeType.BALLOT_MEASURE}}
FULL_PASS_EVERY = 23 * 3600                       # a complete walk of every category at least daily (23 h so a slightly late six-hour run still counts)
CORRECTION_TOLERANCE = .015                      # a same-survey record whose shares differ by more than rounding is a possible correction, queued for review
# Answers that are not a candidate. "Don't know/Someone else" is a neutral label the feed uses on its own (normalised: dontknowsomeoneelse); it is not a roster gap.
UNKNOWN = {"dontknow", "undecided", "someoneelse", "wouldnotvote", "other", "neither", "refused", "notsure", "notvoting", "dontknowsomeoneelse"}


def norm(value) -> str:
    return identity.normalize_label(str(value or ""))


def fraction(value) -> float:
    if isinstance(value, bool):
        raise ValueError("boolean response")
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 100:
        raise ValueError("invalid response percentage")
    return value / 100


def field_date(value) -> date:
    for fmt in ("%m/%d/%y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except (ValueError, TypeError):
            pass
    raise ValueError("missing/invalid fieldwork date")


def source_url(value) -> str:
    url = urlparse(str(value or ""))
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
        raise ValueError("missing public source citation")
    return str(value)


@dataclass
class Question:
    kind: str
    target: int | str
    pollster: str
    end: date
    sample: int | None
    population: str | None
    url: str
    responses: dict
    stage: str | None = None
    house_party: str | None = None
    source_id: str | None = None            # the provider's own poll id (provenance sidecar; never shown)
    context: str | None = None              # the logical question it answers (category + question id): one poll id can carry several races
    content_hash: str | None = None
    source_posted: str | None = None


class Web:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "TheElectionTerminal/1.0 (daily public polling collector)"

    def get(self, url, params=None):
        response = self.session.get(url, params=params, timeout=(8, 30), stream=True)
        # Do not retry a security challenge or hammer a rate-limited host.
        response.raise_for_status()
        body = bytearray()
        for block in response.iter_content(65536):
            body.extend(block)
            if len(body) > 16 * 1024 * 1024:
                raise ValueError("poll source exceeds 16 MB limit")
        return bytes(body)

    def api(self, kind, known=None):
        """Every record of one category, newest-posted first. With `known` ({source id: content hash} of what was already accepted) it starts at the feed head every time and stops after the first
        page in which EVERY record is already known and unchanged -- the cursor order is newest-posted-first and stable, so a record posted since the last run is on a page before that overlap.
        A cursor is a pagination continuation, never a way to find new polls, and the fieldwork date is not a watermark (an old poll can be posted late)."""
        rows, seen, cursor = [], set(), None
        for _ in range(100):
            data = json.loads(self.get(API + kind, {"limit": 100, **({"cursor": cursor} if cursor else {})}))
            batch = data.get("results")
            if not isinstance(batch, list):
                raise ValueError("poll API schema changed: no results list")
            rows.extend(batch)
            cursor = data.get("cursor")
            if not cursor:
                return rows
            if known is not None and batch and all(known.get(str(r.get("pollId"))) == row_hash(r) for r in batch):
                return rows
            if cursor in seen or not batch:
                raise ValueError("poll API pagination is incomplete/repeated")
            seen.add(cursor)
            time.sleep(.15)
        raise ValueError("poll API exceeded bounded pagination")


def row_hash(row) -> str:
    """A hash of a source record's content, so an unchanged record is recognised and a corrected one is not (the feed advertises no ETag or Last-Modified)."""
    return hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:20]


def district_key(value):
    return norm(value).lstrip("0") or "0"


def measure_key(value):
    value = re.sub(r"\bid\b", "identification", str(value), flags=re.I)
    return norm(value)


def match_race(poll, question, races, abbr_by_fips):
    """(race, None) for one unambiguous match, else (None, reason). The reasons keep apart what a single "unmatched" bucket hid: an office this app does not carry, a stage it does not support
    (primary runoffs...), no stored race for that office/state/date/stage, a district or measure that does not resolve, a roster that lacks an answered candidate, an ambiguous match."""
    kinds = TYPE_MAP.get(poll.get("officeType"), set())
    if not kinds:
        return None, "unsupported_office"
    election = field_date(poll.get("electionDate"))
    stage = question.get("stage", "").lower()
    if stage not in ("general", "primary", "runoff"):
        return None, "unsupported_stage"
    candidates = [r for r in races if r.office.type in kinds and abbr_by_fips.get(r.office.state_fips) == poll.get("state") and r.election_date == election
                  and (r.election_type == ElectionType.PRIMARY if stage == "primary" else r.election_type == ElectionType.GENERAL)
                  and (bool(r.is_runoff) if stage == "runoff" else not r.is_runoff)]
    if not candidates:
        return None, "no_stored_race_for_office_state_date_stage"
    number = question.get("seatNumber")
    if number not in (None, "") and kinds.intersection({OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL, *LEG_TYPES}):
        candidates = [r for r in candidates if district_key(r.office.district) == district_key(number)]
        if not candidates:
            return None, "district_not_found"
    if kinds == {OfficeType.BALLOT_MEASURE}:
        key = measure_key(question.get("seatName"))
        if len(key) < 6:
            return None, "measure_unresolved"
        candidates = [r for r in candidates if key in measure_key(r.office.title or "") or key == measure_key(r.office.district)]
        if not candidates:
            return None, "measure_unresolved"
    else:
        names = {norm(a.get("candidateName")) for a in question.get("answers", []) if norm(a.get("candidateName")) not in UNKNOWN}
        candidates = [r for r in candidates if names and names <= {norm(c.name) for c in r.candidates if not c.withdrawn}]
        if not candidates:
            return None, "candidate_roster_mismatch"
    return (candidates[0], None) if len(candidates) == 1 else (None, "ambiguous_race")


def matching_race(poll, question, races, abbr_by_fips):
    return match_race(poll, question, races, abbr_by_fips)[0]


def api_questions(rows, races, abbr_by_fips, today, rejected, detail=None):
    detail = detail if detail is not None else Counter()          # the finer rejection ledger; `rejected` keeps its established keys
    race_index = defaultdict(list)
    for race in races:
        race_index[(abbr_by_fips.get(race.office.state_fips), race.election_date)].append(race)
    for poll in rows:
        try:
            end = field_date(poll.get("endDate"))
            if not date(2025, 1, 1) <= end <= today:
                continue
            if poll.get("hypothetical") not in (None, "", False, "FALSE"):
                continue
            url = source_url(poll.get("urlTopline") or poll.get("url") or poll.get("urlArticle"))
            pollster = (poll.get("displayName") or poll.get("pollster") or "").strip()
            if not pollster:
                raise ValueError("missing pollster")
            house_party = poll.get("partisan") if poll.get("partisan") in ("DEM", "REP") else None
            provenance = {"source_id": str(poll["pollId"]) if poll.get("pollId") else None, "source_posted": poll.get("createdAt") or None}
            category = str(poll.get("type") or "")
            # Population variants are not independent surveys. Prefer LV for
            # elections and adults for presidential approval, retaining one.
            approval = poll.get("type") == "approval"
            order = {"a": 0, "rv": 1, "lv": 2} if approval else {"lv": 0, "rv": 1, "a": 2}
            questions = sorted(poll.get("questions", []), key=lambda q: order.get(str(q.get("population", "")).lower(), 3))
            for q in questions:
                if q.get("subpopulation") or q.get("tracking") not in (None, "", False, "FALSE"):
                    continue
                sample = q.get("sampleSize")
                if sample not in (None, ""):
                    if isinstance(sample, bool) or int(sample) <= 0:
                        raise ValueError("invalid sample size")
                    sample = int(sample)
                else:
                    sample = None
                population = str(q.get("population") or "").upper() or None
                if population not in (None, "LV", "RV", "A"):
                    continue
                if approval:
                    if poll.get("state") != "US" or end.year != 2026:
                        continue
                    answers = [a for a in q.get("answers", []) if a.get("politician") == "Donald Trump"]
                    if len(answers) != 1:
                        continue
                    a = answers[0]
                    responses = {"Approve": fraction(a["yes"]), "Disapprove": fraction(a["no"])}
                    if a.get("alternateAnswers") is not None:
                        responses["Not sure"] = fraction(a["alternateAnswers"])
                    yield Question("topic", "PRESIDENTIAL_APPROVAL", pollster, end, sample, population, url, responses, **provenance, context=f"{category}:{q.get('questionId')}", content_hash=row_hash(q))
                    continue
                if str(poll.get("cycle")) != "2026":
                    continue
                if poll.get("state") == "US" and poll.get("officeType") == "U.S. House" and q.get("stage") == "general":
                    responses = defaultdict(float)
                    for a in q.get("answers", []):
                        responses[a["party"] if a.get("party") in ("DEM", "REP") else "OTHER"] += fraction(a["pct"])
                    if {"DEM", "REP"} <= responses.keys():
                        yield Question("generic", "US", pollster, end, sample, population, url, dict(responses), house_party=house_party, **provenance, context=f"{category}:{q.get('questionId')}", content_hash=row_hash(q))
                    continue
                race, reason = match_race(poll, q, race_index.get((poll.get("state"), field_date(poll.get("electionDate"))), []), abbr_by_fips)
                if race is None:
                    rejected["unmatched_race_or_candidate"] += 1
                    detail[reason] += 1
                    continue
                if end > race.election_date:
                    rejected["fieldwork_after_election"] += 1
                    continue
                names = {norm(c.name): c for c in race.candidates if not c.withdrawn}
                responses = {}
                rcv_final = False
                flags = {str(a.get("rankedChoiceFinal", "")).upper() == "TRUE" for a in q.get("answers", []) if norm(a.get("candidateName")) in names}
                if len(flags) > 1:
                    rejected["mixed_rcv_rounds"] += 1
                    continue
                for a in q.get("answers", []):
                    key = norm(a.get("candidateName"))
                    if race.office.type == OfficeType.BALLOT_MEASURE:
                        key = "yes" if key in ("yes", "for", "support") else "no" if key in ("no", "against", "oppose") else key
                    if key in names:
                        responses[str(names[key].id)] = fraction(a["pct"])
                    rcv_final |= str(a.get("rankedChoiceFinal", "")).upper() == "TRUE"
                if len(responses) >= 2:
                    stage = "FINAL_ROUND" if rcv_final else "FIRST_CHOICE" if race.is_rcv else None
                    yield Question("race", race.id, pollster, end, sample, population, url, responses, stage, house_party, **provenance, context=f"{category}:{q.get('questionId')}", content_hash=row_hash(q))
        except (ValueError, TypeError, KeyError, AttributeError):
            rejected["invalid_source_row"] += 1


IMPORT_MODELS = {"race": (Poll, PollResponse, "race_id", "candidate_id"), "generic": (GenericBallotPoll, GenericBallotResponse, None, "party"),
                 "topic": (TopicPoll, TopicPollResponse, "topic", "label")}


def _load_stored(db, wanted, stored, owner):
    """Fills `stored[(kind, target)]` for every wanted key not yet cached, in one batched query per model with the responses eager-loaded (the importer used to issue one query per race and one
    per poll's responses). `owner` maps a stored record to its poll id, for provenance."""
    missing: dict[str, set] = defaultdict(set)
    for kind, target in wanted:
        if (kind, target) not in stored:
            missing[kind].add(target)
            stored[(kind, target)] = []
    for kind, targets in missing.items():
        model, _response_model, target_field, key_field = IMPORT_MODELS[kind]
        targets = sorted(targets, key=str)
        for start in range(0, len(targets), 500):
            chunk = targets[start:start + 500]
            query = db.query(model).options(selectinload(model.responses))
            if target_field:
                query = query.filter(getattr(model, target_field).in_(chunk))
            for p in query.all():
                values = {str(getattr(r, key_field)): r.pct for r in p.responses}
                record = identity.SurveyRecord(p.pollster, p.field_end_date, p.sample_size, values, p.population, getattr(p, "rcv_stage", None))
                target = getattr(p, target_field) if target_field else "US"
                if (kind, target) in stored:
                    stored[(kind, target)].append(record)
                    owner[id(record)] = p.id


def _differs(new, old) -> bool:
    # Only the SAME question: an identical set of answers. A poll's two- and three-way matchups share candidates but are different questions, and must never read as a correction.
    return len(new) >= 2 and set(new) == set(old) and any(abs(new[k] - old[k]) > CORRECTION_TOLERANCE for k in new)


def _touch_provenance(db, q, poll_id, prov, now, counts):
    """Records (or refreshes) where a poll came from. A source record that comes back with different content is counted as revised; nothing about the poll itself changes here."""
    if not q.source_id:
        return
    key = (q.source_id, q.context or "")
    row = prov.get(key)
    if row is None:
        row = PollSourceRecord(provider="pollresults", source_id=q.source_id, context=q.context or "", poll_kind=q.kind, poll_id=poll_id, content_hash=q.content_hash or "",
                               source_posted=q.source_posted, revisions=0, first_seen_at=now, last_seen_at=now)
        db.add(row)
        prov[key] = row
        return
    if q.content_hash and row.content_hash != q.content_hash:
        row.content_hash = q.content_hash
        row.revisions += 1
        counts["source_revised"] += 1
    if poll_id is not None and row.poll_id is None:
        row.poll_id = poll_id
    row.last_seen_at = now


def import_questions(db, questions, dry_run=False, stored=None, owner=None):
    """Imports the questions that are new surveys. `stored`/`owner` are the caches of what is already stored; pass the same two dicts across calls so each race's polls are read once per run."""
    counts = Counter()
    stored = {} if stored is None else stored
    owner = {} if owner is None else owner
    aliases = wiki._reviewed_alias_of()
    pending_review = []
    questions = list(questions)
    _load_stored(db, {(q.kind, q.target) for q in questions}, stored, owner)
    prov = {}
    if any(q.source_id for q in questions) and inspect(db.connection()).has_table(PollSourceRecord.__tablename__):
        prov = {(r.source_id, r.context): r for r in db.query(PollSourceRecord).filter(PollSourceRecord.provider == "pollresults")}
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for q in questions:
        if len(q.responses) < 2 or not all(math.isfinite(x) and 0 <= x <= 1 for x in q.responses.values()) or sum(q.responses.values()) > 1.05:
            counts["rejected_question"] += 1
            continue
        model, response_model, target_field, key_field = IMPORT_MODELS[q.kind]
        key = (q.kind, q.target)
        record = identity.SurveyRecord(q.pollster, q.end, q.sample, q.responses, q.population, q.stage)
        verdict, match = identity.decide(record, stored[key], alias_of=aliases)
        if verdict == identity.SAME:
            counts["duplicate"] += 1
            if not dry_run:
                _touch_provenance(db, q, owner.get(id(match)), prov, now, counts)
            # Same survey, different numbers: a possible CORRECTION. It is never applied or counted as another survey -- it waits for review with both sets of numbers.
            if match is not None and (match.population or None) == (record.population or None) and _differs(record.responses, match.responses or {}):
                item = identity.review_item(f"{q.kind}:{q.target}", record, match, q.url)
                pending_review.append({**item, "id": item["id"] + "|correction", "kind": "possible_correction", "stored_responses": dict(match.responses), "new_responses": dict(record.responses)})
                counts["correction_review"] += 1
            continue
        if verdict == identity.UNCERTAIN:
            pending_review.append(identity.review_item(f"{q.kind}:{q.target}", record, match, q.url))
            counts["review"] += 1
            continue
        stored[key].append(record)
        counts["inserted"] += 1
        counts[f"inserted_{q.kind}"] += 1
        if dry_run:
            continue
        fields = {"pollster": q.pollster, "field_end_date": q.end, "sample_size": q.sample, "population": q.population, "source_url": q.url}
        if target_field:
            fields[target_field] = q.target
        if q.kind == "race":
            fields["rcv_stage"] = q.stage
        if q.kind in ("race", "generic"):
            fields["house_effect_party"] = q.house_party
        poll = model(**fields)
        db.add(poll)
        db.flush()
        owner[id(record)] = poll.id
        _touch_provenance(db, q, poll.id, prov, now, counts)
        for response, pct in q.responses.items():
            db.add(response_model(poll_id=poll.id, **{key_field: int(response) if key_field == "candidate_id" else response}, pct=pct))
    if not dry_run:
        db.commit()
        polling_review_queue.add(pending_review)
    return dict(counts)


def yougov_questions(raw: bytes, url: str, today: date):
    reader = PdfReader(io.BytesIO(raw))
    if len(reader.pages) > 35:
        raise ValueError("expected YouGov toplines, not crosstabs")
    body = "\n".join(p.extract_text() or "" for p in reader.pages)
    if not body.splitlines() or norm(body.splitlines()[0]) != norm("The Economist/YouGov Poll"):
        raise ValueError("not the reviewed YouGov topline format")
    dates = re.search(r"Conducted\s+([^\n]+)", body)
    sample = re.search(r"Sample\s+([\d,]+)\s+U\.S\.\s+(Registered Voters|Adults)", body)
    if not dates or not sample:
        raise ValueError("YouGov release lacks fieldwork/sample metadata")
    end = wiki.parse_field_end_date(dates[1])
    if not end or end.year != 2026 or end > today:
        return
    population = "RV" if sample[2] == "Registered Voters" else "A"
    size = int(sample[1].replace(",", ""))
    blocks = re.split(r"(?m)^\d+\.\s+", body)
    for block in blocks[1:]:
        question = block.split("\n", 1)[0].casefold()
        topic = "RIGHT_DIRECTION" if "would you say things in this country today" in question else "MOST_IMPORTANT_ISSUE" if "which of these is the most important issue for you" in question else None
        if topic is None:
            continue
        responses = {}
        for line in block.splitlines():
            match = re.match(r"^(.+?)\s*(?:\.\s*){3,}(\d+(?:\.\d+)?)%\s*$", line)
            if match:
                label = match[1].strip()
                if topic == "RIGHT_DIRECTION":
                    label = {"Generally headed in the right direction": "Right direction", "Off on the wrong track": "Wrong track", "Not sure": "Not sure"}.get(label)
                    if label is None:
                        continue
                responses[label] = fraction(match[2])
        if len(responses) >= 2 and .9 <= sum(responses.values()) <= 1.05:
            yield Question("topic", topic, "Economist/YouGov", end, size, population, url, responses)


def collect_yougov(web, today):
    soup = BeautifulSoup(web.get(YOUGOV), "html.parser")
    links = [a["href"] for a in soup.select("a[href]") if "economist toplines" in a.get_text(" ", strip=True).lower() and "2026" in a.get_text()]
    questions = []
    for url in dict.fromkeys(links):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "d3nkl3psvxxpe9.cloudfront.net" or not parsed.path.endswith(".pdf"):
            continue
        questions.extend(yougov_questions(web.get(url), url, today))
        time.sleep(.25)
    return questions


def gallup_dsa_questions(raw, url, today):
    """Reviewed QN57A crosstab. Never give a subgroup the national sample N.

    The published column order is validated; changed layouts need review.
    Rounded percentages are retained, including a possible 101% total.
    """
    reader = PdfReader(io.BytesIO(raw))
    if len(reader.pages) > 40:
        raise ValueError("unexpected Gallup questionnaire length")
    first = reader.pages[0].extract_text() or ""
    dates = re.search(r"interviews conducted\s+([A-Za-z]+\s+\d+[\s\u2013\u2014-]*\d*,?\s+2026)", first, re.I)
    if "GALLUP NEWS SERVICE" not in first or not dates:
        raise ValueError("Gallup fieldwork metadata changed; review required")
    end = wiki.parse_field_end_date(dates[1])
    if not end or end.year != 2026 or end > today:
        return
    for page in reader.pages:
        text = page.extract_text() or ""
        if not re.search(r"QN57A:.*Democratic Socialists of America", text, re.S):
            continue
        if not re.search(r"Republican\s+Independent\s+Democrat", text):
            raise ValueError("Gallup subgroup columns changed; review required")
        rows = {}
        for label in ("Favorable", "Unfavorable", "HEARD OF, NO OPINION (VOL)", "NEVER HEARD OF (VOL)", "(Refuse)"):
            row = re.search(r"(?m)^" + re.escape(label) + r"\s+([^\n]+)", text)
            values = re.findall(r"(\d+)%", row[1]) if row else []
            if len(values) != 17:
                raise ValueError("Gallup response columns changed; review required")
            rows[label] = values
        for column, topic in ((12, "DSA_FAVORABILITY_IND"), (13, "DSA_FAVORABILITY_DEM")):
            responses = {"Favorable": fraction(rows["Favorable"][column]), "Unfavorable": fraction(rows["Unfavorable"][column]),
                         "Unsure": sum(fraction(rows[label][column]) for label in ("HEARD OF, NO OPINION (VOL)", "NEVER HEARD OF (VOL)", "(Refuse)"))}
            if not .95 <= sum(responses.values()) <= 1.05:
                raise ValueError("Gallup subgroup percentages do not sum near 100")
            yield Question("topic", topic, "Gallup", end, None, "A", url, responses)
        return
    raise ValueError("no reviewed DSA organization crosstab; review required")


def collect_gallup(web, today):
    urls = [GALLUP_DSA]
    index = BeautifulSoup(web.get("https://news.gallup.com/topic/politics.aspx"), "html.parser")
    for link in index.select("a[href]"):
        if re.search(r"\bDSA\b|socialists|party image|political movements", link.get_text(), re.I):
            urls.append(urljoin("https://news.gallup.com", link["href"]))
    questions = []
    for url in list(dict.fromkeys(urls))[:8]:
        if urlparse(url).hostname != "news.gallup.com":
            continue
        soup = BeautifulSoup(web.get(url), "html.parser")
        if "Democratic Socialists of America" not in soup.get_text():
            continue
        for a in soup.select("a[href]"):
            pdf = a["href"]
            if urlparse(pdf).hostname == "news.gallup.com" and re.search(r"\.pdf$", pdf, re.I) and re.search(r"DSA|MAGA", pdf, re.I):
                questions.extend(gallup_dsa_questions(web.get(pdf), pdf, today))
                time.sleep(.25)
    return questions


def navigate_release(db, raw, url, today, *, dry_run=False):
    """Only the publisher's reviewed weighted district-release format, never
    raw response maps or a district subsample of a statewide poll."""
    match = re.search(r"/interactives/([a-z]{2})/(hd|sd)-(\d+)-poll-[a-z]+-2026/", url)
    if not match:
        return []
    soup = BeautifulSoup(raw, "html.parser")
    metadata = {x.get_text(" ", strip=True).lower(): x.find_next_sibling().get_text(" ", strip=True) for x in soup.select("dt") if x.find_next_sibling()}
    election = wiki.parse_field_end_date(metadata.get("election date", ""))
    end = wiki.parse_field_end_date(metadata.get("field dates", ""))
    sample = re.fullmatch(r"([\d,]+) likely voters", metadata.get("sample", ""))
    if election != date(2026, 11, 3) or not end or end > min(today, election) or not sample or "weighted" not in soup.get_text().lower():
        raise ValueError("State Navigate release lacks verified election/fieldwork/weighted LV metadata")
    table = soup.find("table", attrs={"aria-label": re.compile(rf"^{match[2].upper()}-{match[3]} ballot with leaners$", re.I)})
    if table is None:
        raise ValueError("State Navigate release has no reviewed weighted topline table")
    choices = []
    for row in table.select("tbody tr"):
        cells = row.find_all(["td", "th"])
        name = re.fullmatch(r"(.+?)\s*\(([DRI])\)", cells[0].get_text(" ", strip=True)) if cells else None
        if name:
            choices.append((name[1], {"D": "DEM", "R": "REP", "I": "IND"}[name[2]], fraction(cells[-1].get_text(strip=True).strip("%"))))
    if len(choices) < 2 or sum(pct for _, _, pct in choices) > 1.05:
        raise ValueError("weighted district release has fewer than two verified candidates")
    state = db.query(State).filter(State.abbr == match[1].upper()).one_or_none()
    if state is None:
        raise ValueError("unknown state in district release")
    kind = OfficeType.STATE_LEG_LOWER if match[2] == "hd" else OfficeType.STATE_LEG_UPPER
    compatible = {kind, OfficeType.STATE_HOUSE} if kind == OfficeType.STATE_LEG_LOWER else {kind}
    offices = [o for o in db.query(Office).filter(Office.state_fips == state.fips, Office.type.in_(compatible)).all() if district_key(o.district) == district_key(match[3])]
    if len(offices) > 1:
        raise ValueError("ambiguous district offices")
    if dry_run and not offices:
        return []  # a dry run must not create a race or candidate
    office = offices[0] if offices else Office(state_fips=state.fips, type=kind, district=match[3].zfill(3),
        title=f"State {'House' if match[2]=='hd' else 'Senate'} District {match[3]}", election_background_url=url,
        election_background="Named candidates and election date verified against State Navigate's published district poll. This is not a certified full ballot roster.")
    if not offices:
        db.add(office)
        db.flush()
    race = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL, Race.election_date == election, Race.is_runoff.is_(False)).one_or_none()
    if race is None:
        if dry_run:
            return []
        race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=election, status=RaceStatus.UPCOMING)
        db.add(race)
        db.flush()
    responses = {}
    for name, party, pct in choices:
        matches = [c for c in race.candidates if norm(c.name) == norm(name)]
        if len(matches) > 1:
            raise ValueError("ambiguous district candidate")
        candidate = matches[0] if matches else None
        if candidate is None:
            if dry_run:
                return []
            candidate = Candidate(race_id=race.id, name=name, party=party)
            db.add(candidate)
            db.flush()
        elif candidate.party != party or candidate.withdrawn:
            raise ValueError("candidate release conflicts with current roster; review required")
        responses[str(candidate.id)] = pct
    return [Question("race", race.id, "State Navigate", end, int(sample[1].replace(",", "")), "LV", url, responses)]


def collect_navigate(db, web, today, dry_run=False):
    home = BeautifulSoup(web.get("https://statenavigate.org/"), "html.parser")
    urls = {a["href"] for a in home.select("a[href]") if re.search(r"^https://projects\.statenavigate\.com/interactives/[a-z]{2}/(?:hd|sd)-\d+-poll-[a-z]+-2026/$", a["href"])}
    questions = []
    for url in sorted(urls):
        questions.extend(navigate_release(db, web.get(url), url, today, dry_run=dry_run))
        time.sleep(.3)
    return questions


def page_title(race, state):
    kind = race.office.type
    if kind == OfficeType.BALLOT_MEASURE:
        label = race.office.district or ""
        return f"2026 {state} {label}" if re.search(r"\d", label) and "not yet" not in label.lower() else None
    if kind in LEG_TYPES:
        if state == "Nebraska":
            return "2026 Nebraska Legislature election"
        if kind == OfficeType.STATE_LEG_UPPER:
            return f"2026 {state} Senate election"
        chamber = "State Assembly" if state in ("California", "Nevada", "New York", "Wisconsin", "New Jersey") else "House of Delegates" if state in ("Maryland", "Virginia", "West Virginia") else "House of Representatives"
        return f"2026 {state} {chamber} election"
    suffix = {OfficeType.ATTORNEY_GENERAL: "Attorney General", OfficeType.SECRETARY_OF_STATE: "Secretary of State", OfficeType.LIEUTENANT_GOVERNOR: "lieutenant gubernatorial"}.get(kind)
    return f"2026 {state} {suffix} election" if suffix else None


def wiki_questions(body, races, today, rejected):
    refs, outline = wiki.build_ref_map(body), wiki._heading_outline(body)
    for heading in outline:
        if norm(heading["title"]) not in ("polling", "opinionpolling"):
            continue
        parents = [h["title"] for h in outline if h["start"] < heading["start"] < h["end"] and h["depth"] < heading["depth"]]
        if any(re.search(r"hypothetical|aggregate|primary|withdrawn", p, re.I) for p in parents):
            continue
        district = next((re.search(r"\bDistrict\s+(\d+[A-Za-z]?)\b", p, re.I)[1] for p in reversed(parents) if re.search(r"\bDistrict\s+(\d+[A-Za-z]?)\b", p, re.I)), None)
        options = [r for r in races if r.election_type == ElectionType.GENERAL and (r.office.type not in LEG_TYPES or district and district_key(r.office.district) == district_key(district))]
        for table in wiki.split_wikitables(body[heading["start"]:heading["end"]]):
            headers, rows = wiki.parse_table_rows(table)
            date_i = next((i for i, h in enumerate(headers) if "date" in h.lower()), None)
            sample_i = next((i for i, h in enumerate(headers) if "sample" in h.lower()), None)
            if date_i is None or sample_i is None:
                continue
            for race in options:
                candidates = {norm(c.name): c for c in race.candidates if not c.withdrawn}
                columns = {}
                for i, header in enumerate(headers):
                    key = norm(re.sub(r"\s*\([DRI]\)\s*$", "", header))
                    if race.office.type == OfficeType.BALLOT_MEASURE:
                        key = "yes" if key in ("support", "for", "yes") else "no" if key in ("oppose", "against", "no") else key
                    if key in candidates:
                        columns[i] = candidates[key]
                if len(columns) < 2:
                    continue
                for row in rows:
                    if len(row) <= max(date_i, sample_i, *columns):
                        continue
                    end = wiki.parse_field_end_date(row[date_i])
                    url = wiki.extract_row_source_url(row[0], refs)
                    pollster, house_party = wiki.house_effect_from_pollster(wiki.clean_cell(row[0]))
                    if not end or not date(2025, 1, 1) <= end <= min(today, race.election_date) or not url or not pollster or re.search(r"average|aggregate", pollster, re.I):
                        continue
                    values = {str(c.id): wiki.parse_pct(row[i]) for i, c in columns.items()}
                    if any(v is None for v in values.values()):
                        continue
                    sample, population = wiki.parse_sample(row[sample_i])
                    yield Question("race", race.id, pollster, end, sample, population, source_url(url), values, "FIRST_CHOICE" if race.is_rcv else None, house_party)


def coverage(db):
    result = {}
    for kind in (OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR, OfficeType.ATTORNEY_GENERAL, OfficeType.SECRETARY_OF_STATE, OfficeType.LIEUTENANT_GOVERNOR, OfficeType.BALLOT_MEASURE, *sorted(LEG_TYPES, key=lambda x: x.value)):
        races = db.query(Race.id).join(Race.office).filter(Race.election_date.between(date(2026, 1, 1), date(2026, 12, 31)), Race.office.has(type=kind)).all()
        ids = [r[0] for r in races]
        polled = db.query(Poll.race_id).filter(Poll.race_id.in_(ids)).distinct().count() if ids else 0
        result[kind.value] = {"races": len(ids), "races_with_polls": polled}
    return result


def upcoming_coverage(db, today):
    """Stored UPCOMING GENERAL contests from today to the end of 2026 -- primaries and past elections are not mixed in -- by office type, with how many have any poll and how many have fieldwork in
    the last seven days, plus every one with no public poll found (a statement about what was found, never a poll assigned to it)."""
    recent_from = date.fromordinal(today.toordinal() - 7)
    races = db.query(Race).options(joinedload(Race.office)).filter(Race.election_type == ElectionType.GENERAL, Race.election_date.between(today, date(2026, 12, 31))).all()
    newest = dict(db.query(Poll.race_id, func.max(Poll.field_end_date)).filter(Poll.race_id.in_([r.id for r in races])).group_by(Poll.race_id).all()) if races else {}
    by_kind, unpolled = {}, []
    abbr = {s.fips: s.abbr for s in db.query(State).all()}
    for race in races:
        row = by_kind.setdefault(race.office.type.value, {"contests": 0, "with_any_poll": 0, "with_recent_fieldwork": 0})
        row["contests"] += 1
        if race.id in newest:
            row["with_any_poll"] += 1
            row["with_recent_fieldwork"] += int(newest[race.id] >= recent_from)
        else:
            unpolled.append({"raceId": race.id, "office": race.office.type.value, "state": abbr.get(race.office.state_fips), "district": race.office.district, "title": race.office.title})
    unpolled.sort(key=lambda r: (r["office"], r["state"] or "", str(r["district"] or ""), r["raceId"]))
    return by_kind, unpolled


def _load_checkpoints():
    try:
        data = json.loads(CHECKPOINTS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def parse_ts(value):
    try:
        parsed = datetime.fromisoformat(value) if value else None
    except ValueError:
        return None
    return parsed if parsed is None or parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _health(status, now, *, error=None, newest_field=None, **counts):
    """One source's own record of this run (the scheduler adds its failure streak and last success), so an overall 'ok' never hides a source that is failing or silent."""
    return {"status": status, "last_attempt_at": now, "error": error, "newest_field_date": newest_field.isoformat() if newest_field else None,
            **{k: v for k, v in counts.items() if isinstance(v, (int, float))}}


def main(*, dry_run=False, from_cache=False, sections=("api", "yougov", "gallup", "navigate", "wikipedia"), session_factory=SessionLocal, web=None, full=True):
    """One collection pass. `full=True` (the default, and the command line) walks every PollResults category completely and runs the supplementary Wikipedia crawl. `full=None` is the scheduler's
    routine six-hourly pass: it reads each category from the feed head up to the already-known overlap, and promotes itself to a full pass when none ran in the last 23 hours. Checkpoints advance
    only after the records were committed. An exception after some polls were committed carries `partial_inserted`, so the scheduler can still announce them."""
    web = web or Web()
    now_utc = datetime.now(timezone.utc)
    report = {"checkedAt": now_utc.isoformat(), "sources": {}, "sourceHealth": {}, "inserted": 0, "corrections": 0, "errors": [], "rejected": {}, "dryRun": dry_run}
    try:
        return _collect(report, now_utc, dry_run, from_cache, sections, session_factory, web, full)
    except Exception as exc:
        exc.partial_inserted = report["inserted"]
        raise


def _collect(report, now_utc, dry_run, from_cache, sections, session_factory, web, full):
    today = datetime.now(ZoneInfo("America/New_York")).date()
    stamp = now_utc.isoformat()
    checkpoints = _load_checkpoints()
    last_full = parse_ts(checkpoints.get("lastFullAt"))
    if full is None:
        full = from_cache or last_full is None or (now_utc - last_full).total_seconds() >= FULL_PASS_EVERY
        report["automaticPass"] = True
    report["fullPass"] = bool(full)
    rejected, detail = Counter(), Counter()
    stored, owner = {}, {}
    with session_factory() as db:
        if not dry_run:
            PollSourceRecord.__table__.create(db.get_bind(), checkfirst=True)       # additive provenance sidecar; init_db creates it too
        # This is the collector's private session. Source-level commits must
        # not expire thousands of preloaded races/candidates and force their
        # individual reloads on every subsequent source.
        db.expire_on_commit = False
        states = db.query(State).all()
        abbr = {s.fips: s.abbr for s in states}
        names = {s.fips: s.name for s in states}
        races = db.query(Race).options(joinedload(Race.office), joinedload(Race.candidates)).filter(Race.election_date.between(date(2026, 1, 1), date(2026, 12, 31))).all()

        def accept(label, questions):
            questions = list(questions)
            stats = import_questions(db, questions, dry_run, stored, owner)
            report["sources"][label] = {"status": "ok", **stats}
            report["inserted"] += stats.get("inserted", 0)
            report["corrections"] += stats.get("correction_review", 0)
            newest = max((q.end for q in questions), default=None)
            report["sourceHealth"][label] = _health("ok", stamp, newest_field=newest, **stats)
            logger.info("U.S. polling source %s: %s", label, stats)

        def failed(label, exc):
            db.rollback()
            report["errors"].append({"source": label, "error": str(exc)[:300]})
            report["sourceHealth"][label] = _health("failed", stamp, error=str(exc)[:300])

        if "api" in sections:
            api_state = checkpoints.setdefault("api", {})
            for kind in KINDS:
                label = f"pollresults:{kind}"
                try:
                    seen = api_state.setdefault(kind, {}).setdefault("seen", {})
                    if from_cache:
                        rows = json.loads((REVIEW / f"{kind}_all.json").read_text(encoding="utf-8"))
                    else:
                        rows = web.api(kind) if full else web.api(kind, dict(seen))
                    unseen = [r for r in rows if seen.get(str(r.get("pollId"))) != row_hash(r)]
                    report.setdefault("apiRecords", {})[kind] = {"read": len(rows), "new_or_changed": len(unseen), "complete": bool(full)}
                    accept(label, api_questions(rows if full else unseen, races, abbr, today, rejected, detail))
                    if not dry_run:                                   # the checkpoint moves only after the records were committed
                        for r in rows:
                            seen[str(r.get("pollId"))] = row_hash(r)
                        api_state[kind]["lastCheckAt"] = stamp
                        if full:
                            api_state[kind]["lastFullAt"] = stamp
                except Exception as exc:
                    failed(label, exc)
        if "yougov" in sections:
            try:
                questions = list(yougov_questions((REVIEW / "yougov_oct26.pdf").read_bytes(), "https://d3nkl3psvxxpe9.cloudfront.net/documents/econtoplines_cBbOP9t.pdf", today)) if from_cache else collect_yougov(web, today)
                accept("yougov", questions)
            except Exception as exc:
                failed("yougov", exc)
        if "navigate" in sections:
            try:
                accept("state_navigate", collect_navigate(db, web, today, dry_run))
            except Exception as exc:
                failed("state_navigate", exc)
        if "gallup" in sections:
            try:
                questions = list(gallup_dsa_questions((REVIEW / "gallup_dsa_oct13.pdf").read_bytes(), "https://news.gallup.com/file/poll/715526/2026_10_13_Party-DSA-MAGA%20Topline%20and%20Tabs.pdf", today)) if from_cache else collect_gallup(web, today)
                accept("gallup_dsa", questions)
            except Exception as exc:
                failed("gallup_dsa", exc)
        if "wikipedia" in sections and not full:
            report["wikipediaSkipped"] = "runs with the daily complete pass; the 30-minute Wikipedia lane covers Senate, House and governor races in between"
        if "wikipedia" in sections and full:
            pages = defaultdict(list)
            for race in races:
                if len([c for c in race.candidates if not c.withdrawn]) < 2 or race.election_type != ElectionType.GENERAL:
                    continue
                title = page_title(race, names.get(race.office.state_fips, ""))
                if title:
                    pages[title].append(race)
            try:
                prior_offset = int(json.loads(REPORT.read_text(encoding="utf-8")).get("wikipediaNextOffset", 0))
            except (OSError, ValueError, TypeError):
                prior_offset = 0
            items = list(pages.items())
            offset = prior_offset % len(items) if items else 0
            items = items[offset:] + items[:offset]
            started = time.monotonic()
            visited = 0
            for page_index, (title, page_races) in enumerate(items):
                # This is a supplementary daily source, not an unlimited crawl.
                # Rotate through pages so a large chamber corpus stays bounded
                # without starving the later states indefinitely.
                if page_index >= WIKI_PAGE_LIMIT or time.monotonic() - started > WIKI_BUDGET_SECONDS:
                    report["wikipediaDeferredPages"] = len(pages) - page_index
                    break
                visited += 1
                try:
                    url = "https://en.wikipedia.org/w/index.php?" + urlencode({"title": title, "action": "raw"})
                    body = web.get(url).decode("utf-8")
                    accept(title, wiki_questions(body, page_races, today, rejected))
                except Exception as exc:
                    db.rollback()
                    if isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code == 404:
                        report["sources"][title] = {"status": "not_available", "reason": "no_article_at_expected_title"}
                        time.sleep(1)
                        continue
                    report["errors"].append({"source": title, "error": str(exc)[:220]})
                    if isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code in (403, 429, 503):
                        report["wikipediaDeferredPages"] = len(pages) - sum(t in report["sources"] for t in pages) - 1
                        break  # host-wide access/rate failure: no repeated requests to the same blocked host
                time.sleep(1)
            report["wikipediaVisitedPages"] = visited
            report["wikipediaNextOffset"] = (offset + visited) % len(items) if items else 0
            report["sourceHealth"]["wikipedia:supplement"] = _health("failed" if (report["errors"] and not visited) else "ok", stamp, visited=visited)
        report["coverage"] = coverage(db)
        report["coverageUpcomingGeneral"], report["unpolledUpcoming"] = upcoming_coverage(db, today)
        report["rejected"] = dict(rejected)
        report["rejectedDetail"] = dict(detail)
        report["dsaNote"] = "DSA subgroup polls require an explicit Democratic Socialists of America question and an independent-voter crosstab; generic socialism favorability is never substituted. Existing sourced DSA series are retained."
    if not dry_run:
        if "api" in sections:
            if full:
                checkpoints["lastFullAt"] = stamp
            atomic_write_json(CHECKPOINTS, checkpoints)
        atomic_write_json(REPORT, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--from-cache", action="store_true", help="replay the locally reviewed source snapshots")
    parser.add_argument("--sections", nargs="+", choices=("api", "yougov", "gallup", "navigate", "wikipedia"), default=("api", "yougov", "gallup", "navigate", "wikipedia"))
    args = parser.parse_args()
    print(json.dumps(main(dry_run=args.dry_run, from_cache=args.from_cache, sections=tuple(args.sections)), indent=2, default=str))
