"""World-election portraits: inventory classes, decoding, framing, the no-write dry run, the manifest and builder guard, source scoring and identity gates (improvements.txt, WORLD ELECTION PORTRAITS).
Synthetic images and temp directories only: nothing here processes or writes the production asset directory."""
from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from ingestion import portrait_inventory as inv
from ingestion import portrait_manifest as pm
from ingestion import portrait_pipeline as pp
from ingestion import portrait_sources as ps

ROOT = Path(__file__).resolve().parent.parent


# ---- synthetic people ---------------------------------------------------------------------------------------------------------------------------------------------
def person(width=900, height=1200, *, transparent=True, body=True) -> Image.Image:
    """A head (ellipse) over shoulders (wide rounded rectangle); optionally with a long torso. Transparent background or an opaque studio blue."""
    bg = (0, 0, 0, 0) if transparent else (40, 90, 200, 255)
    im = Image.new("RGBA", (width, height), bg)
    d = ImageDraw.Draw(im)
    cx = width // 2
    d.ellipse((cx - 110, 120, cx + 110, 400), fill=(224, 172, 140, 255))                                  # head
    d.rounded_rectangle((cx - 300, 400, cx + 300, height if body else 780), radius=60, fill=(30, 40, 70, 255))   # shoulders / torso
    return im


def png_bytes(im: Image.Image, fmt="PNG") -> bytes:
    buffer = io.BytesIO()
    (im if fmt == "PNG" else im.convert("RGB")).save(buffer, format=fmt)
    return buffer.getvalue()


class FakeSegmenter(pp.Segmenter):
    """Segments by treating the studio blue as background: deterministic, no model."""

    def cutout(self, image):
        arr = np.asarray(image).copy()
        blue = (abs(arr[..., 0].astype(int) - 40) < 12) & (abs(arr[..., 2].astype(int) - 200) < 12)
        arr[blue, 3] = 0
        return Image.fromarray(arr, "RGBA")


# ---- inventory ---------------------------------------------------------------------------------------------------------------------------------------------------
def test_inventory_measures_transparency_instead_of_trusting_the_extension(tmp_path):
    real = tmp_path / "real.png"
    person().save(real)
    fake = tmp_path / "fake.png"
    Image.new("RGBA", (400, 400), (200, 100, 50, 255)).save(fake)                                         # RGBA mode, fully opaque
    jpg = tmp_path / "studio.jpg"
    person(transparent=False).convert("RGB").save(jpg)
    small = tmp_path / "small.jpg"
    Image.new("RGB", (100, 100), "red").save(small)
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    classes = {p.name: inv.analyze_file(p)["class"] for p in (real, fake, jpg, small, broken, tmp_path / "missing.png")}
    assert classes == {"real.png": "approved_cutout", "fake.png": "fake_alpha", "studio.jpg": "opaque", "small.jpg": "low_res", "broken.png": "broken", "missing.png": "broken"}


def test_inventory_collects_photo_references_from_nested_json_and_ignores_other_keys(tmp_path):
    (tmp_path / "x.json").write_text(json.dumps({"parties": [{"name": "A", "color": "#123456", "photo": "/static/images/a.png"}, {"name": "B", "photo": None}],
                                                 "other": {"logo": "/static/images/logo.png", "leader": {"name": "C", "photoUrl": "https://upload.example/c.jpg"}}}), encoding="utf-8")
    refs = inv.collect_json_refs(tmp_path)
    assert {(r["ref"], r["name"]) for r in refs} == {("/static/images/a.png", "A"), ("https://upload.example/c.jpg", "C")}


# ---- decoding and framing ----------------------------------------------------------------------------------------------------------------------------------------
def test_decode_applies_exif_orientation_and_rejects_corrupt_empty_and_oversized():
    tall = Image.new("RGB", (200, 100), "white")
    exif = Image.Exif()
    exif[0x0112] = 6                                                                                       # rotate 90 CW on display
    buffer = io.BytesIO()
    tall.save(buffer, format="JPEG", exif=exif)
    image, sha = pp.decode(buffer.getvalue())
    assert image.size == (100, 200) and len(sha) == 64
    for bad in (b"", b"garbage", b"\x00" * 100):
        with pytest.raises(pp.PortraitRejected):
            pp.decode(bad)
    with pytest.raises(pp.PortraitRejected):
        pp.decode(b"x" * (pp.MAX_BYTES + 1))


def test_true_cutout_needs_clear_background_not_just_an_alpha_mode():
    assert pp.is_true_cutout(person()) is True
    assert pp.is_true_cutout(person(transparent=False)) is False
    assert pp.is_true_cutout(Image.new("RGBA", (300, 300), (1, 2, 3, 255))) is False


def test_a_long_torso_is_framed_as_head_and_shoulders_and_an_override_wins():
    tall = person(900, 2400, body=True)
    box = pp.head_and_shoulders_box(tall)
    assert box is not None and (box[3] - box[1]) < (2400 - 120) * 0.6                                      # cut down from the full figure
    assert pp.head_and_shoulders_box(tall, (10, 20, 300, 400)) == (10, 20, 300, 400)


def test_framing_is_bottom_anchored_centred_inside_the_safe_square_and_never_stretched():
    result = pp.process(png_bytes(person()))                                                              # transparent source, no segmenter needed
    assert result.verdict == "ok", result.issues
    canvas = result.image
    assert canvas.size == pp.CANVAS
    alpha = np.asarray(canvas.getchannel("A")) > pp.ALPHA_SUBJECT
    ys, xs = np.where(alpha)
    assert ys.max() == canvas.height - 1 and ys.min() > 1                                                  # shoulders on the bottom edge, head not clipped
    assert abs((xs.min() + xs.max()) / 2 - canvas.width / 2) < 0.05 * canvas.width
    assert pp.validate_framing(canvas) == []


def test_aspect_ratio_is_preserved_when_framing():
    source = person()
    box = pp.head_and_shoulders_box(source)
    canvas = pp.frame(source, box)
    sx0, sy0, sx1, sy1 = box
    alpha = np.asarray(canvas.getchannel("A")) > pp.ALPHA_SUBJECT
    ys, xs = np.where(alpha)
    ratio_out = (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)
    ratio_in = (sx1 - sx0) / (sy1 - sy0)
    assert ratio_out == pytest.approx(ratio_in, rel=0.08)


def test_validate_framing_flags_clipped_heads_offcentre_tiny_and_opaque_canvases():
    clipped = Image.new("RGBA", pp.CANVAS, (0, 0, 0, 0))
    ImageDraw.Draw(clipped).rectangle((200, 0, 300, 255), fill=(1, 2, 3, 255))
    assert any("clipped" in i for i in pp.validate_framing(clipped))
    opaque = Image.new("RGBA", pp.CANVAS, (9, 9, 9, 255))
    assert any("transparent background" in i for i in pp.validate_framing(opaque))
    tiny = Image.new("RGBA", pp.CANVAS, (0, 0, 0, 0))
    ImageDraw.Draw(tiny).rectangle((250, 200, 262, 255), fill=(1, 2, 3, 255))
    assert any("too small" in i for i in pp.validate_framing(tiny))
    assert pp.validate_framing(Image.new("RGBA", pp.CANVAS, (0, 0, 0, 0))) == ["empty subject"]


def test_defringe_removes_the_dark_halo_from_soft_edges():
    im = Image.new("RGBA", (60, 60), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((10, 10, 50, 50), fill=(250, 220, 200, 255))
    edge = np.asarray(im).copy()
    ring = (edge[..., 3] == 0) & (np.asarray(Image.fromarray(edge).filter(__import__("PIL.ImageFilter", fromlist=["x"]).MaxFilter(3)))[..., 3] > 0)
    edge[ring] = (0, 0, 0, 120)                                                                            # soft edge contaminated with black
    cleaned = np.asarray(pp.defringe(Image.fromarray(edge, "RGBA")))
    assert cleaned[ring][:, :3].mean() > 150 and edge[ring][:, :3].mean() == 0


# ---- the pipeline's gates and the true dry run ---------------------------------------------------------------------------------------------------------------------
def test_low_resolution_and_corrupt_sources_are_rejected_and_opaque_needs_a_mask():
    small = png_bytes(Image.new("RGBA", (300, 300), (1, 2, 3, 255)))
    assert pp.process(small).verdict == "rejected"
    assert pp.process(b"nope").verdict == "rejected"
    opaque = png_bytes(person(transparent=False), "JPEG")
    assert pp.process(opaque).verdict == "needs_mask"                                                      # no session: routed to review, never an unprocessed image


def test_segmentation_unavailable_is_a_needs_mask_verdict_and_bria_is_refused():
    class Broken(pp.Segmenter):
        def cutout(self, image):
            raise pp.SegmentationUnavailable("no weights offline")

    result = pp.process(png_bytes(person(transparent=False), "JPEG"), segmenter=Broken())
    assert result.verdict == "needs_mask" and any("segmentation unavailable" in i for i in result.issues)
    with pytest.raises(pp.SegmentationUnavailable):
        pp.Segmenter("bria-rmbg")


def test_an_opaque_source_is_segmented_and_framed_with_a_fake_model(tmp_path):
    result = pp.process(png_bytes(person(transparent=False), "PNG"), segmenter=FakeSegmenter(), stage=tmp_path, name="p")
    assert result.verdict == "ok", result.issues
    assert pp.alpha_profile(Image.open(tmp_path / "p.png"))["clear"] > 0.3                              # a real transparent background was produced
    assert (tmp_path / "p_preview.png").exists()


def test_dry_run_writes_nothing_anywhere(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    before = sorted(p.name for p in tmp_path.rglob("*"))
    result = pp.process(png_bytes(person()), stage=None)
    assert result.verdict == "ok" and result.image is not None
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_recipe_key_is_stable_and_changes_with_source_override_and_model():
    a = pp.recipe_key("abc", None)
    assert a == pp.recipe_key("abc", None)
    assert len({a, pp.recipe_key("abd", None), pp.recipe_key("abc", (1, 2, 3, 4)), pp.recipe_key("abc", None, "isnet-general-use")}) == 4


def test_contact_sheet_renders_actual_display_sizes_on_party_colours():
    sheet = pp.contact_sheet(pp.process(png_bytes(person())).image)
    assert sheet.width > 1000 and sheet.height > 400


# ---- manifest and builder guard ------------------------------------------------------------------------------------------------------------------------------------
def test_legacy_registration_is_idempotent_and_protects_the_file(tmp_path):
    static = tmp_path / "static"
    folder = static / "images" / "x_candidates"
    folder.mkdir(parents=True)
    good = folder / "ann.png"
    person().save(good)
    thumb = folder / "bob.jpg"
    person(transparent=False).convert("RGB").save(thumb)
    inventory = {"assets": {"/static/images/x_candidates/ann.png": {"class": "approved_cutout", "sha256": "h"}, "/static/images/x_candidates/bob.jpg": {"class": "opaque"}}}
    manifest = {"version": 1, "assets": {}, "people": {}}
    assert pm.register_legacy(manifest, inventory) == 1 and pm.register_legacy(manifest, inventory) == 0
    assert pm.is_protected(good, manifest, static) is True and pm.is_protected(thumb, manifest, static) is False
    assert pm.approved_for(folder, "ann", "/static/images/x_candidates", manifest, static) == "/static/images/x_candidates/ann.png"
    assert pm.approved_for(folder, "bob", "/static/images/x_candidates", manifest, static) is None
    assert manifest["assets"]["/static/images/x_candidates/ann.png"]["source"].startswith("unrecorded")      # unknown provenance is stated, not invented


def test_publish_records_identity_provenance_rights_and_rolls_back(tmp_path):
    derivative = tmp_path / "Q1.png"
    person().save(derivative)
    manifest = {"version": 1, "assets": {}, "people": {}}
    base = dict(pid="Q1", names=["Ann Example"], qid="Q1", evidence="Wikidata Q1 is described as the party leader; P18 file titled with her name", source={"file_page": "https://commons/x", "title": "File:Ann.jpg"},
                rights={"license": "CC BY-SA 4.0", "author": "Someone"}, derivative=derivative, recipe={"version": "v1"}, quality={"width": 512, "height": 256})
    pm.publish(manifest, static_path="/static/images/portraits/Q1.png", previous_path="/static/images/x/ann.jpg", **base)
    assert pm.canonical_for("Ann Example", manifest) == "/static/images/portraits/Q1.png" and pm.canonical_for("Nobody", manifest) is None
    assert manifest["people"]["Q1"]["history"][0]["path"] == "/static/images/x/ann.jpg"
    assert pm.credits(manifest)[0]["license"] == "CC BY-SA 4.0"
    assert pm.rollback(manifest, "Q1") == "/static/images/x/ann.jpg"
    assert manifest["assets"]["/static/images/portraits/Q1.png"]["status"] == "rolled_back" and pm.canonical_for("Ann Example", manifest) is None


def test_person_ids_prefer_the_verified_wikidata_item_over_a_name_slug():
    assert pm.person_id("ISR", "Ann Example", "Q42") == "Q42"
    assert pm.person_id("ISR", "Ann Example") == "isr-ann_example" and pm.person_id("FIN", "Ann Example") == "fin-ann_example"      # same name, two countries: no collision


def test_shared_leader_photos_keeps_an_approved_portrait_and_skips_the_download(tmp_path, monkeypatch):
    from ingestion import build_italy_parties as italy

    monkeypatch.setattr(italy, "_api", lambda params: {"query": {"pages": {"1": {"title": "Ann Example", "thumbnail": {"source": "https://upload.example/ann.jpg"}}}}})
    monkeypatch.setattr(italy.portrait_manifest, "canonical_for", lambda name, manifest=None: "/static/images/portraits/Q1.png" if name == "Ann Example" else None)

    def refuse(*args, **kwargs):
        raise AssertionError("an approved portrait must not trigger a thumbnail download")

    monkeypatch.setattr(italy.requests, "get", refuse)
    assert italy.leader_photos({"Ann Example": "Ann Example"}, photo_dir=tmp_path) == {"Ann Example": "/static/images/portraits/Q1.png"}
    assert not list(tmp_path.glob("*"))


def test_manual_country_adapters_prefer_the_approved_cutout(monkeypatch):
    from ingestion import israel_leader_photos as il

    monkeypatch.setattr(pm, "canonical_for", lambda name, manifest=None: "/static/images/portraits/Q9.png" if name == "Benjamin Netanyahu" else None)
    assert il.photo_for("Benjamin Netanyahu") == "/static/images/portraits/Q9.png"
    assert il.photo_for("Aryeh Deri") == il.LEADER_PHOTOS["Aryeh Deri"] and il.photo_for(None) is None      # legacy fallback and the deliberate no-photo placeholder survive


# ---- source discovery and the identity/rights gates ---------------------------------------------------------------------------------------------------------------
def info(**kw) -> dict:
    base = {"title": "File:Ann Example 2024.jpg", "width": 2000, "height": 2600, "mime": "image/jpeg", "license": "CC BY-SA 4.0", "usage_terms": "", "description": "Official portrait of Ann Example"}
    return {**base, **kw}


def test_score_accepts_free_large_photos_and_flags_everything_else():
    assert ps.score(info())["acceptable"] is True
    assert ps.score(info(width=300, height=380))["acceptable"] is False                                    # too small
    assert ps.score(info(license="CC BY-NC 4.0"))["acceptable"] is False                                   # not free for this use
    assert ps.score(info(license=""))["acceptable"] is False                                               # no licence given
    assert ps.score(info(title="File:Party logo.svg", mime="image/svg+xml"))["acceptable"] is False
    assert ps.score(info(title="File:Group photo at the summit.jpg"))["acceptable"] is False
    assert ps.score(info(license="Public domain"))["acceptable"] is True
    assert "landscape" in " ".join(ps.score(info(width=2600, height=1500))["reasons"])


def test_accept_requires_a_wikidata_id_written_evidence_and_an_acceptable_file():
    good = {**info(), "url": "u", "file_page": "p", "sha1": "s", "author": "A"}
    ok = ps.accept(good, qid="Q42", identity_evidence="Wikidata Q42 is the leader; the file is its P18 image")
    assert ok["rights"]["license"] == "CC BY-SA 4.0" and ok["source"]["file_page"] == "p"
    with pytest.raises(ValueError):
        ps.accept(good, qid="", identity_evidence="Wikidata Q42 is the leader; the file is its P18 image")
    with pytest.raises(ValueError):
        ps.accept(good, qid="Q42", identity_evidence="looks right")
    with pytest.raises(ValueError):
        ps.accept(info(license="CC BY-NC 4.0"), qid="Q42", identity_evidence="Wikidata Q42 is the leader; the file is its P18 image")


class FakeResponse:
    def __init__(self, payload=None, status=200, headers=None):
        self._payload, self.status_code, self.headers = payload or {}, status, headers or {}

    def json(self):
        return self._payload


def test_shortlist_batches_p18_and_imageinfo_and_ranks_the_best_acceptable_file_first():
    calls = []

    def get(api, params, headers, timeout):
        calls.append((api, params["action"]))
        assert "TheElectionTerminal" in headers["User-Agent"] and params["maxlag"] == ps.MAXLAG
        if params["action"] == "wbgetentities":
            return FakeResponse({"entities": {"Q42": {"claims": {"P18": [{"mainsnak": {"datavalue": {"value": "Ann_small.jpg"}}}, {"mainsnak": {"datavalue": {"value": "Ann_big.jpg"}}}]}}}})
        pages = [{"title": "File:Ann small.jpg", "imageinfo": [{"url": "u1", "width": 500, "height": 600, "mime": "image/jpeg", "sha1": "a", "descriptionurl": "d1",
                                                                "extmetadata": {"LicenseShortName": {"value": "CC BY 4.0"}, "Artist": {"value": "<b>Ann</b>"}}}]},
                 {"title": "File:Ann big.jpg", "imageinfo": [{"url": "u2", "width": 3000, "height": 4000, "mime": "image/jpeg", "sha1": "b", "descriptionurl": "d2",
                                                              "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}, "Artist": {"value": "Bob"}}}]}]
        return FakeResponse({"query": {"pages": pages}})

    ranked = ps.shortlist("Q42", get=get, sleep=lambda s: None)
    assert [c["title"] for c in ranked] == ["File:Ann big.jpg", "File:Ann small.jpg"] and ranked[0]["author"] == "Bob"
    assert [a for _api, a in calls] == ["wbgetentities", "query"]                                          # one batched request per kind


def test_retry_after_and_failures_are_bounded_and_a_failure_is_not_an_empty_result():
    sleeps, answers = [], iter([FakeResponse(status=429, headers={"Retry-After": "4"}), FakeResponse({"search": [{"id": "Q1", "label": "A", "description": "politician"}]})])
    assert ps.search_people("A", get=lambda *a, **k: next(answers), sleep=sleeps.append)[0]["qid"] == "Q1" and 4.0 in sleeps
    with pytest.raises(ps.SourceError):
        ps.search_people("A", get=lambda *a, **k: FakeResponse(status=503), sleep=lambda s: None)


def test_negative_cache_expires_and_review_queue_is_idempotent(tmp_path):
    cache = tmp_path / "neg.json"
    now = datetime(2026, 10, 27, tzinfo=timezone.utc)
    assert ps.is_negative("ISR|Nobody", path=cache, now=now) is False
    ps.remember_negative("ISR|Nobody", path=cache, now=now)
    assert ps.is_negative("ISR|Nobody", path=cache, now=now + timedelta(days=1)) is True
    assert ps.is_negative("ISR|Nobody", path=cache, now=now + timedelta(days=ps.NEGATIVE_TTL_DAYS + 1)) is False
    queue = tmp_path / "queue.json"
    candidate = {**info(), "url": "u", "assessment": ps.score(info())}
    ps.queue_for_review("Ann Example", "ISR", "Q42", [candidate], path=queue)
    ps.queue_for_review("Ann Example", "ISR", "Q42", [candidate], path=queue)
    entries = json.loads(queue.read_text(encoding="utf-8"))["entries"]
    assert list(entries) == ["ISR|Ann Example"] and entries["ISR|Ann Example"]["status"] == "needs_review"


def test_download_honours_the_size_cap_and_falls_back_once_when_refused():
    class Big:
        status_code = 200
        headers: dict = {}

        def iter_content(self, n):
            yield b"x" * 600
            yield b"x" * 600

    with pytest.raises(ps.SourceError):
        ps.download("u", get=lambda *a, **k: Big(), limit=1000, sleep=lambda s: None, fallback=None)
    refused = type("R", (), {"status_code": 429, "headers": {}})()
    assert ps.download("u", get=lambda *a, **k: refused, sleep=lambda s: None, fallback=lambda url, limit: b"bytes") == b"bytes"
    assert ps.thumb_url("File:Ann Example.jpg", 800).endswith("Special:FilePath/Ann_Example.jpg?width=800")


# ---- the real, published assets (integrity only: never processed here) -----------------------------------------------------------------------------------------------
def test_every_approved_manifest_asset_exists_is_a_real_cutout_and_matches_its_recorded_hash():
    manifest = pm.load()
    people = [p for p in manifest["people"].values() if p.get("canonical")]
    assert people, "the pilot portraits should be published"
    for person_entry in people:
        path = ROOT / "app" / "static" / person_entry["canonical"].removeprefix("/static/")
        assert path.exists(), person_entry["canonical"]
        analysis = inv.analyze_file(path)
        assert analysis["class"] == "approved_cutout" and analysis["sha256"] == manifest["assets"][person_entry["canonical"]]["sha256"]
        assert person_entry["identity"]["verified"] and person_entry["rights"]["license"] and person_entry["source"]["file_page"]


# ---- backfill: reference upgrades ----------------------------------------------------------------------------------------------------------------------------
def test_upgrade_refs_rewrites_only_photo_keys_and_keeps_query():
    data = {"a": [{"photo": "/static/images/x/old.jpg?v=3", "name": "/static/images/x/old.jpg"}], "photo": "/static/images/x/other.jpg"}
    out, changed = pm.upgrade_refs(data, {"/static/images/x/old.jpg": "/static/images/x/old_cut.png"})
    assert changed == 1
    assert out["a"][0]["photo"] == "/static/images/x/old_cut.png?v=3"
    assert out["a"][0]["name"] == "/static/images/x/old.jpg"            # only photo-like keys are touched
    assert out["photo"] == "/static/images/x/other.jpg"


def test_upgrade_refs_without_upgrades_is_a_noop():
    data = {"photo": "/static/images/x/old.jpg"}
    assert pm.upgrade_refs(data, {}) == (data, 0)


def test_upgrade_target_files_exist_and_are_cutouts():
    manifest = pm.load()
    for old, new in manifest.get("upgrades", {}).items():
        path = pm.STATIC / new.removeprefix("/static/")
        assert path.exists(), new
        assert manifest["assets"][new]["status"] == "approved"
        assert pp.is_true_cutout(Image.open(path).convert("RGBA")), new
