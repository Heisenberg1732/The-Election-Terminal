

def test_urban_honolulu_is_labelled_honolulu():
    from app.geo.load_places import clean_place_name

    assert clean_place_name("Urban Honolulu CDP") == "Honolulu"
