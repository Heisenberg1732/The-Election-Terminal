import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app.services import spain_client

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"


def test_election_date_is_real_announced_sunday():
    # Real, independently verified fact -- see spain_client's own module
    # docstring: 2026-11-29 really is a Sunday, matching La Moncloa's own
    # real announcement text ("...el domingo 29 de noviembre").
    assert spain_client.ELECTION_DATE == date(2026, 11, 29)
    assert spain_client.ELECTION_DATE.weekday() == 6  # Monday=0 .. Sunday=6


def test_election_decree_was_verified_without_claiming_live_results():
    assert spain_client.ELECTION_STATUS == "DECREED"
    assert spain_client.DECREE_URL == "https://www.boe.es/buscar/doc.php?id=BOE-A-2026-20742"


def test_published_decree_magnitudes_cover_all_provinces_and_do_not_invent_votes():
    from ingestion.build_spain_election_results import build_results_json
    data=build_results_json()
    provinces=data['congress']['provinces']
    assert len(provinces)==52 and sum(p['seatMagnitude'] for p in provinces.values())==350
    assert all(p['votes'] is None and p['parties']==[] for p in provinces.values())
    assert spain_client.DECREE_URL in data['meta']['sourceUrls']


def test_congress_seat_math_matches_loreg():
    assert spain_client.CONGRESS_TOTAL_SEATS == 350
    assert spain_client.CONGRESS_MAJORITY_SEATS == 176
    assert spain_client.CONGRESS_CONSTITUENCY_COUNT == 52


def test_senate_seat_math_matches_loreg():
    assert spain_client.SENATE_ELECTED_SEATS_TOTAL == 209
    assert spain_client.SENATE_CONSTITUENCY_COUNT == 60


def test_poll_closes_et_has_both_real_zones():
    closes = spain_client.poll_closes_et()
    zones = {pc.timezone for pc in closes}
    assert zones == {"Europe/Madrid", "Atlantic/Canary"}


def test_poll_closes_et_canary_closes_later_than_mainland_in_absolute_terms():
    # Both real zones close at the same real LOCAL time (20:00), but the
    # Canary Islands are one real hour behind mainland Spain, so in
    # absolute (ET-converted) terms the Canary close comes LATER --
    # never inferred from the local close time alone (same real rule as
    # calendar_service.py's own split-timezone handling for US states).
    closes = {pc.timezone: pc.close_et for pc in spain_client.poll_closes_et()}
    assert closes["Atlantic/Canary"] > closes["Europe/Madrid"]


def test_all_polls_closed_false_before_the_earliest_close():
    now = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)  # before mainland's own 19:00 UTC close
    assert spain_client.all_polls_closed(now) is False


def test_all_polls_closed_false_between_the_two_real_closes():
    # Mainland closed (19:00 UTC) but the Canary Islands (20:00 UTC)
    # haven't yet -- must stay False until the LATEST real zone closes,
    # not just the first one.
    now = datetime(2026, 11, 29, 19, 30, tzinfo=timezone.utc)
    assert spain_client.all_polls_closed(now) is False


def test_all_polls_closed_true_after_the_latest_close():
    now = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)
    assert spain_client.all_polls_closed(now) is True


# ---------- real geography, built by ingestion/build_spain_boundaries.py ----------

def _load_provinces_geojson():
    path = STATIC_DATA_DIR / "spain_provinces.geojson"
    if not path.exists():
        pytest.skip("spain_provinces.geojson not built yet -- run `python -m ingestion.build_spain_boundaries`")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def test_provinces_geojson_has_exactly_52_real_congress_constituencies():
    geojson = _load_provinces_geojson()
    assert len(geojson["features"]) == spain_client.CONGRESS_CONSTITUENCY_COUNT


def test_provinces_geojson_has_no_duplicate_ids():
    geojson = _load_provinces_geojson()
    ids = [f["id"] for f in geojson["features"]]
    assert len(ids) == len(set(ids))


def test_provinces_geojson_includes_ceuta_and_melilla():
    geojson = _load_provinces_geojson()
    names = {f["properties"]["name"] for f in geojson["features"]}
    assert "Ceuta" in names
    assert "Melilla" in names


def test_provinces_geojson_excludes_non_electoral_residual_unit():
    # "Territorios no asociados a ninguna provincia" is a real IGN
    # residual geometry, not a 53rd electoral constituency -- see
    # build_spain_boundaries.py's own NON_ELECTORAL_UNIT_NAMES.
    geojson = _load_provinces_geojson()
    names = {f["properties"]["name"] for f in geojson["features"]}
    assert "Territorios no asociados a ninguna provincia" not in names


def test_provinces_geojson_preserves_real_bilingual_names():
    geojson = _load_provinces_geojson()
    names = {f["properties"]["name"] for f in geojson["features"]}
    # Real bilingual province names (confirmed live against IGN) --
    # never split/translated/guessed, see build_congress_geojson's own
    # comment.
    assert "Araba/Álava" in names
    assert "Illes Balears" in names


def test_inset_region_ids_in_map_app_js_match_the_real_geojson():
    # map_app.js's own SPAIN_INSET_REGIONS hardcodes each real province's
    # own nationalcode id (Ceuta, Melilla, Las Palmas, Santa Cruz de
    # Tenerife) so they render in their own small corner insets instead
    # of the shared mainland+Balearics fitExtent -- this guards against
    # that id list silently drifting out of sync if the geography is
    # ever rebuilt with different real ids.
    geojson = _load_provinces_geojson()
    by_id = {f["id"]: f["properties"]["name"] for f in geojson["features"]}
    expected = {
        "34185100000": "Ceuta",
        "34195200000": "Melilla",
        "34053500000": "Las Palmas",
        "34053800000": "Santa Cruz de Tenerife",
    }
    for region_id, name in expected.items():
        assert by_id.get(region_id) == name
