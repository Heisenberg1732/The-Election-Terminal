"""Link the app's raw polling labels to reviewed organizations (improvements.txt 2026-10-22 plan, section 2).

Only one kind of evidence is accepted automatically: a label that is IDENTICAL (same characters, same case) to a pollster's name in the imported research corpus. Everything else -- a
partnership ("Economist/YouGov"), a sponsor ("AARP (...)"), a renamed label ("Emerson College Polling") or a near spelling -- is deliberately left open for a documented review; fuzzy similarity
never creates an alias. Entries in ingestion/pollster_aliases.json (reviewed by the owner, each with evidence) are applied as well.

    python -m ingestion.link_pollster_aliases
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALIASES = ROOT / "ingestion" / "pollster_aliases.json"


def link(db, labels: set[str], reviewed: dict | None = None) -> dict:
    from app.models.polling_history import Pollster, PollsterAlias

    existing = {a.label for a in db.query(PollsterAlias.label).all()}
    by_name: dict[str, list[Pollster]] = {}
    for pollster in db.query(Pollster).all():
        by_name.setdefault(pollster.name, []).append(pollster)
    report = {"exact_name_aliases": 0, "reviewed_aliases": 0, "ambiguous": [], "open": 0, "already_linked": 0}
    for label in sorted(labels):
        if label in existing:
            report["already_linked"] += 1
            continue
        matches = by_name.get(label, [])
        if len(matches) == 1:
            db.add(PollsterAlias(pollster_id=matches[0].id, label=label, evidence_type="exact_name_in_source",
                                 evidence_note=f"identical to the pollster name {matches[0].name!r} in the {matches[0].source} corpus (id {matches[0].source_id})"))
            report["exact_name_aliases"] += 1
        elif len(matches) > 1:
            report["ambiguous"].append(label)                                # two organizations share the exact name: needs a human decision
        else:
            report["open"] += 1
    for org in (reviewed or {}).get("organizations", []):
        for alias in org.get("aliases", []):
            if alias["label"] in existing or not alias.get("evidence_note") or not alias.get("evidence_type"):
                continue
            if db.get(Pollster, org["id"]) is None:
                db.add(Pollster(id=org["id"], name=org["name"], kind=org.get("kind", "firm"), country=org.get("country"), source="reviewed", source_id=None))
                db.flush()
            db.add(PollsterAlias(pollster_id=org["id"], label=alias["label"], evidence_type=alias["evidence_type"], evidence_note=alias["evidence_note"]))
            report["reviewed_aliases"] += 1
    db.commit()
    return report


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    import app.models.polling_history  # noqa: F401
    from app.db import Base, SessionLocal, engine
    from ingestion import pollster_label_inventory as inventory

    Base.metadata.create_all(bind=engine)
    collector = inventory.Collector()
    with SessionLocal() as db:
        inventory.collect_sql(collector, db)
        inventory.collect_static(collector)
        report = link(db, set(collector.labels), json.loads(ALIASES.read_text(encoding="utf-8")) if ALIASES.exists() else None)
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
