"""Public county supplements: source integrity, honest scope, retention and maps."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from app.services import early_vote_service as svc
from ingestion import build_county_early_vote_parties as build
from ingestion import build_pdi_early_vote as pdi

FIXTURES = Path(__file__).parent / "fixtures/early_vote_parties"
NOW = datetime(2026, 10, 30, 23, tzinfo=timezone.utc)


def texas():
    return json.loads((FIXTURES / "tx_20261030.json").read_text(encoding="utf-8"))


def california():
    return json.loads((FIXTURES / "ca_pdi_20261030.json").read_text(encoding="utf-8"))


def test_texas_exact_roster_counts_and_unknown_history():
    entry = build.parse_texas(texas(), now=NOW)
    assert len(entry["counties"]) == 254
    assert entry["basis"] == "primary_history"
    harris = entry["counties"]["Harris"]
    assert harris["total"] == 819606
    assert (harris["dem"], harris["rep"], harris["ind"], harris["unknown"]) == (175518, 102921, 0, 541167)
    assert sum(c["total"] for c in entry["counties"].values()) == 6154188
    assert "Election Day" in entry["note"]


@pytest.mark.parametrize("change", ["sum", "negative", "float", "missing_county", "date", "future", "fetched"])
def test_texas_rejects_bad_or_wrong_cycle_data(change):
    doc = texas()
    if change == "sum":
        doc["total"]["dem"] += 1
    elif change == "negative":
        doc["counties"]["Harris"]["dem"] = -1
    elif change == "float":
        doc["counties"]["Harris"]["dem"] = 1.5
    elif change == "missing_county":
        del doc["counties"]["Hardin"]
    elif change == "date":
        doc["through"] = "03/03/2026"
    elif change == "future":
        doc["through"] = "11/01/2026"
    else:
        doc["fetched"] = "2026-10-29T12:00:00+00:00"
    with pytest.raises(build.ProfileError):
        build.parse_texas(doc, now=NOW)


def test_louisiana_all_parishes_reconcile_to_official_report():
    text = (FIXTURES / "la_20261029.txt").read_text(encoding="utf-8")
    entry = build.parse_louisiana_text(text, now=NOW)
    assert entry["basis"] == "registration" and entry["scope"] == "cast"
    assert len(entry["counties"]) == 64 and entry["asOfDate"] == "2026-10-29"
    assert sum(row["total"] for row in entry["counties"].values()) == 527104
    assert entry["counties"]["ACADIA"] == {"total": 4960, "dem": 1475, "rep": 2756, "ind": 729, "unknown": 0}
    for bad in [text.replace("11/03/2026", "11/05/2024"), text.replace("ACADIA-01", "ACADIA-02"),
                text.replace("207,261", "207,262"), text.replace("2,756", "2,757", 1)]:
        with pytest.raises(build.ProfileError):
            build.parse_louisiana_text(bad, now=NOW)


def test_california_uses_exact_county_counts_not_statewide_allocations():
    charts = california()
    charts[0]["data"][0]["x"] = None  # Plotly browser objects include nulls for unused axes
    entry = pdi.parse_charts(charts, "2026 General CA Ballot Tracker | State of California", now=NOW)
    assert entry["scope"] == "mail_returns" and len(entry["counties"]) == 57
    assert entry["counties"]["Los Angeles"] == {"total": 984095, "dem": 585649, "rep": 193180, "ind": 205266, "unknown": 0}
    assert sum(row["total"] for row in entry["counties"].values()) == 5009560
    assert "Trinity" not in entry["counties"]  # no invented share of the statewide remainder
    bad = california()
    bad[2]["data"][0]["customdata"][0][2] = 999999999
    with pytest.raises(build.ProfileError):
        pdi.parse_charts(bad, "2026 General CA Ballot Tracker | State of California", now=NOW)
    with pytest.raises(build.ProfileError):
        pdi.parse_charts(california(), "2024 General CA Ballot Tracker | State of California", now=NOW)


def test_failed_sources_keep_original_dates_and_counts(tmp_path):
    output = tmp_path / "profiles.json"
    old = build.parse_texas(texas(), now=NOW)
    output.write_text(json.dumps({"states": {"TX": old}}))

    def unavailable(*args, **kwargs):
        raise requests.ConnectionError("offline")

    data = build.main(only=["TX"], out=output, get=unavailable, now=NOW)
    assert data["report"]["failed"] == ["TX"]
    assert data["states"]["TX"]["counties"] == old["counties"]
    assert data["states"]["TX"]["asOfDate"] == old["asOfDate"]
    assert data["states"]["TX"]["status"] == "kept_unavailable"
    ca = pdi.parse_charts(california(), "2026 General CA Ballot Tracker | State of California", now=NOW)
    output.write_text(json.dumps({"states": {"CA": ca}}))
    data = pdi.main(out=output, loader=unavailable, now=NOW)
    assert data["report"]["failed"] == ["CA"]
    assert data["states"]["CA"]["counties"] == ca["counties"]


def test_conditional_get_and_date_regression_keep_last_good_profile(tmp_path):
    output = tmp_path / "profiles.json"
    old = {**build.parse_texas(texas(), now=NOW), "etag": '"version-1"'}
    output.write_text(json.dumps({"states": {"TX": old}}))

    class Response:
        status_code = 304
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, size):
            doc = texas()
            doc["through"] = "10/29/2026"
            yield json.dumps(doc).encode()

    response = Response()

    def get(*args, **kwargs):
        assert kwargs["headers"]["If-None-Match"] == '"version-1"'
        return response

    data = build.main(only=["TX"], out=output, get=get, now=NOW)
    assert data["states"]["TX"]["etag"] == old["etag"]
    assert data["states"]["TX"]["counties"] == old["counties"]
    response.status_code = 200
    data = build.main(only=["TX"], out=output, get=get, now=NOW)
    assert data["report"]["failed"] == ["TX"]
    assert data["states"]["TX"]["asOfDate"] == "2026-10-30"


def test_profile_attaches_without_changing_turnout_and_leaves_gaps_neutral(monkeypatch):
    entry = build.parse_texas(texas(), now=NOW)
    monkeypatch.setattr(svc, "county_party_profiles", lambda abbr: entry)
    counties = [SimpleNamespace(fips="48201", name="Harris"), SimpleNamespace(fips="48999", name="Missing")]
    raw = {"total": 953232, "dem": 0, "rep": 0, "ind": 0, "party_reported": False}
    features = [{"properties": {"fips": c.fips, "has_data": False, "cast": copy.deepcopy(raw)}} for c in counties]
    summary = svc._attach_party_profiles(features, "TX", counties)
    props = features[0]["properties"]
    assert props["has_data"] and props["leader"] == "dem"  # 66% unknown is NOT an independent victory
    assert props["margin"] == pytest.approx((175518 - 102921) / 819606)
    assert props["cast"] == raw  # different source dates/populations stay separate
    assert props["party_profile"]["unknown"] == 541167
    assert features[1]["properties"] == {"fips": "48999", "has_data": False, "cast": raw}
    assert summary["counties"] == 1 and summary["counties_total"] == 2


def test_unknown_only_and_tied_histories_do_not_make_a_false_party_leader(monkeypatch):
    entry = {"basis": "primary_history", "asOfDate": "2026-10-30", "counties": {
        "Unknown": {"total": 10, "dem": 0, "rep": 0, "ind": 0, "unknown": 10},
        "Tie": {"total": 10, "dem": 2, "rep": 2, "ind": 0, "unknown": 6}}}
    monkeypatch.setattr(svc, "county_party_profiles", lambda abbr: entry)
    counties = [SimpleNamespace(fips="48001", name="Unknown"), SimpleNamespace(fips="48003", name="Tie")]
    features = [{"properties": {"fips": c.fips, "has_data": False}} for c in counties]
    svc._attach_party_profiles(features, "TX", counties)
    assert features[0]["properties"]["has_data"] is False
    assert features[0]["properties"]["leader"] is None
    assert features[1]["properties"]["has_data"] is True
    assert features[1]["properties"]["leader"] is None
    assert features[1]["properties"]["margin"] == 0


def test_existing_party_split_and_nonparty_views_preserved(monkeypatch):
    entry = build.parse_texas(texas(), now=NOW)
    monkeypatch.setattr(svc, "county_party_profiles", lambda abbr: entry)
    props = {"fips": "48201", "has_data": True, "leader": "rep", "margin": .02, "votes_left_share": .4, "gender_cast": {"total": 55}}
    before = copy.deepcopy(props)
    assert svc._attach_party_profiles([{"properties": props}], "TX", [SimpleNamespace(fips="48201", name="Harris")]) is None
    assert props == before


def test_collector_registry_includes_daily_supplements():
    from app.services.early_vote_collector import BY_KEY, DAILY

    assert DAILY.total_seconds() == 86400
    assert BY_KEY["county_parties"].outputs == ("early_vote_county_parties.json",)
    assert BY_KEY["pdi_ca"].outputs == ("early_vote_pdi.json",)
