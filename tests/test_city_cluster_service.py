from app.services.city_cluster_service import cluster_places


def _place(fips, name, lat, lon, population, is_capital=False):
    return {"fips": fips, "name": name, "lat": lat, "lon": lon, "population": population, "is_capital": is_capital}


def test_nearby_cities_cluster_around_the_biggest():
    dallas = _place("1", "Dallas", 32.793, -96.767, 1_326_087)
    fort_worth = _place("2", "Fort Worth", 32.782, -97.349, 1_008_106)
    arlington = _place("3", "Arlington", 32.701, -97.125, 403_672)
    austin = _place("4", "Austin", 30.299, -97.754, 993_588, is_capital=True)

    result = {p["fips"]: p for p in cluster_places([dallas, fort_worth, arlington, austin])}

    assert result["1"]["cluster_rep"] is True
    assert result["2"]["cluster_key"] == "1"
    assert result["2"]["cluster_rep"] is False
    assert result["3"]["cluster_key"] == "1"
    # Austin is 200+km away -- its own cluster regardless of the radius used above.
    assert result["4"]["cluster_rep"] is True
    assert result["4"]["cluster_key"] == "4"


def test_capital_never_joins_a_nearby_citys_cluster():
    # Frankfort, KY is genuinely only ~40km from Lexington -- close enough
    # to cluster under the ordinary distance rule -- but a capital must
    # always stay its own always-shown pin regardless of population rank.
    lexington = _place("1", "Lexington-Fayette urban county", 38.041, -84.458, 329_437)
    frankfort = _place("2", "Frankfort", 38.195, -84.866, 28_610, is_capital=True)

    result = {p["fips"]: p for p in cluster_places([lexington, frankfort])}

    assert result["2"]["cluster_rep"] is True
    assert result["2"]["cluster_key"] == "2"
    assert result["1"]["cluster_rep"] is True


def test_distant_cities_stay_in_separate_clusters():
    cleveland = _place("1", "Cleveland", 41.478, -81.679, 365_379)
    cincinnati = _place("2", "Cincinnati", 39.140, -84.506, 314_915)

    result = {p["fips"]: p for p in cluster_places([cleveland, cincinnati])}

    assert result["1"]["cluster_rep"] is True
    assert result["2"]["cluster_rep"] is True
    assert result["1"]["cluster_key"] != result["2"]["cluster_key"]


def test_a_lone_place_is_its_own_representative():
    solo = _place("1", "Solo City", 40.0, -100.0, 50_000)
    result = cluster_places([solo])
    assert result[0]["cluster_rep"] is True
    assert result[0]["cluster_key"] == "1"


def test_district_radius_keeps_a_districts_top_five_as_separate_pins():
    from app.services.city_cluster_service import district_cluster_radius_km
    dallas, arlington = {"fips": "a", "lat": 32.78, "lon": -96.80, "population": 1_300_000, "is_capital": False}, {"fips": "b", "lat": 32.74, "lon": -97.11, "population": 400_000, "is_capital": False}
    assert cluster_places([dallas, arlington])[1]["cluster_rep"] is False                       # state map: one metro pin
    radius = district_cluster_radius_km(-97.2, 32.6, -96.7, 32.95)                              # a ~50 km wide Dallas-area district
    assert radius < 3 and all(p["cluster_rep"] for p in cluster_places([dallas, arlington], radius))


def test_district_radius_is_clamped():
    from app.services.city_cluster_service import district_cluster_radius_km
    assert district_cluster_radius_km(0, 0, 0.01, 0.01) == 0.5
    assert district_cluster_radius_km(-160, 55, -130, 71) == 8.0
