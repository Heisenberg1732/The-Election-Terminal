"""Builds data/datasheet.pdf: the Datasheet PDF served from the FAQ page (see
app/services/datasheet_pdf.py for what it contains).

Usage: python -m ingestion.build_datasheet
"""
from __future__ import annotations

import time

from app.db import SessionLocal
from app.services.datasheet_pdf import build_datasheet


def main() -> dict:
    db = SessionLocal()
    try:
        start = time.time()
        info = build_datasheet(db)
        info["seconds"] = round(time.time() - start, 1)
        return info
    finally:
        db.close()


if __name__ == "__main__":
    print(main())
