"""CLI wrapper: run a whole-DB sweep of
app.services.general_candidate_derivation.derive over every office.

The actual derivation logic (which candidates count as decided, how they get
upserted onto a GENERAL race) lives in app/services/general_candidate_derivation.py
now -- it's shared with app/services/live_updater.py, which calls
derive_for_office() live for one office at a time as PRIMARY/RUNOFF races get
fresh real data, rather than only on a manual run of this script. See that
module's own docstring for the full rules (sourced-final winners, this app's
own real-arithmetic clinch fallback, blanket-primary top-N, majority-runoff
handling).

Usage:
  python -m ingestion.derive_general_candidates
  python -m ingestion.derive_general_candidates --dry-run
"""
from __future__ import annotations

import argparse

from app.db import SessionLocal, init_db
from app.services.general_candidate_derivation import derive

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Report what would change, write nothing")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        stats = derive(db, args.dry_run)
        if not args.dry_run:
            print(
                f"General races touched: {stats['general_races_touched']}; "
                f"candidates added: {stats['candidates_added']}; "
                f"runoffs touched: {stats['runoffs_touched']}; "
                f"blanket advancers pruned: {stats['blanket_advancers_pruned']}; "
                f"superseded candidates pruned: {stats['superseded_candidates_pruned']}"
            )
    finally:
        db.close()
