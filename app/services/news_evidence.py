"""News evidence for calls: counted votes, explicit calls, characterisations and retractions from free public sources -- as EVIDENCE, never as a winner by itself.

What this module does and does not do:
  * It defines distinct evidence kinds (a published count, an explicit editorial call, a characterisation such as "leading", a retraction), keeps who said it (publisher, the desk or
    wire behind it, URL, source time, retrieval time) and classifies free text conservatively in Portuguese, Hebrew and English. A candidate claiming victory, an exit poll, a forecast,
    a "leading" headline or an old election's article is NOT a call. Ambiguous text is UNKNOWN and never turns into agreement.
  * It compares counted votes with counted votes (never our projected totals with a partial count), at a comparable scope and time, and reports AGREE / DISAGREE / NOT_CALLED / STALE /
    UNAVAILABLE / AMBIGUOUS explicitly. Unavailable is not agreement and not-called is not a contradiction.
  * Two outlets that reprint one wire are ONE lineage; agreement among mirrors is a delivery check, not independent confirmation.
  * It performs NO network access. The adapter registry below lists the publishers worth researching and records that none has a verified free public feed yet -- an unverified
    publisher is a visible coverage gap, not a data source. Until an adapter has a captured fixture and a verified schema it supplies nothing.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, Sequence

COUNT, CALL, CHARACTERIZATION, RETRACTION = "COUNT", "CALL", "CHARACTERIZATION", "RETRACTION"
AGREE, DISAGREE, NOT_CALLED, STALE, UNAVAILABLE, AMBIGUOUS = "AGREE", "DISAGREE", "NOT_CALLED", "STALE", "UNAVAILABLE", "AMBIGUOUS"
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Evidence:
    kind: str
    publisher: str
    desk: str                              # the original calling desk / vote supplier ("TSE" re-published by a site is the TSE lineage, not the site's own desk)
    lineage: str                           # evidence from one lineage is one confirmation however many pages carry it
    url: str
    source_time: datetime | None           # when the publisher says it was true; None when it does not say (never replaced by the fetch time)
    retrieved_at: datetime
    contest: str                           # e.g. "bra:2026:r2:president"
    scope: str                             # "national", a state code, ...
    language: str = "pt"
    candidate: str | None = None           # the called/leading candidate or list id (our identity), when there is one
    votes: dict[str, int] | None = None    # COUNT: cumulative counted votes by candidate/list id
    text: str = ""


# ---- registry of publishers to research (NOT verified feeds) --------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PublisherEntry:
    publisher: str
    country: str
    status: str                            # "unverified" until a captured fixture and schema exist
    note: str


REGISTRY: tuple[PublisherEntry, ...] = (
    PublisherEntry("G1 (Globo)", "BRA", "unverified", "research target: public election-night pages; no verified free feed, schema or calling-desk lineage recorded"),
    PublisherEntry("Agência Brasil", "BRA", "unverified", "research target: republishes TSE counts; would be TSE lineage, not an independent desk"),
    PublisherEntry("Reuters (public pages)", "BRA", "unverified", "research target; no verified free structured feed"),
    PublisherEntry("Kan", "ISR", "unverified", "research target; no verified free feed"),
    PublisherEntry("N12 / Mako", "ISR", "unverified", "research target; no verified free feed"),
    PublisherEntry("Times of Israel", "ISR", "unverified", "research target; no verified free feed"),
)


def coverage_gaps(country: str) -> list[str]:
    """Publishers recorded for a country that have no verified adapter -- shown to operators as gaps, never silently dropped."""
    return [e.publisher for e in REGISTRY if e.country == country and e.status != "verified"]


# ---- conservative text classification -------------------------------------------------------------------------------------------------------------------------------
def _norm(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


_NEGATION = {
    "pt": r"(?:\bnao\b|ainda nao|sem\b|cedo demais|\bnenhum\b)",
    "en": r"(?:\bnot\b|\bno\b|too early|too close|yet to|has not|hasn't|\bwithout\b|\bunable\b)",
    "he": r"(?:לא|עדיין לא|מוקדם מדי)",
}
_CALL_PATTERNS = {
    "pt": [r"(?:e|foi|esta|sera) (?:re)?eleit[oa]\b", r"vence (?:a )?(?:eleicao|segundo turno|presidencia)", r"venceu (?:a )?(?:eleicao|segundo turno)", r"projecao[^.]{0,40}(?:vence|eleit[oa])"],
    "en": [r"\bwins (?:the )?(?:election|presidency|runoff|race)\b", r"\bprojected (?:winner|to win)\b", r"\bhas won\b", r"\bdeclared (?:the )?winner\b", r"\bre-?elected\b",
           r"\bwins (?:re-?election)\b"],
    "he": [r"ניצחה? בבחירות", r"הוכרזה? כמנצח", r"הפכה? לרשימה הגדולה"],
}
_CLAIM_PATTERNS = {
    "pt": [r"declara(?:r|ou)? vitoria", r"discurso de vitoria", r"comemora"],
    "en": [r"claims? victory", r"declares? victory", r"victory speech", r"celebrat"],
    "he": [r"הכריז על ניצחון", r"נאום ניצחון"],
}
_CHARACTERIZATION = {
    "pt": [r"\blidera\b", r"\bna frente\b", r"\bapuracao\b", r"disputa acirrada", r"\bcedo demais\b"],
    "en": [r"\bleads?\b", r"\bleading\b", r"\bahead\b", r"too early", r"too close", r"\bcounting\b"],
    "he": [r"מובילה?", r"מוקדם מדי"],
}
_NOT_A_CALL_TOPICS = {"pt": [r"pesquisa de boca de urna", r"pesquisa eleitoral", r"previsao", r"2022", r"2018"], "en": [r"exit poll", r"forecast", r"\bpoll\b", r"2022", r"2018", r"2024"],
                      "he": [r"סקר יציאה", r"תחזית", r"סקר"]}


def classify_text(text: str, language: str = "pt", years_expected: Sequence[str] = ("2026",)) -> str:
    """CALL only for an unambiguous explicit pattern with no negation in the same sentence and no exit-poll/forecast/old-election context; CHARACTERIZATION for leading / too early /
    counting language; UNKNOWN otherwise. A candidate claiming victory is CHARACTERIZATION at most (it is the candidate's claim, not the publisher's call)."""
    lang = language if language in _CALL_PATTERNS else "en"
    norm = _norm(text) if lang != "he" else text
    topics = _NOT_A_CALL_TOPICS[lang]
    old_year = any(re.search(p, norm) for p in topics if p.isdigit()) and not any(y in norm for y in years_expected)
    context_block = any(re.search(p, norm) for p in topics if not p.isdigit()) or old_year
    for sentence in re.split(r"(?<=[.!?])\s+", norm):
        if any(re.search(p, sentence) for p in _CLAIM_PATTERNS[lang]):
            return CHARACTERIZATION
        if any(re.search(p, sentence) for p in _CALL_PATTERNS[lang]):
            if re.search(_NEGATION[lang], sentence) or context_block:
                return CHARACTERIZATION if re.search(_NEGATION[lang], sentence) else UNKNOWN
            return CALL
    if any(re.search(p, norm) for p in _CHARACTERIZATION[lang]):
        return CHARACTERIZATION
    return UNKNOWN


# ---- counted-to-counted comparison ----------------------------------------------------------------------------------------------------------------------------------
def compare_counts(ours: dict[str, int], our_time: datetime, theirs: Evidence | None, *, max_age: timedelta = timedelta(minutes=10),
                   share_tolerance_pts: float = 0.5) -> tuple[str, dict]:
    """Our counted votes vs a publisher's counted votes. Both are cumulative and current at their own times; the comparison is of SHARES of the counted total over the candidates both
    list (shares absorb a lag in volume), plus the raw vote difference reported separately. `share_tolerance_pts` is a configurable, unvalidated default -- it must be set from observed
    source behaviour on fixtures, and is NOT an imported international threshold. Returns (state, details)."""
    if theirs is None or theirs.kind != COUNT or not theirs.votes:
        return UNAVAILABLE, {}
    if theirs.scope != "national" and theirs.scope not in ("br", "knesset"):
        return AMBIGUOUS, {"reason": f"scope {theirs.scope!r} is not the national count"}
    stamp = theirs.source_time or None
    if stamp is None:
        return AMBIGUOUS, {"reason": "the publisher gave no source time; the fetch time is not a substitute"}
    if our_time - stamp > max_age or stamp - our_time > max_age:
        return STALE, {"age_seconds": abs((our_time - stamp).total_seconds())}
    common = sorted(set(ours) & set(theirs.votes))
    if len(common) < 2:
        return AMBIGUOUS, {"reason": "fewer than two shared candidates"}
    our_total, their_total = sum(ours[k] for k in common), sum(theirs.votes[k] for k in common)
    if not our_total or not their_total:
        return AMBIGUOUS, {"reason": "an empty count"}
    worst = max(abs(100 * ours[k] / our_total - 100 * theirs.votes[k] / their_total) for k in common)
    details = {"max_share_difference_pts": round(worst, 3), "vote_differences": {k: ours[k] - theirs.votes[k] for k in common}}
    return (AGREE if worst <= share_tolerance_pts else DISAGREE), details


# ---- calls ----------------------------------------------------------------------------------------------------------------------------------------------------------
def latest_by_desk(items: Iterable[Evidence]) -> dict[str, Evidence]:
    """The most recent CALL/RETRACTION per calling desk (by lineage): a retraction after a call cancels it."""
    latest: dict[str, Evidence] = {}
    for e in sorted((x for x in items if x.kind in (CALL, RETRACTION)), key=lambda x: (x.source_time or x.retrieved_at)):
        latest[e.lineage] = e
    return latest


def summarize_calls(items: Sequence[Evidence], our_candidate: str | None, *, now: datetime, max_age: timedelta = timedelta(hours=6)) -> dict:
    """Per desk: AGREE / DISAGREE / NOT_CALLED / STALE / UNAVAILABLE / AMBIGUOUS about OUR candidate, and how many INDEPENDENT desks agree. Desks sharing a lineage count once.
    A fresh explicit call for someone else is a contradiction; a desk with only characterisations is NOT_CALLED; no evidence at all is UNAVAILABLE."""
    items = list(items)
    if not items:
        return {"state": UNAVAILABLE, "desks": {}, "agreeing_desks": 0, "contradicting_desks": 0}
    desks: dict[str, str] = {}
    for lineage in {e.lineage for e in items}:
        latest = latest_by_desk(e for e in items if e.lineage == lineage).get(lineage)
        if latest is None:
            desks[lineage] = NOT_CALLED
        elif latest.kind == RETRACTION:
            desks[lineage] = NOT_CALLED
        elif (latest.source_time or latest.retrieved_at) < now - max_age:
            desks[lineage] = STALE
        elif latest.candidate is None or our_candidate is None:
            desks[lineage] = AMBIGUOUS
        else:
            desks[lineage] = AGREE if latest.candidate == our_candidate else DISAGREE
    agree = sum(1 for s in desks.values() if s == AGREE)
    contradict = sum(1 for s in desks.values() if s == DISAGREE)
    state = DISAGREE if contradict else AGREE if agree else NOT_CALLED if all(s == NOT_CALLED for s in desks.values()) else STALE if any(s == STALE for s in desks.values()) else AMBIGUOUS
    return {"state": state, "desks": desks, "agreeing_desks": agree, "contradicting_desks": contradict}


def external_call_consensus(items: Sequence[Evidence], *, now: datetime, min_desks: int = 2, max_age: timedelta = timedelta(hours=6)) -> str | None:
    """The candidate/list that at least `min_desks` INDEPENDENT desks are currently calling, with no fresh contradicting call -- or None. This is the controlled FALLBACK path for a
    diagnosed local pipeline fault; it yields an attributed external call, never an official certification, and `min_desks` is configurable policy."""
    by_candidate: dict[str, int] = {}
    for lineage, e in latest_by_desk(items).items():
        if e.kind == CALL and e.candidate and (e.source_time or e.retrieved_at) >= now - max_age:
            by_candidate[e.candidate] = by_candidate.get(e.candidate, 0) + 1
    if len(by_candidate) != 1:
        return None                                                # nothing, or conflicting calls: no consensus
    candidate, desks = next(iter(by_candidate.items()))
    return candidate if desks >= min_desks else None
