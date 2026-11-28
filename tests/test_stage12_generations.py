"""Stage 12 of CODEBASE_AUDIT.md (A23): multi-file data generations with one atomic activation, last-good rollback and interrupted-publish safety."""
import json
import os
import threading
import time

import pytest

from app.services import data_generations as dg
from app.services.data_generations import GenerationStore, PublishError


@pytest.fixture()
def store(tmp_path):
    return GenerationStore(tmp_path / "data")


def pair(tag):
    return {"geo.geojson": {"type": "FeatureCollection", "features": [], "generation_tag": tag}, "results.json": {"generation_tag": tag, "votes": 1}}


def test_publish_activates_the_whole_set_and_snapshot_reads_one_generation(store):
    first = store.publish("vn", pair("A"))
    second = store.publish("vn", pair("B"))
    assert first != second and store.active("vn")["generation"] == second and store.active("vn")["previous"] == first
    snap = store.snapshot("vn")
    assert snap.read_json("geo.geojson")["generation_tag"] == snap.read_json("results.json")["generation_tag"] == "B"
    store.publish("vn", pair("C"))
    assert snap.read_json("results.json")["generation_tag"] == "B"                    # a snapshot keeps reading its own generation after a newer activation


def test_a_failed_publish_leaves_the_last_good_generation_active_and_no_debris(store):
    good = store.publish("vn", pair("good"))

    def reject(parsed):
        raise ValueError("feature count dropped to zero")

    with pytest.raises(PublishError, match="feature count"):
        store.publish("vn", pair("bad"), validate=reject)
    with pytest.raises(PublishError, match="not valid JSON"):
        store.publish("vn", {"geo.geojson": b"{not json", "results.json": {"x": 1}})
    assert store.active("vn")["generation"] == good
    assert store.generations("vn") == [good]
    assert not list((store.base / "vn").glob(".staging-*"))
    assert store.snapshot("vn").read_json("results.json")["generation_tag"] == "good"


def test_an_interruption_between_writing_files_does_not_activate_a_partial_set(store, monkeypatch):
    good = store.publish("vn", pair("good"))
    real = type(store.base).write_bytes
    calls = []

    def crash_on_second(self, data):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(self, data)

    monkeypatch.setattr(type(store.base), "write_bytes", crash_on_second)
    with pytest.raises(OSError):
        store.publish("vn", pair("interrupted"))
    monkeypatch.undo()
    assert store.active("vn")["generation"] == good and store.generations("vn") == [good]
    assert not list((store.base / "vn").glob(".staging-*"))


def test_an_interruption_before_the_manifest_replace_keeps_the_old_generation(store, monkeypatch):
    good = store.publish("vn", pair("good"))
    real_replace = os.replace

    def fail_on_manifest(src, dst):
        if str(dst).endswith("ACTIVE.json"):
            raise OSError("crash at activation")
        return real_replace(src, dst)

    monkeypatch.setattr(dg.os, "replace", fail_on_manifest)
    with pytest.raises(OSError):
        store.publish("vn", pair("never active"))
    monkeypatch.undo()
    assert store.active("vn")["generation"] == good
    assert store.snapshot("vn").read_json("geo.geojson")["generation_tag"] == "good"           # readers still get the complete old set


def test_concurrent_readers_never_observe_a_mixture(store):
    store.publish("vn", pair(0))
    stop = threading.Event()
    mixed, reads, errors = [], [0], []

    def reader():
        while not stop.is_set():
            try:
                snap = store.snapshot("vn")
                a, b = snap.read_json("geo.geojson")["generation_tag"], snap.read_json("results.json")["generation_tag"]
                reads[0] += 1
                if a != b:
                    mixed.append((a, b))
            except Exception as exc:                                                            # a missing file would be a pruned-too-early generation
                errors.append(repr(exc))

    threads = [threading.Thread(target=reader, daemon=True) for _ in range(4)]
    for t in threads:
        t.start()
    try:
        for n in range(1, 40):
            store.publish("vn", pair(n))
        time.sleep(0.05)
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=10)
    assert mixed == [] and errors == [] and reads[0] > 50
    assert len(store.generations("vn")) <= dg.KEEP_GENERATIONS


def test_rollback_reactivates_the_previous_generation(store):
    a = store.publish("vn", pair("A"))
    store.publish("vn", pair("B"))
    assert store.rollback("vn") == a
    assert store.snapshot("vn").read_json("results.json")["generation_tag"] == "A"
    with pytest.raises(PublishError):
        store.rollback("vn")                                                                    # nothing older is recorded now
    with pytest.raises(PublishError):
        GenerationStore(store.data_root).rollback("never-published")


def test_resolve_serves_active_files_and_reflects_new_activations(store):
    assert store.resolve("geo.geojson") is None                                                # nothing published: callers fall back to the plain file
    store.publish("vn", pair("A"))
    path, generation, digest = store.resolve("geo.geojson")
    assert json.loads(path.read_text(encoding="utf-8"))["generation_tag"] == "A" and len(digest) == 64
    newer = store.publish("vn", pair("B"))
    path2, generation2, digest2 = store.resolve("geo.geojson")
    assert generation2 == newer and digest2 != digest and json.loads(path2.read_text(encoding="utf-8"))["generation_tag"] == "B"
    assert store.resolve("unrelated.json") is None


def test_old_generations_are_pruned_but_the_active_and_previous_survive(store):
    ids = [store.publish("vn", pair(n)) for n in range(8)]
    left = store.generations("vn")
    assert len(left) == dg.KEEP_GENERATIONS and ids[-1] in left and ids[-2] in left


def test_an_abandoned_staging_directory_is_cleaned_by_the_next_publish(store):
    store.publish("vn", pair("A"))
    old = store.base / "vn" / ".staging-old"
    old.mkdir()
    (old / "x.json").write_text("{}", encoding="utf-8")
    past = time.time() - dg.STAGING_MAX_AGE_SECONDS - 10
    os.utime(old, (past, past))
    fresh = store.base / "vn" / ".staging-fresh"                                                # a publish in progress elsewhere is left alone
    fresh.mkdir()
    store.publish("vn", pair("B"))
    assert not old.exists() and fresh.exists()


@pytest.mark.parametrize("bad", ["../escape.json", "/abs.json", ".hidden/x.json", "a/../../b.json"])
def test_paths_cannot_escape_the_generation(store, bad):
    with pytest.raises(ValueError):
        store.publish("vn", {bad: {"x": 1}})
    with pytest.raises(ValueError):
        store.publish("../evil", {"x.json": {}})


# ---- wiring: the web server, server-side readers and the builder helper -----------------------------------------------------------------------------------------
@pytest.fixture()
def served(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    store = GenerationStore(tmp_path / "data")
    monkeypatch.setattr(dg, "_DEFAULT", store)
    return store, TestClient(app)


def test_static_data_is_served_from_the_active_generation_with_validators(served):
    store, client = served
    store.publish("zz", {"zz_geo.geojson": {"v": "A"}, "zz_results.json": {"v": "A"}})
    r = client.get("/static/data/zz_results.json")
    assert r.status_code == 200 and r.json() == {"v": "A"} and r.headers["x-data-generation"] and r.headers["cache-control"] == "no-cache"
    assert client.get("/static/data/zz_results.json", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    store.publish("zz", {"zz_geo.geojson": {"v": "B"}, "zz_results.json": {"v": "B"}})
    after = client.get("/static/data/zz_results.json")
    assert after.json() == {"v": "B"} and after.headers["etag"] != r.headers["etag"] and after.headers["x-data-generation"] != r.headers["x-data-generation"]
    store.rollback("zz")
    assert client.get("/static/data/zz_geo.geojson").json() == {"v": "A"}


def test_unpublished_files_still_come_from_the_plain_static_directory(served):
    _store, client = served
    response = client.get("/static/data/legislative_manifest.json")
    assert response.status_code == 200 and "x-data-generation" not in response.headers


def test_the_generations_directory_is_never_served(served):
    store, client = served
    store.publish("zz", {"zz_results.json": {"v": 1}})
    generation = store.active("zz")["generation"]
    assert client.get(f"/static/data/.generations/zz/{generation}/zz_results.json").status_code == 404
    assert client.get("/static/data/.generations/zz/ACTIVE.json").status_code == 404


def test_server_side_static_json_reads_use_the_active_generation(served, monkeypatch):
    from app.api import routes_map

    store, _client = served
    store.publish("zz", {"zz_results.json": {"v": "gen"}})
    assert routes_map._load_static_json("zz_results.json") == {"v": "gen"}


def test_publish_generation_helper_writes_the_compatibility_copies_and_keeps_the_old_set_on_failure(tmp_path):
    from ingestion.atomic_write import publish_generation

    data = tmp_path / "data"
    publish_generation(data, "vn", {"a.json": {"v": 1}, "b.json": {"v": 1}, "LICENSE.txt": "MIT"})
    assert json.loads((data / "a.json").read_text(encoding="utf-8")) == {"v": 1} and (data / "LICENSE.txt").read_text(encoding="utf-8") == "MIT"

    def reject(parsed):
        raise ValueError("counts disagree")

    with pytest.raises(PublishError):
        publish_generation(data, "vn", {"a.json": {"v": 2}, "b.json": {"v": 2}}, validate=reject)
    assert json.loads((data / "a.json").read_text(encoding="utf-8")) == {"v": 1}                  # neither the generation nor the plain files changed
    assert GenerationStore(data).snapshot("vn").read_json("b.json") == {"v": 1}


# ---- release inventory (A25) -----------------------------------------------------------------------------------------------------------------------------------
def test_every_data_file_the_page_lists_exists_and_the_inventory_covers_the_directory():
    from ingestion import static_data_inventory as inv

    inventory = inv.build_inventory()
    assert inventory["template_files_missing"] == []                    # a release missing one of these would break a country map
    on_disk = {p.relative_to(inv.DATA).as_posix() for p in inv.DATA.rglob("*") if p.is_file() and ".generations" not in p.parts}
    assert {f["path"] for f in inventory["files"]} == on_disk and inventory["totals"]["files"] == len(on_disk)
    assert all(len(f["sha256"]) == 64 for f in inventory["files"])
    licensed = [f for f in inventory["files"] if f["path"].endswith("_LICENSE.txt")]
    assert all(f["is_license_or_source_note"] for f in licensed)       # license notices sit beside the data they cover and are recognised as such
