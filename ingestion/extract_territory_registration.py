"""Registered voters of each territory subdivision, from the election offices' own publications -- what the tree map sizes its tiles by (as for U.S. counties).

  Guam: "Registered Voters - Total" in each village's official 3 November 2026 general-election report (the same files extract_guam_2026_governor reads).
  U.S. Virgin Islands: the "Active" voter statistics cross-reference report of 25 November 2026 (subtotals for St. Croix, St. John, St. Thomas).
  Northern Mariana Islands: the Commonwealth Election Commission's voter registration statistics by election district (figures as of 18 September 2026).

Writes ingestion/territory_data/registered_voters.json; load_territory_governors loads it. Run: python -m ingestion.extract_territory_registration
"""
from __future__ import annotations

import html
import json
import re
import urllib.request
from pathlib import Path

from ingestion.extract_guam_2026_governor import FOLDERS, UA, drive_pdf, folder_ids, text_of

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ingestion" / "territory_data" / "registered_voters.json"
USVI_PDF = "https://vivote.gov/wp-content/uploads/2026/11/Active-Voters-Statistics-as-November-25-2026.pdf"
CNMI_PAGE = "https://votecnmi.gov.mp/voter/voter-reg-stats.php"


def fetch(url: str, referer: str | None = None) -> bytes:
    headers = {"User-Agent": UA} | ({"Referer": referer} if referer else {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as response:
        return response.read()


def guam() -> dict:
    villages = {}
    for file_id in folder_ids(FOLDERS["general"]["folder"]):
        text = text_of(drive_pdf(file_id))
        village = re.sub(r"^20\d\d General Election\s*", "", text.splitlines()[1]).strip()
        villages[village] = int(re.search(r"Registered Voters - Total ([\d,]+)", text).group(1).replace(",", ""))
    assert len(villages) == 19 and sum(villages.values()) == 59178, (len(villages), sum(villages.values()))         # the official summary's total
    return {"as_of": "2026-11-03", "source": FOLDERS["general"]["page"], "villages": villages}


def usvi() -> dict:
    import io
    import pdfplumber
    with pdfplumber.open(io.BytesIO(fetch(USVI_PDF, "https://vivote.gov/"))) as pdf:
        text = pdf.pages[0].extract_text()
    parts, island = {}, None
    for line in text.splitlines():
        if line.strip() in ("St Croix", "St John", "St Thomas"):
            island = line.strip()
        elif island and line.startswith("SubTotal"):
            parts[island] = int(line.split()[-1])
            island = None
    total = int(re.search(r"Grand Total (?:\d+ )*(\d+)\s*$", text, re.M).group(1))
    assert set(parts) == {"St Croix", "St John", "St Thomas"} and sum(parts.values()) == total, (parts, total)
    return {"as_of": "2026-11-25", "source": USVI_PDF, "districts": {"STX": parts["St Croix"], "STT-STJ": parts["St Thomas"] + parts["St John"]}}


def cnmi() -> dict:
    page = fetch(CNMI_PAGE).decode("utf-8", "replace")
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S))))
    block = text[text.index("DISTRICT BREAKDOWN"):]
    heads = re.search(r"((?:ED\w+ ){13})", block).group(1).split()
    numbers = [int(n.replace(",", "")) for n in re.search(r"VOTERS/DISTRICT ((?:[\d,]+ ){13})", block).group(1).split()]
    total = int(re.search(r"TOTAL REGISTERED VOTERS ([\d,]+)", block).group(1).replace(",", ""))
    by_ed = dict(zip(heads, numbers))
    assert sum(numbers) == total and {"ED6", "ED7", "ED4D"} <= set(by_ed), (by_ed, total)
    as_of = re.search(r"Figures as of (\d+)/(\d+)/(\d{4})", text, re.I)
    return {"as_of": f"{as_of.group(3)}-{int(as_of.group(1)):02d}-{int(as_of.group(2)):02d}", "source": CNMI_PAGE,
            "islands": {"Tinian": by_ed["ED6"], "Rota": by_ed["ED7"], "Saipan": total - by_ed["ED6"] - by_ed["ED7"] - by_ed["ED4D"]}}


if __name__ == "__main__":
    data = {"guam": guam(), "usvi": usvi(), "cnmi": cnmi()}
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    print(data["usvi"]["districts"], data["cnmi"]["islands"], sum(data["guam"]["villages"].values()))
