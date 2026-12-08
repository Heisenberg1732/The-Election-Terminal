"""Every poll and every aggregate of every country polling endpoint carries a 95% margin of error (wherever a sample size exists to compute it from)."""
import math

import pytest
from fastapi.testclient import TestClient

from app.api.routes_map import _attach_poll_margins
from app.main import app
from app.services import polling_service as ps

client = TestClient(app)

COUNTRY_ENDPOINTS = [
    "/api/brazil/polling/round1", "/api/france/polling/round1", "/api/israel/polling", "/api/spain/polling", "/api/bulgaria/polling/president",
    "/api/elsalvador/polling/president", "/api/elsalvador/polling/legislative", "/api/italy/polling", "/api/poland/polling", "/api/estonia/polling",
    "/api/slovakia/polling", "/api/serbia/polling", "/api/gambia/polling", "/api/australia/polling", "/api/nz/polling", "/api/legislature/finland/polling", "/api/legislature/mexico/polling",
    "/api/legislature/greece/polling", "/api/legislature/montenegro/polling", "/api/legislature/uk_ni/polling", "/api/legislature/canada_alberta/polling",
    "/api/legislature/canada_manitoba/polling", "/api/legislature/canada_pei/polling",
    "/api/president/argentina/polling", "/api/president/kenya/polling", "/api/president/guatemala/polling", "/api/president/palestine/polling",
    "/api/legislature/germany_schleswig_holstein/polling", "/api/legislature/germany_saarland/polling", "/api/legislature/germany_nordrhein_westfalen/polling",
    "/api/legislature/germany_bremen/polling", "/api/legislature/germany_niedersachsen/polling",
]


# ---- the arithmetic -----------------------------------------------------------------------------------------------------------------------------------------------
def test_average_margin_needs_a_sample_size_and_is_never_made_up():
    assert ps.equal_weight_average_margin([0.4, 0.5], [None, None]) is None
    assert ps.equal_weight_average_margin([None], [1000]) is None


def test_average_margin_of_a_single_poll_is_that_polls_own_margin():
    m = ps.equal_weight_average_margin([0.45], [1000])
    assert m["margin_of_error"] == pytest.approx(ps.poll_margin_of_error(1000))
    assert m["margin_between"] is None                                           # one poll cannot show how polls disagree


def test_average_margin_is_never_below_the_polls_typical_margin_and_grows_with_disagreement():
    agree = ps.equal_weight_average_margin([0.40, 0.40, 0.40, 0.40], [1000] * 4)
    split = ps.equal_weight_average_margin([0.30, 0.50, 0.35, 0.45], [1000] * 4)
    assert agree["margin_of_error"] >= ps.poll_margin_of_error(1000) - 1e-12
    assert split["margin_of_error"] >= agree["margin_of_error"]
    assert split["margin_between"] > 0


def test_average_margin_only_counts_polls_that_published_a_size():
    m = ps.equal_weight_average_margin([0.4, 0.5, 0.45], [800, None, 1200])
    assert m["polls"] == 2
    assert math.isfinite(m["margin_of_error"])


# ---- the response post-processor ---------------------------------------------------------------------------------------------------------------------------
def _resp():
    return {
        "available": True,
        "candidates": [{"name": "A", "avg_pct": 0.4, "n_polls": 2}, {"name": "B", "avg_pct": 0.3, "n_polls": 1}, {"name": "C", "avg_pct": 0.1, "n_polls": 1}],
        "polls": [
            {"field_end_date": "2026-10-10", "sample_size": 1000, "responses": {"A": 0.41, "B": 0.30}},
            {"field_end_date": "2026-10-01", "sample_size": None, "responses": {"A": 0.39, "C": 0.10}},
            {"field_end_date": "2026-09-01", "sample_size": 2000, "responses": {"A": 0.20, "B": 0.50}},
        ],
    }


def test_attach_margins_fills_polls_and_averages_from_the_polls_they_are_made_of():
    out = _attach_poll_margins(_resp())
    polls, cands = out["polls"], {c["name"]: c for c in out["candidates"]}
    assert polls[0]["margin_of_error"] == pytest.approx(ps.poll_margin_of_error(1000))
    assert polls[1]["margin_of_error"] is None                                   # no sample size published: no margin invented
    assert cands["A"]["margin_of_error"] is not None and "margin_detail" in cands["A"]
    assert cands["B"]["margin_of_error"] == pytest.approx(ps.poll_margin_of_error(1000))      # n_polls=1: the newest poll that includes B only
    assert cands["C"].get("margin_of_error") is None                             # its only poll has no size


def test_attach_margins_leaves_existing_margins_and_unavailable_responses_alone():
    resp = _resp()
    resp["candidates"][0]["margin_of_error"] = 0.123
    assert _attach_poll_margins(resp)["candidates"][0]["margin_of_error"] == 0.123
    assert _attach_poll_margins({"available": False}) == {"available": False}


# ---- every country endpoint -----------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("url", COUNTRY_ENDPOINTS)
def test_every_country_polling_endpoint_carries_margins(url):
    r = client.get(url)
    if r.status_code == 404:
        pytest.skip("endpoint key not configured here")
    data = r.json()
    if not data.get("available"):
        pytest.skip("no polling data for this country")
    polls = data["polls"]
    for p in polls:
        has_margin = p.get("margin_of_error") is not None
        assert has_margin or not p.get("sample_size"), (url, p["pollster"])
    newest_first = sorted(polls, key=lambda p: p.get("field_end_date") or "", reverse=True)
    for c in data["candidates"]:
        # an average is made of the newest n_polls polls that include the party/candidate; it has a margin when any of those published a sample size
        covered = [p for p in newest_first if (p.get("responses") or {}).get(c["name"]) is not None][: c.get("n_polls") or None]
        if any(p.get("sample_size") for p in covered):
            assert c.get("margin_of_error") is not None, (url, c["name"])
