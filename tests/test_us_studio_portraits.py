"""Identity collisions and reviewed-photo preservation for the U.S. backfill."""
import pytest

from ingestion import portrait_manifest as pm
from ingestion.us_studio_portraits import matching_members, studio_crop_box, save_framed, studio_issues, publication_rows, photo_year, photo_recency, protect_face_foreground, face_alpha_issues
from ingestion.us_studio_portraits import source_review_approved


def test_outdoor_portrait_requires_even_lighting_and_an_exact_reviewed_source():
    group = {"sha256": "a" * 64}
    review = {"source_sha256": group["sha256"], "portrait_suitable": True,
              "lighting_consistent": True, "capture_setting": "posed_outdoor"}
    assert source_review_approved(group, review)
    for change in [{"lighting_consistent": False}, {"portrait_suitable": False},
                   {"source_sha256": "b" * 64}, {"capture_setting": "unknown"}]:
        assert not source_review_approved(group, {**review, **change})
    assert not source_review_approved(group, {**review, "formal_indoor": True, "lighting_consistent": False})
    assert source_review_approved(group, {"source_sha256": group["sha256"], "formal_indoor": True})


def test_evenly_lit_outdoor_photo_is_protected_without_claiming_a_studio_setting():
    url = "/static/images/portrait.png"
    asset = {"status": "approved", "studio_approved": False, "portrait_approved": True,
             "capture_setting": "posed_outdoor", "photographic": True}
    manifest = {"assets": {url: asset}}
    assert pm.is_verified_portrait(url, manifest)
    assert pm.is_verified_studio_photo(url, manifest)
    asset["photographic"] = False
    assert not pm.is_verified_portrait(url, manifest)


@pytest.mark.parametrize("date,expected", [("2025-04-22", 2025), ("14:53, 4 November 2021", 2021),
                                           ("2017-09-29", 2017), (None, None), ("unknown", None)])
def test_recency_uses_the_photo_date_instead_of_assuming_it_is_current(date, expected):
    assert photo_year(date) == expected


def test_recency_distinguishes_newer_photographs_within_the_same_year():
    assert photo_recency("2025-12-04") > photo_recency("2025-01-23")
    assert photo_recency("14:53, 4 November 2021") == (2021, 11, 4)
    assert photo_recency("2025") < photo_recency("2025-04-22")
    assert photo_recency("unknown") is None
    assert photo_recency("31 December 2024, 21:22:35 (18 November 2024, according to Exif data)") == (2024, 11, 18)


def member(name="John Conyers, Jr.", state="MI", party="Democrat"):
    return {"id": {"bioguide": "C000714"}, "name": {"first": "John", "last": "Conyers", "official_full": name},
            "terms": [{"type": "rep", "state": state, "party": party, "end": "2027-01-03", "district": 13}]}


def candidate(name="John Conyers, Jr.", state="MI", party="DEM"):
    return {"name": name, "state": state, "party": party}


def test_congress_photo_is_not_assigned_to_a_different_generation():
    assert matching_members(candidate("John Conyers III"), {("MI", "conyers"): [member()]}) == []


def test_candidate_suffix_cannot_be_inferred_from_parent_with_unsuffixed_name():
    item = member("John Conyers")
    assert matching_members(candidate("John Conyers Jr."), {("MI", "conyers"): [item]}) == []


def test_separate_government_suffix_field_is_respected():
    item = member("John Conyers")
    item["name"]["suffix"] = "Jr."
    assert matching_members(candidate("John Conyers Jr."), {("MI", "conyers"): [item]}) == [item]


def test_news_headshot_sync_cannot_replace_reviewed_studio_photo(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from ingestion import sync_nbc_headshots as sync

    portrait = "/static/images/portraits/us_studio/reviewed.png"
    row = SimpleNamespace(id=999999, withdrawn=False, photo_url=portrait)
    monkeypatch.setattr(sync.nbc_client, "is_real_headshot", lambda url: True)
    monkeypatch.setattr(sync.nbc_client, "match_candidate", lambda call, active: row)
    monkeypatch.setattr(sync, "is_verified_studio_photo", lambda url: url == portrait)
    downloader = Mock(side_effect=AssertionError("Reviewed portraits must not be downloaded over"))
    monkeypatch.setattr(sync, "_download", downloader)
    database = Mock()
    stats = {}
    sync._process_race(database, SimpleNamespace(candidates=[row], office=SimpleNamespace(type=SimpleNamespace(value="OTHER_STATEWIDE"))),
                       [SimpleNamespace(headshot_url="https://example.com/opaque.png")], False, stats, False)
    assert row.photo_url == portrait
    assert stats["preserved_studio"] == 1
    downloader.assert_not_called()
    database.commit.assert_not_called()


def test_matching_officeholder_still_needs_state_and_party_evidence():
    item = member()
    assert matching_members(candidate(), {("MI", "conyers"): [item]}) == [item]
    assert matching_members(candidate(state="OH"), {("MI", "conyers"): [item]}) == []
    assert matching_members(candidate(party="REP"), {("MI", "conyers"): [item]}) == []


def test_conflicting_middle_names_are_rejected():
    item = member("John Alan Conyers")
    item["name"]["middle"] = "Alan"
    assert matching_members(candidate("John Brian Conyers"), {("MI", "conyers"): [item]}) == []


def test_unrelated_minor_party_candidate_is_not_assigned_major_party_portrait():
    assert matching_members(candidate(party="LIB"), {("MI", "conyers"): [member()]}) == []


def test_neck_and_clothing_removed_by_mask_is_a_review_failure():
    from PIL import Image, ImageDraw
    portrait = Image.new("RGBA", (512, 256), (0, 0, 0, 0))
    ImageDraw.Draw(portrait).ellipse((190, 20, 322, 200), fill=(110, 75, 40, 255))
    assert any("Neck/shoulders" in issue for issue in studio_issues(portrait))


def test_fec_identifier_can_confirm_retired_federal_candidate_but_not_state_namesake():
    person = member()
    person["id"]["fec"] = ["H0MI13001"]
    federal = {**candidate(), "id": 1, "office": "HOUSE", "identity_status": "biography_review_required"}
    state = {**candidate(), "id": 2, "office": "STATE_LEG_LOWER", "identity_status": "biography_review_required"}
    group = {"member": person, "approval": {}, "rows": [federal, state]}
    assert [r["id"] for r in publication_rows(group, {1: "H0MI13001", 2: "H0MI13001"})] == [1]


def test_same_named_state_officeholder_is_not_automatically_the_congressional_person():
    person = {"id": {"fec": ["H2CA42041"]}, "name": {"first": "Robert", "last": "Garcia", "official_full": "Robert Garcia"},
              "terms": [{"type": "rep", "state": "CA", "party": "Democrat", "district": 42, "end": "2027-01-03"}]}
    row = {"id": 10, "name": "Robert Garcia", "state": "CA", "party": "DEM", "office": "STATE_LEG_LOWER", "identity_status": "biography_review_required"}
    assert publication_rows({"member": person, "approval": {}, "rows": [row]}, {}) == []


@pytest.mark.parametrize("change", [{"status": "withdrawn"}, {"studio_approved": False}, {"photographic": False}])
def test_only_reviewed_photographic_studio_portraits_are_protected(change):
    asset = {"status": "approved", "studio_approved": True, "photographic": True}
    manifest = {"assets": {"/static/images/portrait.png": asset}}
    assert pm.is_verified_studio_photo("/static/images/portrait.png?v=3", manifest)
    asset.update(change)
    assert not pm.is_verified_studio_photo("/static/images/portrait.png", manifest)


def test_remote_unknown_and_empty_photos_are_not_mislabelled_as_reviewed():
    for url in [None, "", "https://example.com/headshot.jpg", "/static/images/unknown.png"]:
        assert not pm.is_verified_studio_photo(url, {"assets": {}})


@pytest.mark.parametrize("face,size,top", [((80, 110, 280, 280), (450, 550), 20),
                                         ((125, 190, 240, 240), (450, 550), 0),
                                         ((800, 500, 900, 900), (2400, 3000), 100)])
def test_studio_crop_keeps_full_face_chin_and_existing_hair(face, size, top):
    left, upper, right, lower = studio_crop_box(face, size, top)
    x, y, w, h = face
    assert left <= x and right >= x + w
    assert upper <= min(y, top) and lower >= y + h
    assert lower <= size[1]


def test_photo_credit_metadata_does_not_change_photographic_pixels(tmp_path):
    from PIL import Image
    photo = Image.new("RGBA", (512, 256), (43, 77, 111, 203))
    path = tmp_path / "portrait.png"
    save_framed(photo, path, {"rights": {"author": "Photographer", "license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0/"}, "source_page": "https://example.com/source"})
    with Image.open(path) as saved:
        assert saved.tobytes() == photo.tobytes()
        assert saved.info["Author"] == "Photographer"
        assert saved.info["License"] == "CC BY-SA 4.0"
        assert saved.info["Source"] == "https://example.com/source"


def test_photo_color_profile_survives_framing_metadata_without_changing_rgb(tmp_path):
    from PIL import Image, ImageCms
    photo = Image.new("RGBA", (512, 256), (115, 77, 83, 255))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    photo.info["icc_profile"] = profile
    path = tmp_path / "color-managed.png"
    save_framed(photo, path, {"rights": {"license": "Public domain"}})
    with Image.open(path) as saved:
        assert saved.info["icc_profile"] == profile
        assert saved.tobytes() == photo.tobytes()


def test_background_mask_cannot_erase_an_existing_mouth_corner():
    pytest.importorskip("cv2")
    from PIL import Image, ImageDraw
    image = Image.new("RGBA", (120, 120), (100, 70, 60, 255))
    landmarks = [[40, 40], [80, 40], [60, 60], [45, 80], [75, 80]]
    alpha = image.getchannel("A")
    ImageDraw.Draw(alpha).rectangle((40, 75, 50, 85), fill=0)
    image.putalpha(alpha)
    assert face_alpha_issues(image, landmarks)
    protected = protect_face_foreground(image, landmarks)
    assert not face_alpha_issues(protected, landmarks)
    assert protected.convert("RGB").tobytes() == image.convert("RGB").tobytes()


def test_explicit_upload_date_is_not_a_photographic_capture_date():
    assert photo_recency('13 October 2020 (upload date)') is None
    assert photo_recency('before 2004') is None


def test_us_date_order_can_rank_newer_photographs_in_the_same_year():
    assert photo_recency('November 18, 2024') == (2024,11,18)
    assert photo_recency('November 18, 2024') > photo_recency('2024-01-22')


def test_fragment_pruning_matches_the_previous_mask_pixel_for_pixel():
    import numpy as np
    from scipy import ndimage
    from ingestion.us_studio_portraits import remove_detached_components

    rng = np.random.default_rng(47)
    for _ in range(8):
        alpha = np.where(rng.random((80, 120)) < .018, rng.integers(0, 256, (80, 120)), 0).astype('uint8')
        alpha[12:70, 35:85] = 255
        expected = alpha.copy()
        labels, count = ndimage.label(expected > 4)
        areas = np.bincount(labels.ravel())
        main = int(areas[1:].argmax()) + 1
        distances = ndimage.distance_transform_edt(labels != main)
        for label in range(1, count + 1):
            if label != main:
                component = labels == label
                if distances[component].min() > max(alpha.shape) * .015:
                    expected[component] = 0
        assert np.array_equal(remove_detached_components(alpha.copy()), expected)
