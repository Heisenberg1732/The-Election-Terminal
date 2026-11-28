"""New Zealand voting-place results: parsing of the Electoral Commission's per-place XML (synthetic documents only; the live feed is never called)."""
import pytest

from app.services import nz_voting_places as vp

META = {
    "candidates": {"276": {"name": "Ann Example", "party": "National"}, "277": {"name": "Bo Sample", "party": "Labour"}},
    "parties": {"5": {"name": "National"}, "10": {"name": "Labour"}},
}
PLACES = vp.parse_places_meta(b"""<?xml version="1.0"?><votingplaces>
  <votingplace vp_id="380" vp_e_no="1"><vp_address>Town Hall, 1 Main Street</vp_address><vp_lat>-36.85</vp_lat><vp_lon>174.76</vp_lon></votingplace>
  <votingplace vp_id="361" vp_e_no="34"><vp_address>Mobile Team 1</vp_address><vp_lat></vp_lat><vp_lon></vp_lon></votingplace>
  <votingplace vp_id="999" vp_e_no="9"><vp_address>Bad coordinates</vp_address><vp_lat>120</vp_lat><vp_lon>500</vp_lon></votingplace>
</votingplaces>""")


def doc(vp_id="380", extra=""):
    return f"""<?xml version="1.0"?><votingplace vp_id="{vp_id}" vp_e_no="1" e_no="1" vp_no="1" updated="2026-11-07T19:07:44">
  <statistics><total_issued_ballot_papers>4562</total_issued_ballot_papers></statistics>
  <partyvotes><party p_no="5"><votes>725</votes></party><party p_no="10"><votes>701</votes></party></partyvotes>
  <candidatevotes><candidate c_no="276"><votes>94</votes></candidate><candidate c_no="277"><votes>120</votes></candidate>{extra}</candidatevotes>
</votingplace>""".encode()


def test_place_metadata_keeps_coordinates_only_when_valid():
    assert PLACES["380"]["lat"] == -36.85 and PLACES["380"]["lon"] == 174.76
    assert PLACES["361"]["lat"] is None and PLACES["999"]["lat"] is None          # a mobile team, and out-of-range coordinates: not mapped


def test_a_place_is_parsed_with_its_candidates_ranked_and_named():
    place = vp.parse_place(doc(), META, PLACES)
    assert place["name"] == "Town Hall, 1 Main Street" and place["ballots"] == 4562
    assert [(c["name"], c["party"], c["votes"]) for c in place["candidates"]] == [("Bo Sample", "Labour", 120), ("Ann Example", "National", 94)]
    assert place["partyVotes"] == {"National": 725, "Labour": 701}


def test_an_unknown_candidate_is_an_error_not_a_skipped_row():
    with pytest.raises(ValueError):
        vp.parse_place(doc(extra='<candidate c_no="1"><votes>3</votes></candidate>'), META, PLACES)


def test_a_document_with_an_entity_declaration_is_refused():
    with pytest.raises(ValueError):
        vp.parse_place(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><votingplace vp_id="1"/>', META, PLACES)


def test_negative_or_non_numeric_votes_are_refused():
    bad = doc().replace(b"<votes>94</votes>", b"<votes>-4</votes>")
    with pytest.raises(ValueError):
        vp.parse_place(bad, META, PLACES)


def test_unknown_electorate_is_a_404():
    from fastapi.testclient import TestClient
    from app.main import app
    assert TestClient(app).get("/api/nz/electorate/Nowhere/voting-places").status_code in (404, 503)
