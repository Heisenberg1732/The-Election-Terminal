import json
from pathlib import Path

from ingestion import build_spain_outgoing as b

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data" / "spain_outgoing.json"

TABLE = """|+ Parliamentary composition in October 2026
|-
! colspan="6"| Congress of Deputies
|-
| width="1" |
| People's Parliamentary Group in the Congress
| |
| [[People's Party (Spain)|PP]]
| 137
| '''137'''
|-
| rowspan="2" |
| rowspan="2"| Socialist Parliamentary Group
| width="1" |
| [[Spanish Socialist Workers' Party|PSOE]]
| 102
| rowspan="2"| '''121'''
|-
| |
| [[Socialists' Party of Catalonia|PSC]]
| 19{{efn|a note}}
{{col-break}}
"""


def test_table_rows_carry_party_seats_and_group():
    rows = b.parse_congress_table("x\n" + TABLE)
    assert [(r["label"], r["seats"]) for r in rows] == [("PP", 137), ("PSOE", 102), ("PSC", 19)]
    assert rows[2]["group"] == "Socialist Parliamentary Group"


def test_committed_file_adds_up_to_350_and_uses_known_leaders_only():
    d = json.loads(DATA.read_text(encoding="utf-8"))
    assert sum(p["seats"] for p in d["parties"]) == d["totalSeats"] == 350
    by = {p["abbrev"]: p for p in d["parties"]}
    assert by["PP"]["leader"] == "Alberto Núñez Feijóo" and by["PSOE"]["seats"] == 102
    assert by["PSC"]["leader"] is None  # no sourced leader for PSC: none shown
