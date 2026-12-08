"""Inventory of every polling-organization label in the system (improvements.txt 2026-10-22 plan "POLLS DROPDOWN, 1-5 POLLSTER GRADES...", Stage A).

Reads (read-only) the SQL polls (race polls, generic-ballot polls, topic polls) and every static *polls.json, and records each RAW label with where it is used, how many
polls, the first/last field date and the countries involved. It never merges labels: a label maps to a canonical organization only through the reviewed alias table
(ingestion/pollster_aliases.json), which requires evidence for every entry; everything else stays "open" in the manifest. Original labels are preserved exactly.

    python -m ingestion.pollster_label_inventory [--write]     (writes ingestion/pollster_label_inventory.json)
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
OUTPUT = ROOT / "ingestion" / "pollster_label_inventory.json"
ALIASES = ROOT / "ingestion" / "pollster_aliases.json"

# Static files -> the country (or election) their polls are about. Only what the file name states; nothing inferred about the firms.
STATIC_COUNTRY = {
    "australia_polls.json": "AUS", "brazil_polls.json": "BRA", "bulgaria_polls.json": "BGR", "elsalvador_polls.json": "SLV", "estonia_polls.json": "EST",
    "france_polls.json": "FRA", "gambia_polls.json": "GMB", "israel_polls.json": "ISR", "italy_polls.json": "ITA", "leg_finland_polls.json": "FIN", "leg_mexico_polls.json": "MEX",
    "leg_greece_polls.json": "GRC", "leg_montenegro_polls.json": "MNE", "leg_uk_ni_polls.json": "GBR", "leg_canada_alberta_polls.json": "CAN",
    "leg_canada_manitoba_polls.json": "CAN", "leg_canada_pei_polls.json": "CAN",
    "leg_germany_schleswig_holstein_polls.json": "DEU", "leg_germany_saarland_polls.json": "DEU", "leg_germany_nordrhein_westfalen_polls.json": "DEU",
    "leg_germany_bremen_polls.json": "DEU", "leg_germany_niedersachsen_polls.json": "DEU",
    "com_argentina_polls.json": "ARG", "com_kenya_polls.json": "KEN", "com_guatemala_polls.json": "GTM", "com_palestine_polls.json": "PSE",
    "poland_polls.json": "POL", "serbia_polls.json": "SRB", "serbia_presidential_polls.json": "SRB", "slovakia_polls.json": "SVK", "spain_polls.json": "ESP",
}


def _poll_lists(document):
    """Every list of poll dicts inside a static file (they sit at /polls, /firstRound/polls, /president/polls ...)."""
    if isinstance(document, dict):
        for key, value in document.items():
            if key == "polls" and isinstance(value, list):
                yield value
            else:
                yield from _poll_lists(value)


def _parse_date(value):
    if isinstance(value, (date, datetime)):
        return value.date() if isinstance(value, datetime) else value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


class Collector:
    def __init__(self):
        self.labels = defaultdict(lambda: {"uses": defaultdict(int), "countries": set(), "first": None, "last": None, "urls_missing": 0})

    def add(self, label, source, country, field_date, has_url=True):
        entry = self.labels[label]
        entry["uses"][source] += 1
        entry["countries"].add(country)
        d = _parse_date(field_date)
        if d is not None:
            entry["first"] = d if entry["first"] is None else min(entry["first"], d)
            entry["last"] = d if entry["last"] is None else max(entry["last"], d)
        if not has_url:
            entry["urls_missing"] += 1


def collect_sql(collector: Collector, db) -> dict:
    from app.models.election import GenericBallotPoll, Office, Poll, Race, TopicPoll

    counts = {}
    rows = db.query(Poll.pollster, Poll.field_end_date, Poll.source_url, Office.state_fips).join(Race, Race.id == Poll.race_id).join(Office, Office.id == Race.office_id).all()
    for pollster, field_end, url, state in rows:
        collector.add(pollster, "sql:polls", "USA", field_end, bool(url))
    counts["polls"] = len(rows)
    rows = db.query(GenericBallotPoll.pollster, GenericBallotPoll.field_end_date, GenericBallotPoll.source_url).all()
    for pollster, field_end, url in rows:
        collector.add(pollster, "sql:generic_ballot_polls", "USA", field_end, bool(url))
    counts["generic_ballot_polls"] = len(rows)
    rows = db.query(TopicPoll.pollster, TopicPoll.field_end_date, TopicPoll.source_url).all()
    for pollster, field_end, url in rows:
        collector.add(pollster, "sql:topic_polls", "USA", field_end, bool(url))
    counts["topic_polls"] = len(rows)
    return counts


def collect_static(collector: Collector, data_dir: Path = DATA) -> dict:
    counts = {}
    for path in sorted(data_dir.glob("*polls*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        country = STATIC_COUNTRY.get(path.name, "UNKNOWN")
        n = 0
        for polls in _poll_lists(document):
            for poll in polls:
                if isinstance(poll, dict) and poll.get("pollster"):
                    collector.add(poll["pollster"], f"static:{path.name}", country, poll.get("fieldDate"), bool(poll.get("sourceUrl")) and poll.get("sourceUrl") != "None")
                    n += 1
        counts[path.name] = n
    return counts


def load_aliases(path: Path = ALIASES) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"organizations": [], "open_review_cases": []}


def build_manifest(collector: Collector, sql_counts: dict, static_counts: dict, aliases: dict) -> dict:
    """Every used label -> a reviewed organization (only via the alias table, with evidence) or an open issue."""
    by_label = {}
    for org in aliases.get("organizations", []):
        for alias in org["aliases"]:
            by_label[alias["label"]] = org["id"]
    labels = []
    for label in sorted(collector.labels, key=lambda s: s.lower()):
        entry = collector.labels[label]
        labels.append({
            "label": label,
            "uses": dict(sorted(entry["uses"].items())),
            "polls": sum(entry["uses"].values()),
            "countries": sorted(entry["countries"]),
            "first_field_date": entry["first"].isoformat() if entry["first"] else None,
            "last_field_date": entry["last"].isoformat() if entry["last"] else None,
            "polls_without_source_url": entry["urls_missing"],
            "organization_id": by_label.get(label),
            "status": "reviewed" if label in by_label else "open",
        })
    return {
        "note": "Raw labels exactly as stored; the counts are NOT unique organizations (aliases, sponsors and joint releases are still separate rows) and NOT a 2016-present corpus.",
        "sql_poll_counts": sql_counts, "static_poll_counts": static_counts,
        "distinct_labels": len(labels), "reviewed_labels": sum(1 for x in labels if x["status"] == "reviewed"), "open_labels": sum(1 for x in labels if x["status"] == "open"),
        "labels": labels,
    }


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    from app.db import SessionLocal

    collector = Collector()
    with SessionLocal() as db:
        sql_counts = collect_sql(collector, db)
    static_counts = collect_static(collector)
    manifest = build_manifest(collector, sql_counts, static_counts, load_aliases())
    print(f"{manifest['distinct_labels']} distinct raw labels ({manifest['reviewed_labels']} reviewed, {manifest['open_labels']} open); SQL {sql_counts}; static polls {sum(static_counts.values())} in {len(static_counts)} files")
    if "--write" in argv:
        OUTPUT.write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
