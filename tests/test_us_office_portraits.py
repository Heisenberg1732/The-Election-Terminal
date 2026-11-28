from datetime import date

import pytest

from ingestion.us_office_portraits import cache_path, career_record, congressional_leads, state_file_leads, load_record, military_portrait_leads


def test_former_state_officeholders_are_researched_despite_middle_names_and_missing_photos():
    tree = {"tree": [{"path": "data/me/retired/Troy-Dale-Jackson-af7f267b-60b4-4e6f-8e33-7ad4e70e0979.yml"},
                     {"path": "data/me/retired/Matt-Dunlap-c99ec2d5-1a56-4324-bb31-61774c400e1e.yml"}]}
    rows = [{"id": 1, "name": "Troy Jackson", "state": "ME", "office": "SENATE", "photo_url": None},
            {"id": 2, "name": "Matthew Dunlap", "state": "ME", "office": "HOUSE", "photo_url": None},
            {"id": 3, "name": "Troy Jackson", "state": "TX", "office": "HOUSE", "photo_url": None}]
    leads = state_file_leads(rows, tree)
    assert {r["id"] for lead in leads for r in lead["rows"]} == {1, 2}
    assert all("requires_identity" in lead["status"] for lead in leads)


def test_government_image_is_a_lead_without_any_implied_reuse_permission():
    lead = {"state": "ME", "path": "data/me/executive/Matt-Dunlap.yml"}
    person = {"id": "ocd-person/example", "name": "Matt Dunlap", "image": "https://maine.gov/image.jpg",
              "roles": [{"jurisdiction": "ocd-jurisdiction/country:us/state:me/government", "type": "secretary of state", "end_date": "2021-01-04"}],
              "links": [{"url": "https://www.maine.gov/sos/"}, {"url": "javascript:bad()"}]}
    record = career_record(lead, person, date(2026, 11, 26))
    assert record["image_status"] == "image_located_rights_and_quality_unreviewed"
    assert record["rights_status"] == "unreviewed_not_permission_to_publish"
    assert record["official_source_leads"] == ["https://www.maine.gov/sos/"]
    person.pop("image")
    assert career_record(lead, person, date(2026, 11, 26))["image_status"] == "record_has_no_image_continue_office_search"


def test_party_change_does_not_hide_congressional_service_or_auto_confirm_identity():
    row = {"id": 1, "name": "David Jolly", "state": "FL", "party": "DEM", "office": "GOVERNOR"}
    member = {"id": {"bioguide": "J000296"}, "name": {"first": "David", "last": "Jolly"},
              "terms": [{"state": "FL", "type": "rep", "party": "Republican", "end": "2017-01-03"}]}
    leads = congressional_leads([row, {**row, "id": 2, "state": "TX"}], [member])
    assert len(leads) == 1 and leads[0]["candidate"]["id"] == 1
    assert leads[0]["status"] == "identity_and_latest_office_review_required"


def test_future_roles_and_other_states_do_not_become_current_office_history():
    lead = {"state": "ME", "path": "data/me/executive/Person.yml"}
    person = {"roles": [{"jurisdiction": "ocd-jurisdiction/country:us/state:me/government", "type": "governor", "start_date": "2027-01-01"},
                        {"jurisdiction": "ocd-jurisdiction/country:us/state:me/government", "type": "lower", "end_date": date(2024, 12, 31)},
                        {"jurisdiction": "ocd-jurisdiction/country:us/state:tx/government", "type": "upper"}]}
    roles = career_record(lead, person, date(2026, 11, 26))["role_history"]
    assert len(roles) == 2
    assert roles[0]["type"] == "lower" and not roles[0]["not_started_as_of_review"]
    assert roles[1]["not_started_as_of_review"]


def test_cache_path_rejects_paths_outside_person_records(tmp_path):
    with pytest.raises(ValueError):
        cache_path("../../outside.yml", tmp_path)


def test_fast_yaml_parser_remains_safe_for_external_records():
    import yaml
    with pytest.raises(yaml.constructor.ConstructorError):
        load_record('!!python/object/apply:builtins.print [untrusted]')


def test_military_service_creates_source_leads_without_changing_a_newer_photo():
    rows = [{'id': 1, 'name': 'Example Veteran', 'office': 'HOUSE', 'photo_url': '/existing/reviewed.png'}]
    manifest = {'people': {'p': {'country': 'USA', 'wikidata': 'Q123', 'candidate_ids': [1]}}}
    claim = {'rank': 'normal', 'mainsnak': {'snaktype': 'value', 'datavalue': {'value': {'id': 'Q999'}}}}
    entity = {'Q123': {'labels': {'en': {'value': 'Example Veteran'}}, 'claims': {'P241': [claim]}}}
    result = military_portrait_leads(rows, manifest, entity)
    assert len(result) == 1
    assert result[0]['status'].endswith('rights_review_required')
    assert result[0]['service_claims']['P241'] == [claim]
    assert rows[0]['photo_url'] == '/existing/reviewed.png'
    assert military_portrait_leads(rows, manifest, {}) == []
    claim['rank'] = 'deprecated'
    assert military_portrait_leads(rows, manifest, entity) == []


def test_all_office_scope_finds_legislators_and_statewide_candidates_without_changing_default():
    path = "data/mi/legislature/Example-Person-00000000-0000-0000-0000-000000000001.yml"
    rows = [{"id": 1, "name": "Example Person", "state": "MI", "office": "STATE_LEG_LOWER"},
            {"id": 2, "name": "Example Person", "state": "MI", "office": "ATTORNEY_GENERAL"}]
    tree = {"tree": [{"path": path}]}
    assert not state_file_leads(rows, tree)
    leads = state_file_leads(rows, tree, offices={"STATE_LEG_LOWER", "ATTORNEY_GENERAL"})
    assert {r["id"] for r in leads[0]["rows"]} == {1, 2}


def test_archive_reads_only_requested_person_records_and_preserves_previous_cache(tmp_path):
    import hashlib
    import zipfile
    from ingestion.us_office_portraits import archive_records

    path = "data/mi/legislature/Example-Person-00000000-0000-0000-0000-000000000001.yml"
    raw = b"id: ocd-person/00000000-0000-0000-0000-000000000001\nname: Example Person\n"
    archive = tmp_path / "people.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("people-main/" + path, raw)
        bundle.writestr("people-main/../../outside.yml", "not a person")
        bundle.writestr("people-main/data/mi/executive/Not-Requested.yml", "not a person")
    directory = tmp_path / "cache"
    directory.mkdir()
    cached = cache_path(path, directory)
    cached.write_bytes(b"previous source record")
    result = archive_records(archive, [{"path": path}, {"path": "../../outside.yml"}], directory)
    assert result == [{"path": path, "status": "downloaded", "sha256": hashlib.sha256(raw).hexdigest()}]
    assert cached.read_bytes() == raw
    assert [file.read_bytes() for file in (directory / "history").glob("*.yml")] == [b"previous source record"]
    assert not (tmp_path / "outside.yml").exists()
    assert not (directory / "Not-Requested.yml").exists()
