from ingestion.us_candidate_portraits import compatible_identity, source_hold, role_matches_candidate


def test_other_offices_are_supported_but_identity_conflicts_are_rejected():
    lead = {"record_name": "John A. Smith Jr.", "state": "MI", "party_history": ["Democratic"]}
    row = {"name": "John A. Smith Jr.", "state": "MI", "party": "DEM", "office": "STATE_LEG_LOWER"}
    assert compatible_identity(row, lead)
    for fields in [{"state": "OH"}, {"name": "John B. Smith Jr."}, {"name": "John A. Smith Sr."},
                   {"party": "REP"}, {"office": "HYPOTHETICAL_MARGIN"}, {"office": "BALLOT_MEASURE"}]:
        assert not compatible_identity({**row, **fields}, lead)
    assert compatible_identity({**row, "office": "ATTORNEY_GENERAL"}, lead)


def test_nonpartisan_ballots_do_not_invent_a_conflicting_party():
    lead = {"record_name": "Example Person", "state": "NE", "party_history": ["Republican"]}
    assert compatible_identity({"name": "Example Person", "state": "NE", "party": "Nonpartisan",
                                "office": "STATE_LEG_UPPER"}, lead)


def test_official_publication_is_not_automatic_source_approval():
    assert source_hold({"portrait_url_lead": "https://legislature.example.gov/people/person.jpg"}) is None
    assert source_hold({"portrait_url_lead": "file:///private/person.jpg"})
    assert source_hold({"portrait_url_lead": "https://example.gov/images/logo.png"})
    assert source_hold({"portrait_url_lead": "https://www.legis.iowa.gov/photo?id=1"})
    assert source_hold({"portrait_url_lead": "https://s3.amazonaws.com/ballotpedia-api4/person.jpg"})
    assert source_hold({"portrait_url_lead": "https://media.nbcnews.com/person.jpg"})


def test_same_name_same_state_cannot_cross_from_state_assembly_to_federal_house():
    lead = {"role_history": [{"type": "lower", "district": "50"}]}
    row = {"state": "CA", "office": "STATE_LEG_LOWER", "district": "050"}
    assert role_matches_candidate(row, lead)
    assert not role_matches_candidate({**row, "office": "HOUSE", "district": "42"}, lead)
    assert not role_matches_candidate({**row, "office": "STATE_LEG_UPPER"}, lead)
    assert not role_matches_candidate({**row, "district": "051"}, lead)


def test_sourced_native_district_names_and_alaska_letters_match_without_guessing():
    row = {"state": "MA", "office": "STATE_LEG_LOWER", "district": "050"}
    lead = {"role_history": [{"type": "lower", "district": "7th Hampden"}]}
    assert not role_matches_candidate(row, lead)
    assert role_matches_candidate(row, lead, {("MA", "STATE_LEG_LOWER", "050"): "7th Hampden District"})
    assert role_matches_candidate({"state": "AK", "office": "STATE_LEG_UPPER", "district": "00G"},
                                   {"role_history": [{"type": "upper", "district": "G"}]})


def test_idaho_positions_share_a_district_but_explicit_conflicting_positions_are_held():
    row = {"state": "ID", "office": "STATE_LEG_LOWER", "district": "016"}
    lead = {"role_history": [{"type": "lower", "district": "16B"}]}
    assert role_matches_candidate(row, lead)
    assert role_matches_candidate({**row, "seat_position": "B"}, lead)
    assert not role_matches_candidate({**row, "seat_position": "A"}, lead)
    assert role_matches_candidate({"state": "ID", "office": "LIEUTENANT_GOVERNOR"},
                                   {"role_history": [{"type": "lt_governor"}]})


def test_resume_reuses_exact_image_bytes_but_refreshes_candidate_bindings(tmp_path):
    import hashlib
    from ingestion.us_candidate_portraits import cached_source
    lead = {"state": "MI", "government_person_id": "ocd-person/example",
            "portrait_url_lead": "https://example.gov/person.jpg", "rows": [{"id": 23}]}
    key = "US-MI-" + hashlib.sha256((lead["government_person_id"] + lead["portrait_url_lead"]).encode()).hexdigest()[:16]
    file = tmp_path / (key + ".img")
    file.write_bytes(b"previously decoded image bytes")
    cached = {"id": key, "status": "downloaded", "source_url": lead["portrait_url_lead"],
              "sha256": hashlib.sha256(file.read_bytes()).hexdigest(), "dimensions": [450, 600],
              "rows": [{"id": 5}], "captured_exif": "2026:01:01 12:00:00"}
    reused = cached_source(lead, tmp_path, cached)
    assert reused["rows"] == [{"id": 23}]
    assert reused["captured_exif"] == cached["captured_exif"]
    file.write_bytes(b"changed after review")
    assert cached_source(lead, tmp_path, cached) is None
    assert cached_source({**lead, "portrait_url_lead": "https://example.gov/new.jpg"}, tmp_path, cached) is None


def test_primary_evidence_prefers_the_named_publisher_page_and_not_an_aggregator():
    from ingestion.us_candidate_portraits import primary_source_page
    lead = {"source_url": "https://ag.example.gov/media/portrait.jpg", "official_source_leads": [
        "https://ballotpedia.org/Someone", "https://en.wikipedia.org/wiki/Someone",
        "https://ag.example.gov/", "https://ag.example.gov/about/attorney-general/"]}
    assert primary_source_page(lead) == "https://ag.example.gov/about/attorney-general/"
    assert primary_source_page({**lead, "official_source_leads": lead["official_source_leads"][:2]}) == lead["source_url"]
    assert source_hold({"portrait_url_lead": "https://example.gov/senators/dist15/highres/dist15.jpg", "collection": "retired"})
    assert source_hold({"portrait_url_lead": "https://example.gov/senators/dist15/highres/dist15.jpg", "collection": "legislature"}) is None


def test_source_download_preserves_rotated_original_bytes_and_reports_oriented_size(tmp_path,monkeypatch):
    from io import BytesIO
    import hashlib
    from PIL import Image
    from ingestion import us_candidate_portraits as module
    photo=Image.new('RGB',(16,24),'#445566');exif=Image.Exif();exif[274]=6
    data=BytesIO();photo.save(data,format='JPEG',exif=exif);raw=data.getvalue()
    class Response:
        status_code=200;url='https://rotation.example.gov/portrait.jpg';headers={}
        def __enter__(self):return self
        def __exit__(self,*args):return False
        def raise_for_status(self):pass
        def iter_content(self,*args):return [raw]
    class Session:
        def get(self,*args,**kwargs):return Response()
    monkeypatch.setattr(module._local,'session',Session(),raising=False)
    lead={'state':'VA','government_person_id':'ocd-person/rotation-test',
          'portrait_url_lead':Response.url}
    result=module.fetch_one(lead,tmp_path)
    assert result['status']=='downloaded'
    assert result['dimensions']==[16,24]
    assert result['oriented_dimensions']==[24,16]
    assert result['sha256']==hashlib.sha256(raw).hexdigest()
    assert (tmp_path/(result['id']+'.img')).read_bytes()==raw


def test_oversized_image_header_is_a_source_error_not_a_batch_crash(tmp_path,monkeypatch):
    from PIL import Image
    from ingestion import us_candidate_portraits as module
    class Response:
        status_code=200;url='https://oversized.example.gov/portrait.jpg';headers={}
        def __enter__(self):return self
        def __exit__(self,*args):return False
        def raise_for_status(self):pass
        def iter_content(self,*args):return [b'oversized image header']
    class Session:
        def get(self,*args,**kwargs):return Response()
    def oversized(*args,**kwargs):raise Image.DecompressionBombError('image exceeds pixel limit')
    monkeypatch.setattr(module._local,'session',Session(),raising=False)
    monkeypatch.setattr(module.Image,'open',oversized)
    lead={'state':'VA','government_person_id':'ocd-person/oversized-test','portrait_url_lead':Response.url}
    result=module.fetch_one(lead,tmp_path)
    assert result['status']=='source_error'
    assert result['error']=='DecompressionBombError'
    assert not (tmp_path/(result['id']+'.img')).exists()
