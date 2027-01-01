"""The kept data answers (app/services/response_cache.py): never older than the database, never another election year's, and out of the way of tests."""
import sqlite3

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.services import response_cache


def _site(tmp_path):
    database = tmp_path / "votes.db"
    with sqlite3.connect(database) as db:
        db.execute("create table votes (n integer)")
        db.execute("insert into votes values (1)")
    now = [0.0]
    store = response_cache.ResponseCache(max_age=15, now=lambda: now[0])
    made = []
    app = FastAPI()
    app.add_middleware(response_cache.ResponseCacheMiddleware, store=store)

    @app.get("/api/states.geojson")
    def states(request: Request):
        with sqlite3.connect(database) as db:
            votes = db.execute("select sum(n) from votes").fetchone()[0]
        made.append(request.headers.get("x-election-year"))
        return {"votes": votes, "year": request.headers.get("x-election-year")}

    @app.get("/api/other")
    def other():
        made.append("other")
        return {}

    store.enable(str(database))

    def commit():
        db = sqlite3.connect(database)
        db.execute("insert into votes values (1)")
        db.commit()
        db.close()

    return app, TestClient(app), made, commit, now, store


def test_an_answer_is_kept_until_the_database_changes_or_it_is_old(tmp_path):
    app, client, made, commit, now, store = _site(tmp_path)
    first = client.get("/api/states.geojson")
    assert client.get("/api/states.geojson").json() == first.json() == {"votes": 1, "year": None}
    assert len(made) == 1
    commit()
    assert client.get("/api/states.geojson").json()["votes"] == 2          # a pushed result is on the very next answer
    assert len(made) == 2
    now[0] = 16.0                                                          # polls can close with nothing written
    client.get("/api/states.geojson")
    assert len(made) == 3
    store.disable()


def test_a_commit_while_an_answer_is_being_made_is_not_hidden_by_it(tmp_path):
    app, client, made, commit, now, store = _site(tmp_path)
    make = store.entry

    def commit_first(stamp, headers, body):                                # a result lands after the handler has read, before the copy is kept
        commit()
        store.entry = make
        return make(stamp, headers, body)

    store.entry = commit_first
    assert client.get("/api/states.geojson").json()["votes"] == 1
    assert client.get("/api/states.geojson").json()["votes"] == 2          # the copy made across the commit is not handed out again
    store.disable()


def test_each_election_year_and_address_has_its_own_answer(tmp_path):
    app, client, made, commit, now, store = _site(tmp_path)
    assert client.get("/api/states.geojson", headers={"X-Election-Year": "2027"}).json()["year"] == "2027"
    assert client.get("/api/states.geojson", headers={"X-Election-Year": "2028"}).json()["year"] == "2028"
    assert "X-Election-Year" in client.get("/api/states.geojson").headers["vary"]
    client.get("/api/other")
    client.get("/api/other")
    assert made.count("other") == 2                                        # only the listed addresses are kept
    store.disable()


def test_a_browser_holding_the_answer_downloads_nothing(tmp_path):
    app, client, made, commit, now, store = _site(tmp_path)
    tag = client.get("/api/states.geojson").headers["etag"]
    again = client.get("/api/states.geojson", headers={"If-None-Match": tag})
    assert again.status_code == 304 and not again.content
    commit()
    changed = client.get("/api/states.geojson", headers={"If-None-Match": tag})
    assert changed.status_code == 200 and changed.json()["votes"] == 2 and changed.headers["etag"] != tag
    assert changed.headers["cache-control"] == "no-cache"
    store.disable()


def test_nothing_is_kept_when_a_test_replaced_the_database_or_before_start(tmp_path):
    app, client, made, commit, now, store = _site(tmp_path)
    app.dependency_overrides[len] = len
    client.get("/api/states.geojson")
    client.get("/api/states.geojson")
    assert len(made) == 2
    app.dependency_overrides.clear()
    store.disable()
    client.get("/api/states.geojson")
    client.get("/api/states.geojson")
    assert len(made) == 4
    assert not response_cache.cache.enabled                                # only the running server switches it on


def test_every_kept_address_is_one_the_site_serves():
    from app.main import app

    served = [path.replace("{fips}", "48").replace("{chamber}", "upper").replace("{office_type}", "HOUSE") for path in app.openapi()["paths"]]
    kept = [path for path in served if response_cache.CACHEABLE_PATH_RE.match(path)]
    for wanted in ("/api/states.geojson", "/api/states/statuses.json", "/api/state/48/counties.geojson", "/api/state/48/districts.geojson",
                   "/api/state-legislative/control", "/api/world/poll-closes"):
        assert wanted in kept
    assert "/api/world/us-election-summary" not in kept                    # it keeps its own figure
