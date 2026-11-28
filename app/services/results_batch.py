"""Normalized result batches, staging validation and source-authority rules for the 2026 all-states scrapers (improvements.txt 2026-10-22 plan, Stage B).

Nothing here talks to a network or the database and nothing changes how existing providers behave. A future state adapter parses an official payload into a
`NormalizedBatch`; `validate_batch` decides whether the batch may be persisted at all; `merge_authorities` picks, per contest/unit, which authority supplies each number; and
`choose_revision` decides between an older and a newer snapshot of the same number. The rules are the plan's Sections 7-8 written as code:

  * a batch from a test/mock/demo environment is rejected however plausible its numbers look (Minnesota's TEST RESULTS page is the cautionary example);
  * date, stage and environment must agree with what the registry says is being collected;
  * unknown is unknown: a missing vote total is None, never 0, and never inferred;
  * a statewide total and its county detail are different scopes and are never added together; overlapping authorities are never summed;
  * an older revision never replaces a newer one when ordering is known, a validated official DOWNWARD correction is accepted, and max(old, new) is never a policy.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable, Mapping

ENVIRONMENTS = ("live", "test", "unverified")
SCOPES = ("total", "subtotal")                       # "subtotal": one voting method's part of a total
STAGES = ("primary", "general", "runoff", "special")
UNIT_TYPES = ("statewide", "district", "county", "town", "ward", "precinct", "district_part", "alaska_district", "unallocated")
PERCENT_SCALES = ("percent", "fraction")             # documented by the source; never guessed

TEST_MARKER = re.compile(r"\b(test|testing|mock|demo|sample|training|dry[ -]?run|simulation)\b", re.IGNORECASE)
TEST_FLAG_KEYS = re.compile(r"^(is[_-]?test|test[_-]?(mode|results|data|election)|isdemo|demo|mock)$", re.IGNORECASE)


@dataclass(frozen=True)
class BatchRow:
    contest_id: str
    choice_id: str
    unit_type: str
    unit_id: str | None                              # source unit id as a STRING (leading zeros preserved); None for statewide/district totals
    votes: int | None                                # None = not published/unknown. 0 = an explicitly published zero.
    pct: float | None = None                         # in the batch's declared pct_scale, as published
    reporting: float | None = None                   # in the batch's declared pct_scale; None = unknown (never an invented 0% or 100%)
    reporting_basis: str = "unknown"                 # precincts | counties | expected_votes | unknown ... never interchangeable
    voting_method: str = "all"
    round: int | None = None                         # ranked-choice round, None when not applicable
    scope: str = "total"
    is_final: bool = False

    @property
    def key(self) -> tuple:
        return (self.contest_id, self.choice_id, self.unit_type, self.unit_id, self.voting_method, self.round, self.scope)


@dataclass
class NormalizedBatch:
    authority: str                                   # who publishes: "MN SOS", "Cook County Clerk", a vendor host...
    source_url: str
    source_election_id: str
    election_date: date
    stage: str
    environment: str                                 # live | test | unverified -- set from the source's own flags/titles, never assumed
    retrieved_utc: datetime
    response_sha256: str
    parser_version: str
    rows: list[BatchRow] = field(default_factory=list)
    published_utc: datetime | None = None            # the SOURCE's own stamp when it has one; never invented
    crosswalk_version: str | None = None
    pct_scale: str = "percent"
    titles: list[str] = field(default_factory=list)  # visible titles/headings of the payload, inspected for test markers
    flags: dict = field(default_factory=dict)        # machine flags from the payload (e.g. {"isTest": true})
    priority: int = 100                              # lower number = more authoritative for the same figure

    def content_hash(self) -> str:
        """Stable over row order; identical data hashes identically, so an unchanged poll can be recognised and skipped (idempotence)."""
        payload = sorted(
            (r.key, r.votes, r.pct, r.reporting, r.reporting_basis, r.is_final) for r in self.rows
        )
        meta = (self.authority, self.source_election_id, self.election_date.isoformat(), self.stage, self.environment, self.pct_scale)
        return hashlib.sha256(json.dumps([meta, payload], default=str, sort_keys=True).encode("utf-8")).hexdigest()


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def detect_test_markers(batch: NormalizedBatch) -> list[str]:
    """Reasons the payload looks like test/mock/demo data: machine flags set, or visible titles carrying a marker word."""
    reasons = []
    for key, value in batch.flags.items():
        if TEST_FLAG_KEYS.match(str(key)) and value not in (False, 0, None, "false", "False", "no"):
            reasons.append(f"flag {key}={value!r}")
    for title in batch.titles:
        match = TEST_MARKER.search(title or "")
        if match:
            reasons.append(f"title {title!r} contains {match.group(0)!r}")
    return reasons


def validate_batch(
    batch: NormalizedBatch,
    *,
    expected_date: date,
    expected_stage: str,
    expected_election_id: str | None = None,
    allow_test: bool = False,
) -> ValidationResult:
    """Staging validation: a batch that fails is never written. Returns errors (blocking) and warnings (recorded, not blocking)."""
    result = ValidationResult()
    if batch.environment not in ENVIRONMENTS:
        result.errors.append(f"unknown environment {batch.environment!r}")
    markers = detect_test_markers(batch)
    if markers and not allow_test:
        result.errors.append("test/mock data: " + "; ".join(markers))
    if batch.environment == "test" and not allow_test:
        result.errors.append("environment is 'test': test feeds cannot be published")
    if batch.environment == "unverified" and not allow_test:
        result.errors.append("environment is 'unverified': the feed has not been confirmed as the live election")
    if batch.election_date != expected_date:
        result.errors.append(f"election date {batch.election_date} != expected {expected_date}")
    if batch.stage != expected_stage:
        result.errors.append(f"stage {batch.stage!r} != expected {expected_stage!r}")
    if expected_election_id is not None and batch.source_election_id != expected_election_id:
        result.errors.append(f"source election id {batch.source_election_id!r} != registered {expected_election_id!r}")
    if batch.pct_scale not in PERCENT_SCALES:
        result.errors.append(f"pct_scale {batch.pct_scale!r} must be declared as one of {PERCENT_SCALES}")
    if not batch.rows:
        result.warnings.append("batch has no rows (an empty source is not a zero result)")
    ceiling = 100.0 if batch.pct_scale == "percent" else 1.0
    seen: set[tuple] = set()
    for row in batch.rows:
        if row.key in seen:
            result.errors.append(f"duplicate row {row.key}")
        seen.add(row.key)
        if row.unit_type not in UNIT_TYPES:
            result.errors.append(f"unknown unit type {row.unit_type!r} in {row.key}")
        if row.scope not in SCOPES:
            result.errors.append(f"unknown scope {row.scope!r} in {row.key}")
        if row.unit_id is not None and not isinstance(row.unit_id, str):
            result.errors.append(f"unit id must be a string (leading zeros), got {type(row.unit_id).__name__} in {row.key}")
        if row.votes is not None and (isinstance(row.votes, bool) or not isinstance(row.votes, int) or row.votes < 0):
            result.errors.append(f"votes must be a non-negative integer or None, got {row.votes!r} in {row.key}")
        for name, value in (("pct", row.pct), ("reporting", row.reporting)):
            if value is not None and not 0 <= value <= ceiling:
                result.errors.append(f"{name} {value} outside 0..{ceiling:g} for the declared {batch.pct_scale} scale in {row.key}")
    result.warnings.extend(_scope_warnings(batch.rows))
    return result


def _scope_warnings(rows: Iterable[BatchRow]) -> list[str]:
    """Voting-method subtotals must add up to the total they belong to; a mismatch is a reconciliation warning, never a reason to rewrite either number."""
    totals: dict[tuple, int | None] = {}
    parts: dict[tuple, int] = {}
    for r in rows:
        base = (r.contest_id, r.choice_id, r.unit_type, r.unit_id, r.round)
        if r.scope == "total" and r.voting_method == "all":
            totals[base] = r.votes
        elif r.scope == "subtotal" and r.votes is not None:
            parts[base] = parts.get(base, 0) + r.votes
    warnings = []
    for base, subtotal in parts.items():
        total = totals.get(base)
        if total is not None and subtotal != total:
            warnings.append(f"voting-method subtotals ({subtotal}) differ from the published total ({total}) for {base}")
    return warnings


def child_sum(rows: Iterable[BatchRow], contest_id: str, choice_id: str, child_unit_type: str) -> int | None:
    """Sum of one choice over rows of a single child unit type (e.g. counties). Returns None if any child is unknown -- a partial sum is not a total.
    Never mix unit types and never add a parent total to its children."""
    values = [r.votes for r in rows if r.contest_id == contest_id and r.choice_id == choice_id and r.unit_type == child_unit_type and r.scope == "total" and r.voting_method == "all"]
    if not values or any(v is None for v in values):
        return None
    return sum(values)


# ---- source authority -------------------------------------------------------------------------------------------------------------------------------------
@dataclass
class MergeReport:
    chosen: dict[tuple, tuple[BatchRow, str]] = field(default_factory=dict)       # row key -> (row, authority)
    overlaps: list[dict] = field(default_factory=list)                            # same figure from >1 authority: recorded, never summed
    source_switches: list[str] = field(default_factory=list)


def merge_authorities(batches: Iterable[NormalizedBatch]) -> MergeReport:
    """Per figure (contest/choice/unit/method/round/scope) take the number from the most authoritative batch that has one. Disjoint local units from different
    authorities simply all appear. A statewide total and a county row are different units and coexist untouched. If two authorities publish the same figure the
    lower `priority` wins and the disagreement (if any) is recorded as an overlap warning -- values are never added or maximised."""
    report = MergeReport()
    ordered = sorted(batches, key=lambda b: (b.priority, b.authority))
    for batch in ordered:
        for row in batch.rows:
            current = report.chosen.get(row.key)
            if current is None:
                report.chosen[row.key] = (row, batch.authority)
                continue
            kept, kept_authority = current
            report.overlaps.append({
                "key": row.key, "kept_authority": kept_authority, "ignored_authority": batch.authority,
                "kept_votes": kept.votes, "ignored_votes": row.votes, "differ": kept.votes != row.votes,
            })
    return report


@dataclass
class RevisionDecision:
    accept: bool
    reason: str
    correction: bool = False                         # an accepted DOWNWARD change in votes: an official correction, flagged for the audit trail


def choose_revision(old_votes: int | None, old_published: datetime | None, new_votes: int | None, new_published: datetime | None) -> RevisionDecision:
    """Old snapshot vs newly parsed number for the same figure. Ordering is used only when both sides carry the SOURCE's own stamp."""
    if new_votes is None:
        return RevisionDecision(False, "new value is unknown; the previous value is kept (absence is not erasure)")
    if old_published is not None and new_published is not None and new_published < old_published:
        return RevisionDecision(False, "older revision than the stored one")
    if old_votes is None:
        return RevisionDecision(True, "first value")
    if new_votes == old_votes:
        return RevisionDecision(False, "identical value")
    if new_votes < old_votes:
        return RevisionDecision(True, "validated official downward correction", correction=True)
    return RevisionDecision(True, "newer higher value")


def match_batch(batch: NormalizedBatch, known_contests: Mapping[str, Mapping[str, str]]) -> dict[str, list]:
    """Rows whose contest or choice is not in the app's mapping are recorded (and alerted on), never silently dropped or force-matched.
    `known_contests`: {source contest id: {source choice id: app candidate/option id}}."""
    unmatched_contests, unmatched_choices, matched = set(), set(), []
    for row in batch.rows:
        choices = known_contests.get(row.contest_id)
        if choices is None:
            unmatched_contests.add(row.contest_id)
        elif row.choice_id not in choices:
            unmatched_choices.add((row.contest_id, row.choice_id))
        else:
            matched.append(row)
    return {"matched": matched, "unmatched_contests": sorted(unmatched_contests), "unmatched_choices": sorted(unmatched_choices)}
