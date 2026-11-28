"""Append completed 2024-2025 election polls from Silver Bulletin's free archive.

Uses raw published shares, never Silver's grades or calculated errors. The reviewed
identity/outcome file keeps organization decisions and official benchmarks outside
code. Earlier FiveThirtyEight history remains intact. Re-imports add no duplicates.

    python -m ingestion.load_silver_raw_polls --file data/cache/silver_raw_polls_2026.xlsx
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from ingestion.load_fte_raw_polls import _fraction, _int

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "silver_bulletin"
SOURCE_URL = "https://www.natesilver.net/p/pollster-ratings-silver-bulletin"
REVIEW = ROOT / "ingestion" / "silver_history_review.json"
START, END = date(2024, 1, 1), date(2025, 12, 31)
REQUIRED = {"poll_id_nate", "race", "location", "type_simple", "pollster", "pollster_rating_id",
            "polldate", "electiondate", "cand1_name", "cand1_party", "cand1_pct", "cand1_actual",
            "cand2_name", "cand2_party", "cand2_pct", "cand2_actual"}


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def workbook_rows(payload: bytes) -> list[dict]:
    """Read a value-only source workbook; it is never edited or saved by this tool."""
    import openpyxl

    if len(payload) > 50 * 1024 * 1024:
        raise ValueError("historical polling workbook exceeds 50 MB")
    book = openpyxl.load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
    try:
        values = iter(book.active.values)
        header = next(values)
        if REQUIRED - set(header):
            raise ValueError(f"missing source columns: {sorted(REQUIRED - set(header))}")
        return [dict(zip(header, row)) for row in values if any(v is not None for v in row)]
    finally:
        book.close()


def prepare(rows: list[dict], review: dict) -> tuple[list[dict], dict]:
    """Validate the whole import before touching storage; quarantine ambiguous bases."""
    report = Counter(rows_in_source=len(rows))
    candidates = []
    signatures = defaultdict(set)
    seen = set()
    invalid_shares = []
    for row in rows:
        election, field = _date(row.get("electiondate")), _date(row.get("polldate"))
        if election is None or field is None:
            report["skipped_unknown_dates"] += 1
            continue
        # Use the actual election date, not the provider's sometimes incorrect year.
        if not START <= election <= END:
            report["skipped_outside_election_range"] += 1
            continue
        if field > election or field < date(2016, 1, 1):
            report["skipped_invalid_poll_date"] += 1
            continue
        key = str(_int(str(row.get("poll_id_nate", ""))))
        if key == "None" or key in seen:
            raise ValueError(f"missing or duplicate source poll id: {key}")
        seen.add(key)
        firm_key = str(_int(str(row.get("pollster_rating_id", ""))))
        identity = review["pollsters"].get(firm_key)
        if identity is None or row["pollster"] not in identity.get("sourceNames", [identity["sourceName"]]):
            raise ValueError(f"pollster identity requires review: {firm_key} / {row['pollster']}")
        if not row.get("cand1_name") or not row.get("cand2_name"):
            report["skipped_missing_candidates"] += 1
            continue
        actual = [_fraction(str(row[f"cand{i}_actual"]) if row.get(f"cand{i}_actual") is not None else "") for i in (1, 2)]
        polls = [_fraction(str(row[f"cand{i}_pct"]) if row.get(f"cand{i}_pct") is not None else "") for i in (1, 2)]
        if None in actual:
            report["skipped_no_outcome"] += 1
            continue
        # Candidate-name spelling variations are harmless here; a different party,
        # date or vote basis is not. Official overrides must match both parties.
        override = review.get("outcomes", {}).get(row["race"])
        if override:
            if [row["cand1_party"], row["cand2_party"]] != override["parties"]:
                raise ValueError(f"official outcome candidate order differs: {row['race']}")
            actual = [v / override["totalVotes"] for v in override["candidateVotes"]]
        if sum(actual) > 1.000001 or sum(p for p in polls if p is not None) > 1.000001:
            report["skipped_inconsistent_share_totals"] += 1
            invalid_shares.append(key)
            continue
        signature = (election, row["type_simple"], row["location"], row["cand1_party"], row["cand2_party"], *actual)
        signatures[row["race"]].add(signature)
        candidates.append({**row, "key": key, "firm_key": firm_key, "election": election,
                           "field": field, "actual": actual, "polls": polls})
    ambiguous = {race for race, sigs in signatures.items() if len(sigs) != 1}
    blocked = set(review.get("excludedRaces", {})) | ambiguous
    kept = [r for r in candidates if r["race"] not in blocked]
    report["skipped_ambiguous_or_review_excluded"] = len(candidates) - len(kept)
    report["prepared_questions"] = len(kept)
    return kept, {**report, "quarantined_races": sorted(blocked & set(signatures)),
                  "inconsistent_share_row_ids": invalid_shares}


def load(db, payload: bytes, review: dict, *, pollster_ids: set[str] | None = None) -> dict:
    """Insert the reviewed supplement as one transaction; preserve existing history."""
    from app.models.polling_history import HistoricalOutcome, HistoricalQuestion, HistoricalSurvey, Pollster, PollsterAlias

    rows, report = prepare(workbook_rows(payload), review)
    if pollster_ids is not None:
        rows = [row for row in rows if row["firm_key"] in pollster_ids]
        report["selected_pollster_ids"] = sorted(pollster_ids)
        report["selected_questions"] = len(rows)
    counts = Counter()
    digest = hashlib.sha256(payload).hexdigest()
    firms = {p.id: p for p in db.query(Pollster).all()}
    outcomes = {o.contest_id: o for o in db.query(HistoricalOutcome).filter_by(source=SOURCE)}
    surveys = {s.source_survey_id: s for s in db.query(HistoricalSurvey).filter_by(source=SOURCE)}
    questions = {q.source_question_id: q for q in db.query(HistoricalQuestion).filter_by(source=SOURCE)}
    aliases = {a.label: a.pollster_id for a in db.query(PollsterAlias)}
    for row in rows:
        identity = review["pollsters"][row["firm_key"]]
        pid = identity["pollsterId"]
        firm = firms.get(pid)
        if firm is None:
            if not pid.startswith("silver:"):
                raise ValueError(f"reviewed pre-existing organization is missing: {pid}")
            firm = Pollster(id=pid, name=identity["canonicalName"], kind="firm", country="USA", source=SOURCE, source_id=row["firm_key"])
            db.add(firm)
            db.flush()
            firms[pid] = firm
            counts["pollsters_added"] += 1
        elif firm.name != identity["canonicalName"]:
            raise ValueError(f"reviewed organization name changed: {pid}")
        for label in {row["pollster"], identity["canonicalName"], *identity.get("aliases", [])}:
            if label in aliases:
                if aliases[label] != pid:
                    raise ValueError(f"alias {label!r} already belongs to another organization")
                continue
            db.add(PollsterAlias(pollster_id=pid, label=label, evidence_type="reviewed_source_identity",
                                evidence_note=identity["evidence"]))
            aliases[label] = pid
            counts["aliases_added"] += 1
        cid = f"silver:race:{row['race']}"
        if cid not in outcomes:
            override = review.get("outcomes", {}).get(row["race"])
            note = (f"Silver Bulletin free raw polling archive ({SOURCE_URL}); used with attribution. "
                    "Source poll date, not independently verified field-end date; result known-date uses election day because the corpus gives no certification date. "
                    "Source row ids do not establish that different ballot questions came from independent fieldings.")
            if override:
                note += f" Benchmark replaced with official vote counts: {override['source']}; denominator {override['totalVotes']}."
            else:
                note += " Result percentages retain the precision published in the source archive."
            outcome = HistoricalOutcome(contest_id=cid, cycle=str(row["election"].year), election_date=row["election"], country="USA",
                                        ballot=row["type_simple"], location=row["location"], cand1_name=row["cand1_name"], cand1_party=row["cand1_party"], cand1_actual=row["actual"][0],
                                        cand2_name=row["cand2_name"], cand2_party=row["cand2_party"], cand2_actual=row["actual"][1], known_on=row["election"], source=SOURCE, source_note=note)
            db.add(outcome)
            outcomes[cid] = outcome
            counts["outcomes_added"] += 1
        else:
            outcome = outcomes[cid]
            if (outcome.election_date, outcome.cand1_actual, outcome.cand2_actual) != (row["election"], *row["actual"]):
                raise ValueError(f"previously imported outcome differs: {cid}")
        if row["key"] not in surveys:
            survey = HistoricalSurvey(source=SOURCE, source_survey_id=row["key"], pollster_id=pid, label=row["pollster"],
                                      field_date=row["field"], field_date_kind="source_poll_date", sample_size=_int(str(row.get("samplesize", ""))),
                                      partisan=row.get("partisan") or None, source_file_sha256=digest)
            db.add(survey)
            db.flush()
            surveys[row["key"]] = survey
            counts["surveys_added"] += 1
        survey = surveys[row["key"]]
        if (survey.pollster_id, survey.field_date) != (pid, row["field"]):
            raise ValueError(f"previously imported survey differs: {row['key']}")
        if row["key"] not in questions:
            question = HistoricalQuestion(source=SOURCE, source_question_id=row["key"], survey_id=survey.id, contest_id=cid,
                                          cand1_pct=row["polls"][0], cand2_pct=row["polls"][1])
            db.add(question)
            questions[row["key"]] = question
            counts["questions_added"] += 1
        else:
            q = questions[row["key"]]
            if (q.contest_id, q.cand1_pct, q.cand2_pct) != (cid, *row["polls"]):
                raise ValueError(f"previously imported question differs: {row['key']}")
    db.flush()
    # Caller owns commit, so imports and rating publication can be promoted together.
    return {**report, **counts, "source_file_sha256": digest, "source": SOURCE_URL}


def main():
    from app.db import SessionLocal

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--pollster-id", action="append", help="Import only this reviewed source organization ID (repeatable)")
    args = parser.parse_args()
    review = json.loads(REVIEW.read_text(encoding="utf-8"))
    with SessionLocal() as db:
        try:
            report = load(db, args.file.read_bytes(), review, pollster_ids=set(args.pollster_id) if args.pollster_id else None)
            db.commit()
        except Exception:
            db.rollback()
            raise
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
