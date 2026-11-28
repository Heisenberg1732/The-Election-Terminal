"""Populate TopicPoll/TopicPollResponse rows — real, sourced polls about a
subject that isn't a specific race and isn't the two-party generic ballot
either (presidential job approval, an organization's favorability among a
named subgroup, etc). See app/models/election.py's TopicPoll docstring and
app/services/polling_service.py's average_topic_poll.

Per CLAUDE.md, this must be real, cited data — never generated or estimated
by this app. Mirrors ingestion/load_generic_ballot_polls.py's row-per-
response CSV shape and re-run-safe upsert idiom exactly, just keyed by
(topic, pollster, field_end_date, source_url) instead of
(pollster, field_end_date, source_url), since the same pollster can run
more than one topic.

CSV columns: topic (e.g. PRESIDENTIAL_APPROVAL), pollster, field_end_date
(YYYY-MM-DD), sample_size (blank if unreported), population (LV|RV|A, blank
if unreported), source_url, label (e.g. Approve|Disapprove,
Favorable|Unfavorable — whatever the poll's own response options are), pct
(0-1 fraction), house_effect_party (REP|DEM, blank — no known-bias figure
exists for these series yet, see average_topic_poll's docstring for why
this isn't guessed at), house_effect_pts (blank).

Re-running after adding rows is idempotent: a poll already loaded (matched
by topic+pollster+field_end_date+source_url) has its responses replaced
rather than duplicated.

Usage:
  python -m ingestion.load_topic_polls [path/to/topic_polls.csv]
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import TopicPoll, TopicPollResponse

DEFAULT_CSV = Path(__file__).resolve().parent / "topic_polls.csv"


def main(csv_path: Path) -> None:
    init_db()
    db = SessionLocal()
    try:
        with open(csv_path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        polls: dict[tuple, list[dict]] = defaultdict(list)
        for row in rows:
            key = (row["topic"], row["pollster"], row["field_end_date"], row["source_url"])
            polls[key].append(row)

        n_created, n_updated = 0, 0

        for (topic, pollster, field_end_date, source_url), poll_rows in polls.items():
            existing = (
                db.query(TopicPoll)
                .filter(
                    TopicPoll.topic == topic,
                    TopicPoll.pollster == pollster,
                    TopicPoll.field_end_date == date.fromisoformat(field_end_date),
                    TopicPoll.source_url == source_url,
                )
                .first()
            )
            if existing:
                db.query(TopicPollResponse).filter(TopicPollResponse.poll_id == existing.id).delete()
                poll = existing
                n_updated += 1
            else:
                poll = TopicPoll(
                    topic=topic, pollster=pollster, field_end_date=date.fromisoformat(field_end_date),
                    source_url=source_url,
                )
                db.add(poll)
                db.flush()
                n_created += 1

            sample_row = poll_rows[0]
            poll.sample_size = int(sample_row["sample_size"]) if sample_row.get("sample_size") else None
            poll.population = sample_row.get("population") or None
            poll.house_effect_party = sample_row.get("house_effect_party") or None
            poll.house_effect_pts = float(sample_row["house_effect_pts"]) if sample_row.get("house_effect_pts") else None

            for row in poll_rows:
                db.add(TopicPollResponse(poll_id=poll.id, label=row["label"].strip(), pct=float(row["pct"])))

        db.commit()
        print(f"{n_created} polls created, {n_updated} updated.")
    finally:
        db.close()


if __name__ == "__main__":
    csv_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CSV
    main(csv_path)
