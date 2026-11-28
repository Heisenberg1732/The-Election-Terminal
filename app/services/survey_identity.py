"""One survey, counted once: the shared identity rule for importing polls (improvements.txt, "WORLDWIDE POLL COLLECTION AND REPORTING REFORM", stage 2).

The old Wikipedia importer treated ANY poll ending on the same date as one already stored for the race as "already covered", so a genuinely separate poll by another firm that finished the same
day was silently discarded. The rule here keeps two firms' polls apart and still keeps one poll from being counted twice:

  * the same pollster (after normalising punctuation, case and accents) with the same fieldwork end date is the SAME survey -- a duplicate, whatever else differs (its likely-voter and
    registered-voter rows are variants of one survey, not independent respondents);
  * a different pollster label that only might be the same organisation or the same fieldwork (one label contains the other, or the numbers agree) is UNCERTAIN: it is not inserted and it is
    not discarded silently -- it goes to the review queue with its evidence, because merging or deleting on a guess would either double-count a survey or lose a real one;
  * anything else is a NEW survey, even when its end date equals another firm's.

Pure functions; nothing here reads a file or a database. An alias reviewed by a person (ingestion/pollster_aliases.json) is applied by the caller through `alias_of`.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Callable, Iterable, Mapping, Sequence

SAME, UNCERTAIN, NEW = "same", "uncertain", "new"
MIN_RELATED_LENGTH = 5          # a shared name this short ("poll", "gps") proves nothing


def normalize_label(label: str) -> str:
    """A pollster label reduced to lowercase letters and digits, accents folded ("Ipsos / Reuters" and "ipsos-reuters" agree)."""
    folded = unicodedata.normalize("NFKD", label or "")
    return "".join(ch.lower() for ch in folded if ch.isalnum() and not unicodedata.combining(ch))


@dataclass(frozen=True)
class SurveyRecord:
    """What identifies a survey in one place: who, when the fieldwork ended, and (for evidence) its sample size and toplines."""
    pollster: str
    field_end: date
    sample_size: int | None = None
    responses: Mapping[str, float] | None = None       # candidate/party key -> share, in the SAME unit for both sides being compared
    population: str | None = None
    scenario: str | None = None                        # round / matchup / RCV stage: a different scenario is a different question, never a duplicate


def _toplines_agree(a: Mapping[str, float] | None, b: Mapping[str, float] | None) -> bool:
    if not a or not b:
        return False
    shared = [k for k in a if k in b]
    return len(shared) >= 2 and all(abs(a[k] - b[k]) < 1e-9 for k in shared)


def classify(new: SurveyRecord, existing: SurveyRecord, *, alias_of: Callable[[str], str] | None = None) -> str:
    """SAME, UNCERTAIN or NEW for one candidate row against one stored survey. `alias_of` maps a label to its reviewed canonical label (None: no reviewed aliases)."""
    if new.field_end != existing.field_end:
        return NEW
    if (new.scenario or None) != (existing.scenario or None):
        return NEW
    canonical = alias_of or (lambda label: label)
    a, b = normalize_label(canonical(new.pollster)), normalize_label(canonical(existing.pollster))
    if a and a == b:
        return SAME
    related = min(len(a), len(b)) >= MIN_RELATED_LENGTH and (a in b or b in a)
    same_fieldwork = (new.sample_size is not None and new.sample_size == existing.sample_size) or _toplines_agree(new.responses, existing.responses)
    if related or (same_fieldwork and _toplines_agree(new.responses, existing.responses)):
        return UNCERTAIN
    return NEW


def decide(new: SurveyRecord, stored: Iterable[SurveyRecord], *, alias_of: Callable[[str], str] | None = None) -> tuple[str, SurveyRecord | None]:
    """The importer's verdict for a new row against everything stored for the race: ("same", match) | ("uncertain", match) | ("new", None). A same-survey match outranks an uncertain one."""
    uncertain: SurveyRecord | None = None
    for record in stored:
        verdict = classify(new, record, alias_of=alias_of)
        if verdict == SAME:
            return SAME, record
        if verdict == UNCERTAIN and uncertain is None:
            uncertain = record
    return (UNCERTAIN, uncertain) if uncertain is not None else (NEW, None)


def review_item(race_label: str, new: SurveyRecord, match: SurveyRecord, source_url: str | None) -> dict:
    """The evidence a reviewer needs for an uncertain match: both labels, the shared date and what agreed."""
    return {
        "id": f"{race_label}|{new.field_end.isoformat()}|{normalize_label(new.pollster)}|{normalize_label(match.pollster)}",
        "race": race_label,
        "field_end": new.field_end.isoformat(),
        "new_pollster": new.pollster,
        "stored_pollster": match.pollster,
        "new_sample_size": new.sample_size,
        "stored_sample_size": match.sample_size,
        "toplines_agree": _toplines_agree(new.responses, match.responses),
        "source_url": source_url,
    }


def aliases_from_rules(organizations: Sequence[Mapping]) -> Callable[[str], str]:
    """Builds `alias_of` from the reviewed organizations list of ingestion/pollster_aliases.json ({"name": ..., "aliases": [...]}); a label with no reviewed entry maps to itself."""
    table: dict[str, str] = {}
    for org in organizations:
        name = org.get("name")
        if not name:
            continue
        table[normalize_label(name)] = name
        for alias in org.get("aliases", []):
            label = alias.get("label") if isinstance(alias, Mapping) else alias        # an alias is a reviewed entry ({"label": ..., evidence}) or, in older files, a bare label
            if label:
                table[normalize_label(label)] = name
    return lambda label: table.get(normalize_label(label), label)
