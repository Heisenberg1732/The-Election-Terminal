"""The CEC export pickup: only expc/expb csv files, only real counts, only newer ones, with a manifest the importer verifies."""
import json
import os

from app.services import israel_cec_downloads as dl
from ingestion import israel_cec_import as imp

HEADER = "סמל ועדה,שם ישוב,סמל ישוב,בזב,מצביעים,פסולים,כשרים,מחל,דרך\n"
WIKI = """=== Submitted parties ===
{| class="wikitable"
|-
| [[Likud]]
| {{Script/Hebrew|מחל}}
|-
| [[Yashar]]
| {{Script/Hebrew|דרך}}
|}
=== Next ===
"""


def put(directory, name, body, header=HEADER, mtime=None):
    path = directory / name
    path.write_text(header + body, encoding="utf-8-sig")
    if mtime:
        os.utime(path, (mtime, mtime))
    (directory / (name + ".json")).write_text(json.dumps({"election": 26, "sourceUrl": "https://media26.bechirot.gov.il/files/expc.csv"}), encoding="utf-8")
    return path


def test_only_the_two_export_names_are_candidates(tmp_path):
    for name in ("expc.csv", "expb.csv", "expc (1).csv", "EXPC (12).csv", "notes.csv", "expc.csv.crdownload", "my_expc.csv", "expc.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert sorted(p.name for p in dl.candidates(tmp_path)) == ["EXPC (12).csv", "expb.csv", "expc (1).csv", "expc.csv"]


def test_a_header_only_export_is_ignored(tmp_path):
    downloads, manual = tmp_path / "d", tmp_path / "m"
    downloads.mkdir()
    put(downloads, "expc.csv", "")
    assert dl.sync_once(downloads, manual) is None and not manual.exists()


def test_a_real_count_is_taken_with_a_manifest_that_the_importer_accepts(tmp_path):
    downloads, manual = tmp_path / "d", tmp_path / "m"
    downloads.mkdir()
    put(downloads, "expc.csv", "1,עיר א,1,500,300,10,290,200,90\n1,עיר ב,2,300,200,0,200,50,150\n")
    stored = dl.sync_once(downloads, manual)
    assert stored and stored.startswith("expc_")
    meta = json.loads((manual / "manifest.json").read_text(encoding="utf-8"))["files"][stored]
    assert meta["election"] == 26 and meta["grain"] == "locality" and meta["validVotes"] == 490 and meta["sourceUrl"].endswith("/expc.csv")
    summary = imp.load_manual_summary(WIKI, manual)
    assert summary.valid_votes == 490 and summary.votes_by_party_name == {"Likud": 250, "Yashar": 240} and summary.source_info["manifest"] is True


def test_the_same_file_is_not_taken_twice_and_an_older_download_does_not_replace_a_newer_one(tmp_path):
    downloads, manual = tmp_path / "d", tmp_path / "m"
    downloads.mkdir()
    put(downloads, "expc.csv", "1,עיר א,1,500,300,10,290,200,90\n", mtime=2_000_000_000)
    assert dl.sync_once(downloads, manual)
    assert dl.sync_once(downloads, manual) is None                                      # identical content
    put(downloads, "expc (1).csv", "1,עיר א,1,500,100,10,90,50,40\n", mtime=1_900_000_000)   # an OLDER download: ignored
    (downloads / "expc.csv").unlink()
    assert dl.sync_once(downloads, manual) is None
    put(downloads, "expc (2).csv", "1,עיר א,1,500,400,10,390,250,140\n", mtime=2_100_000_000)  # a newer one: taken
    assert dl.sync_once(downloads, manual)
    assert imp.load_manual_summary(WIKI, manual).valid_votes == 390


def test_a_bad_file_does_not_replace_the_last_good_import(tmp_path):
    downloads, manual = tmp_path / "d", tmp_path / "m"
    downloads.mkdir()
    put(downloads, "expc.csv", "1,עיר א,1,500,300,10,290,200,90\n", mtime=2_000_000_000)
    dl.sync_once(downloads, manual)
    put(downloads, "expc (1).csv", "1,עיר א,1,500,300,50,290,200,90\n", mtime=2_100_000_000)  # valid + invalid more than cast: rejected
    assert dl.sync_once(downloads, manual) is None
    assert imp.load_manual_summary(WIKI, manual).valid_votes == 290


def test_filename_alone_does_not_confirm_an_election_or_source(tmp_path):
    downloads, manual = tmp_path / "d", tmp_path / "m"
    downloads.mkdir()
    path = put(downloads, "expc.csv", "1,עיר א,1,500,300,10,290,200,90\n")
    path.with_name(path.name + ".json").unlink()
    assert dl.sync_once(downloads, manual) is None
    assert not manual.exists()


def test_download_time_is_not_presented_as_source_publication_time(tmp_path):
    downloads, manual = tmp_path / "d", tmp_path / "m"
    downloads.mkdir()
    put(downloads, "expc.csv", "1,עיר א,1,500,300,10,290,200,90\n")
    stored = dl.sync_once(downloads, manual)
    info = json.loads((manual / "manifest.json").read_text())["files"][stored]
    assert info["asOf"] is None and info["retrievedAt"] and info["electionVerified"]
