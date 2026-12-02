"""The U.S. Virgin Islands' 2026 governor results by election district (St. Croix; St. Thomas-St. John), from the Elections System of the Virgin Islands' own published reports (vivote.gov).

Primary (1 Aug 2026, Democratic): the two districts' "OFFICIAL RESULTS" detailed district summaries (17 Aug 2026).
General (3 Nov 2026): the certification (13 Nov 2026) gives the territory totals by how the vote was cast (election day / early / absentee / provisional); each district's own election-day, early-voting and
absentee reports give its share, so a district's total is the sum of its three reports. The commission's certified territory total also holds 2 provisional ballots (Donastorg 1, James 1) that none of the
published district reports carries: they are kept as "unallocated" so district totals plus them equal the certified total exactly. Nothing here is typed in; re-run to refresh.

Run: python -m ingestion.extract_usvi_2026_governor
"""
from __future__ import annotations

import io
import json
import re
import urllib.request
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ingestion" / "territory_data" / "usvi_2026_governor.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
BASE = "https://vivote.gov/wp-content/uploads/2026"
PRIMARY = {"STX": f"{BASE}/08/STX-Detailed-District-Summary.pdf", "STT-STJ": f"{BASE}/08/STT-STJ-Detailed-District-Summary.pdf"}
GENERAL = {
    "STX": [f"{BASE}/11/STX-ELECTION-DAY.pdf", f"{BASE}/11/STX-Early-Voting.pdf", f"{BASE}/11/STX-Absentee-3.pdf"],
    "STT-STJ": [f"{BASE}/11/STTJ-ELECTION-DAY.pdf", f"{BASE}/11/STT-STJ-Early-Voting-1.pdf", f"{BASE}/11/STT-STJ-Absentee-3.pdf"],
}
CERTIFICATION = f"{BASE}/11/Detailed-Territorial-.pdf"                                        # the certified territory totals (13 Nov 2026)
CANDIDATES = {   # how the reports print each ticket -> the name the app shows
    "Stacey E. Plaskett": "Stacey Plaskett", "Tregenza A. Roach": "Tregenza Roach", "Donna Frett-Gregory": "Donna Frett-Gregory",
    "Adlah \"Foncie\" Donastorg": "Adlah Donastorg Jr.", "Oakland Benta": "Oakland Benta", "Warren Mosler": "Warren Mosler", "Gustav James": "Gustav James",
}


def read_pdf(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://vivote.gov/"})
    with urllib.request.urlopen(request, timeout=90) as response:
        data = response.read()
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join((page.extract_text() or "") for page in pdf.pages)


def governor(text: str) -> dict[str, int]:
    """Candidate (as the app names them) -> the contest's TOTAL column (the first number after the name); write-ins as 'Write-in'."""
    lines = [line.strip() for line in text.splitlines()]
    start = next(i for i, line in enumerate(lines) if line.startswith("GOVERNOR & LIEUTENANT GOVERNOR"))
    out: dict[str, int] = {}
    for line in lines[start + 1:start + 16]:
        if line.startswith("LEGISLATURE"):
            break
        tokens = line.split()
        first_number = next((i for i, t in enumerate(tokens) if re.fullmatch(r"[\d,]+", t)), None)
        if first_number is None or line.startswith(("Vote For", "Total Votes")):
            continue
        name = " ".join(t for t in tokens[:first_number] if t not in ("DEM", "IND", "REP", "ICM"))
        total = int(tokens[first_number].replace(",", ""))
        if name.startswith("Write-In"):
            out["Write-in"] = total
            continue
        for key, shown in CANDIDATES.items():
            if name.startswith(key):
                out[shown] = total
    return out


def extract() -> dict:
    primary = {district: governor(read_pdf(url)) for district, url in PRIMARY.items()}
    general_districts = {}
    for district, urls in GENERAL.items():
        parts = [governor(read_pdf(url)) for url in urls]
        general_districts[district] = {name: sum(part.get(name, 0) for part in parts) for name in parts[0]}
    certified = governor(read_pdf(CERTIFICATION))
    unallocated = {name: certified[name] - sum(d.get(name, 0) for d in general_districts.values()) for name in certified}
    assert all(0 <= v <= 2 for v in unallocated.values()) and sum(unallocated.values()) == 2, unallocated        # the two provisional ballots the district reports lack
    return {
        "source": "Elections System of the Virgin Islands (vivote.gov)",
        "primary": {"districts": primary, "reports": PRIMARY},
        "general": {"districts": general_districts, "certified_territory": certified, "unallocated_provisional": {k: v for k, v in unallocated.items() if v}, "reports": GENERAL, "certification": CERTIFICATION},
    }


if __name__ == "__main__":
    data = extract()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: data[k] if k == "primary" else {kk: vv for kk, vv in data[k].items() if kk in ("districts", "certified_territory", "unallocated_provisional")} for k in ("primary", "general")}, indent=1)[:2500])
