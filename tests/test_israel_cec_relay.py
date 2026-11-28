"""The CEC relay stores only what a person's own browser received, from allowed hosts, size-limited, from this computer only."""
import json

from fastapi.testclient import TestClient

from ingestion import israel_cec_relay as relay


def entry(url="https://cdn-votes26.bechirot.gov.il/data/cities.json", body='{"a": 1}', content_type="application/json"):
    return {"url": url, "status": 200, "contentType": content_type, "body": body, "pageUrl": "https://votes26.bechirot.gov.il/"}


def test_an_allowed_response_is_stored_whole(tmp_path):
    path = relay.store(entry(), tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["body"] == '{"a": 1}'
    assert relay.summary(tmp_path)[0]["url"].endswith("cities.json")


def test_foreign_hosts_empty_bodies_binary_and_oversize_are_not_stored(tmp_path):
    assert relay.store(entry(url="https://evil.example.com/bechirot.gov.il/x.json"), tmp_path) is None
    assert relay.store(entry(url="https://notbechirot.gov.il.evil.com/x.json"), tmp_path) is None
    assert relay.store(entry(body=""), tmp_path) is None
    assert relay.store(entry(content_type="image/png"), tmp_path) is None
    assert relay.store(entry(body="x" * (relay.MAX_BODY_BYTES + 1)), tmp_path) is None
    assert list(tmp_path.glob("*.json")) == []


def test_only_the_newest_files_are_kept(tmp_path):
    for i in range(5):
        relay.store(entry(body=json.dumps({"n": i})), tmp_path)
    relay.prune(tmp_path, keep=3)
    assert len(list(tmp_path.glob("*.json"))) == 3


def test_a_har_file_is_unpacked_to_the_same_folder(tmp_path):
    har = {"log": {"entries": [
        {"request": {"url": "https://votes26.bechirot.gov.il/api/results"}, "response": {"status": 200, "content": {"mimeType": "application/json", "text": '{"votes": 5}'}}},
        {"request": {"url": "https://example.com/other.json"}, "response": {"status": 200, "content": {"mimeType": "application/json", "text": "{}"}}},
        {"request": {"url": "https://votes26.bechirot.gov.il/logo.png"}, "response": {"status": 200, "content": {"mimeType": "image/png", "text": "AAAA"}}}]}}
    path = tmp_path / "capture.har"
    path.write_text(json.dumps(har), encoding="utf-8")
    assert relay.import_har(path, tmp_path / "out") == 1


def test_base64_windows_hebrew_csv_is_preserved_for_the_common_export_parser(tmp_path):
    import base64

    from app.services.israel_cec_sources import load_relay_summary

    csv = "שם ישוב,סמל ישוב,בזב,מצביעים,פסולים,כשרים,מחל\nעיר,1,100,80,2,78,78\n"
    har = {"log": {"entries": [{"request": {"url": "https://media26.bechirot.gov.il/files/expc.csv"},
        "response": {"status": 200, "content": {"mimeType": "text/csv", "encoding": "base64", "text": base64.b64encode(csv.encode("cp1255")).decode()}}}]}}
    path = tmp_path / "capture.har"
    path.write_text(json.dumps(har), encoding="utf-8")
    assert relay.import_har(path, tmp_path / "out") == 1
    assert load_relay_summary(26, tmp_path / "out").valid_votes == 78


def test_the_endpoint_accepts_a_local_post_and_refuses_other_clients(monkeypatch):
    from app.main import app

    stored = []
    monkeypatch.setattr(relay, "store", lambda e, *a, **k: stored.append(e))
    local = TestClient(app, client=("127.0.0.1", 50000))
    assert local.post("/api/israel/relay", content=json.dumps(entry())).status_code == 204
    assert stored and stored[0]["url"].endswith("cities.json")
    remote = TestClient(app, client=("192.168.1.50", 50000))
    assert remote.post("/api/israel/relay", content=json.dumps(entry())).status_code == 403
    assert local.post("/api/israel/relay", content="not json").status_code == 400
    assert len(stored) == 1
    assert local.post("/api/israel/relay", content=json.dumps(entry()), headers={"Origin": "https://evil.example"}).status_code == 403
    assert local.post("/api/israel/relay", content=json.dumps(entry()), headers={"Origin": "null"}).status_code == 403
    assert local.post("/api/israel/relay", content=json.dumps(entry()), headers={"Origin": "https://votes26.bechirot.gov.il"}).status_code == 204
    assert stored[-1]["captureVerified"] is True


def test_the_installed_bridge_extension_may_post_but_a_web_page_or_a_malformed_extension_origin_may_not(monkeypatch):
    from app.main import app

    stored = []
    monkeypatch.setattr(relay, "store", lambda e, *a, **k: stored.append(e))
    local = TestClient(app, client=("127.0.0.1", 50000))
    extension = "chrome-extension://" + "a" * 32
    assert local.post("/api/israel/relay", content=json.dumps(entry()), headers={"Origin": extension}).status_code == 204
    assert local.post("/api/israel/relay", content=json.dumps(entry()), headers={"Origin": "chrome-extension://short"}).status_code == 403
    assert local.post("/api/israel/relay", content=json.dumps(entry()), headers={"Origin": "https://evil.example"}).status_code == 403
    remote = TestClient(app, client=("192.168.1.50", 50000))
    assert remote.post("/api/israel/relay", content=json.dumps(entry()), headers={"Origin": extension}).status_code == 403    # still this computer only
    assert len(stored) == 1
