"""Guam's 2026 governor results by village, read from the Guam Election Commission's OFFICIAL result files (certified: primary 17 Aug 2026, general 19 Nov 2026).

The commission publishes a Google-Drive folder of one PDF per village for each election, linked from
  https://gec.guam.gov/2026-primary-election-official-results/   and   https://gec.guam.gov/2026-general-election-official-results/
This script downloads every PDF of those two folders, reads the village name in its header and its "Governor & Lieutenant Governor of Guam" contests, and writes
ingestion/territory_data/guam_2026_governor_by_village.json (village name as the commission prints it -> votes). The statewide totals are read from the two summary PDFs.
The numbers are never typed in: re-run this to refresh them.

Run: python -m ingestion.extract_guam_2026_governor
"""
from __future__ import annotations

import io
import json
import re
import urllib.request
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ingestion" / "territory_data" / "guam_2026_governor_by_village.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
FOLDERS = {
    "primary": {"page": "https://gec.guam.gov/2026-primary-election-official-results/", "summary": "1p9FDSdsSlHPxvik-lZKYBdOYJ24ZHMwY", "folder": "1jG8p5h1bN0J91QTZxWmSYgCqpq5VI-It"},
    "general": {"page": "https://gec.guam.gov/2026-general-election-official-results/", "summary": "11zpfHu5YdG9WMtTiWRTV1cTimD-jQpq-", "folder": "12hwIiE4UHtxphg6_7QoIj5d3_5-PR5Cc"},
}


def get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read()
        except Exception:
            if attempt == 3:
                raise
    raise RuntimeError("unreachable")


def drive_pdf(file_id: str) -> bytes:
    data = get(f"https://drive.google.com/uc?export=download&id={file_id}")
    if not data.startswith(b"%PDF"):
        raise RuntimeError(f"{file_id}: not a PDF")
    return data


def folder_ids(folder_id: str) -> list[str]:
    html = get(f"https://drive.google.com/drive/folders/{folder_id}").decode("utf-8", "replace")
    return list(dict.fromkeys(re.findall(r'<tr data-selectable data-id="([^"]+)"', html)))


def text_of(data: bytes) -> str:
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join((page.extract_text() or "") for page in pdf.pages)


def contests(text: str) -> dict[str, dict]:
    """{ "DEM": {"TERLAJE/PEREZ": 125, ..., "Write-in": 0}, "REP": {...}, "GENERAL": {...} } for the Governor & Lieutenant Governor contests of one report."""
    found: dict[str, dict] = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^(DEM |REP )?Governor & Lieutenant Governor of Guam$", line.strip())
        if not match:
            continue
        key = (match.group(1) or "GENERAL").strip()
        votes: dict[str, int] = {}
        for row in lines[index + 1:index + 14]:
            row = row.strip()
            if row.startswith("Total Votes Cast"):
                votes["_total"] = int(re.sub(r"\D", "", row.split()[-2]))
                break
            m = re.match(r"^(?:(?:DEM|REP) )?(.+?) ([\d,]+) [\d.]+%$", row)
            if m and not row.startswith(("Vote For", "TOTAL")):
                votes[m.group(1).strip()] = int(m.group(2).replace(",", ""))
        found[key] = votes
    return found


def extract() -> dict:
    out: dict = {"source": "Guam Election Commission, official results (gec.guam.gov)", "elections": {}}
    for name, spec in FOLDERS.items():
        summary = contests(text_of(drive_pdf(spec["summary"])))
        villages: dict[str, dict] = {}
        for file_id in folder_ids(spec["folder"]):
            text = text_of(drive_pdf(file_id))
            header = text.splitlines()[1]
            village = re.sub(r"^20\d\d (?:Primary|General) Election\s*", "", header).strip()
            villages[village] = contests(text)
        out["elections"][name] = {"page": spec["page"], "statewide": summary, "villages": villages}
    return out


if __name__ == "__main__":
    data = extract()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, election in data["elections"].items():
        print(name, "statewide", election["statewide"], "| villages:", len(election["villages"]))
