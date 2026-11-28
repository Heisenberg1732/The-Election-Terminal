"""2027 United Kingdom map (Northern Ireland Assembly), the 2027 shell borders and the "Candidate (ABBR)" label standard."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
JS = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")


def test_northern_ireland_assembly_data():
    units = json.loads((DATA / "leg_uk_ni_units.geojson").read_text(encoding="utf-8"))["features"]
    assert len(units) == 18 and all(len(f["properties"]["members"]) == 5 for f in units)         # 18 constituencies x 5 MLAs
    parties = json.loads((DATA / "leg_uk_ni_parties.json").read_text(encoding="utf-8"))["parties"]
    assert sum(p["outgoingSeats"] for p in parties) == 90
    assert {p["abbr"] for p in parties if p["abbr"]} >= {"SF", "DUP", "UUP", "SDLP", "TUV", "PBP"} and all(p["leader"] for p in parties if p["name"] != "Independent")
    ev = next(e for e in json.loads((DATA / "legislative_manifest.json").read_text(encoding="utf-8"))["events"] if e["key"] == "uk_ni")
    assert ev["parent"] == "GBR" and ev["dateStatus"] == "deadline" and ev["date"] is None and ev["seatsContested"] == 90      # a deadline is never presented as a date


def test_uk_2027_keeps_both_sidebars_and_opens_the_assembly_from_a_button():
    assert "national-shell-sidebars" in CSS and "#uk27-office-toggle" in CSS
    assert "function renderShellElectionButtons" in JS and 'renderShellElectionButtons("GBR")' in JS


def test_2026_election_borders_are_not_bold_on_the_2027_maps():
    line = {k: next(l for l in JS.split("\n") if l.lstrip().startswith(f"{k}: {{ key: \"shell2027")) for k in ("CAN", "DEU")}
    assert "canada2027EventFor" in line["CAN"] and "hasData" in line["CAN"]            # bold only where a 2027 election exists
    assert "hasData" not in line["DEU"] and "GERMANY_STATE_ELECTION_DATA" not in line["DEU"]


def test_candidate_labels_are_name_then_party_abbreviation():
    assert "function candidateLabelWithParty" in JS and "function partyShortLabel" in JS
    for fn in ("franceCandidateRowHtml", "elsalvadorCandidateRowHtml", "mongoliaCandidateRowHtml", "presidentialCandidateRowHtml", "russiaCandidateRowHtml"):
        body = JS[JS.index(f"function {fn}"): JS.index(f"function {fn}") + 1800]
        assert "candidateLabelWithParty(" in body, fn
    assert '"national rally": "RN"' in JS and '"sudan people\'s liberation movement": "SPLM"' in JS


def test_candidate_rows_carry_no_full_party_name_underneath():
    for fn, banned in (("franceCandidateRowHtml", "note: c.party"), ("mongoliaCandidateRowHtml", "c.party, c.note"), ("elsalvadorCandidateRowHtml", "${c.party} · running"),
                       ("bulgariaCandidateRowHtml", "${c.nominatedBy}")):
        body = JS[JS.index(f"function {fn}"): JS.index(f"function {fn}") + 1200]
        assert banned not in body, fn
    assert 'note: c.party' not in JS[JS.index("function ausCandidateRowsHtml"): JS.index("function ausCandidateRowsHtml") + 700]
