"""Kansas municipal map: precinct names read into cities and townships, the official workbooks, and the boundary partition."""
import collections

import geopandas as gpd
import openpyxl
from shapely.geometry import box

from app.geo.kansas_municipal_boundaries import reporting_units
from ingestion import kansas_municipal as km


def names():
    n = km.Names.__new__(km.Names)
    n.cities = collections.defaultdict(dict, {"20001": {"burlington": "2000100001", "dodge city": "2000100002", "gardner": "2000100003"}})
    n.townships = collections.defaultdict(dict, {"20001": {"carlyle": "2000100010", "dodge": "2000100011", "gardner": "2000100012", "clinton": "2000100013"}})
    return n


def test_a_precinct_name_places_only_on_exactly_one_city_or_township():
    n = names()
    assert n.place("20001", "Burlington Ward 2") == ("city", "2000100001")
    assert n.place("20001", "Carlyle Township") == ("township", "2000100010")
    assert n.place("20001", "Dodge City Precinct 07") == ("city", "2000100002")        # "city" is part of the name, not the township Dodge
    assert n.place("20001", "Dodge Township Precinct 2") == ("township", "2000100011")
    assert n.place("20001", "Gardner Precinct 01") is None                              # a city and a township of that name: never guessed
    assert n.place("20001", "Gardner Precinct 01", unqualified_is_city=True) == ("city", "2000100003")      # Johnson County's sheet says "Township" for a township
    assert n.place("20001", "Gardner Township Precinct 01", unqualified_is_city=True) == ("township", "2000100012")
    assert n.place("20001", "Nowhere Ward 1") is None


def test_names_and_races_of_the_workbooks():
    assert km.clean_name("Coover, Don") == "Don Coover"
    assert km.clean_name("Cindy Holscher / KC Ohaebosim") == "Cindy Holscher / KC Ohaebosim"
    assert km.race_key("United States House of Representatives 3") == ("HOUSE", "3")
    assert km.race_key("DEM US Rep 3") == ("HOUSE", "3")
    assert km.race_key("Governor / Lt. Governor") == ("GOV", None)
    assert km.race_key("State Board of Education") is None


def test_workbook_reader_keeps_redacted_cells_unusable(tmp_path, monkeypatch):
    book = openpyxl.Workbook()
    main = book.active
    main.title = "Governor"
    main.append(["County", "Precinct", "Race", "Candidate", "Party", "Votes", "VTD"])
    main.append(["Allen", "Carlyle Township", "Governor / Lt. Governor", "A One / B Two", "Democratic", 5, "000010"])
    main.append(["Allen", "Carlyle Township", "Governor / Lt. Governor", "C Three / D Four", "Republican", 7, "000010"])
    johnson = book.create_sheet("Johnson")
    johnson.append(["PRECINCT NAME", "DEM Governor / Lieutenant Governor", "REP Governor / Lieutenant Governor"])
    johnson.append([None, "DEM", "REP"])
    johnson.append([None, "A One / B Two", "C Three / D Four"])
    johnson.append(["Olathe Precinct 0101", 10, "REDACTED"])
    johnson.append(["COUNTY TOTALS", 10, 20])
    book.save(tmp_path / "2026-Primary-Election-Governor-Precinct-Level-Results.xlsx")
    monkeypatch.setattr(km, "CACHE", tmp_path)
    contests, vtd = km.read_workbook("Primary-Election-Governor")
    assert contests[("GOV", None, "DEM")]["rows"][("Allen", "Carlyle Township")] == {"A One / B Two": 5}
    assert contests[("GOV", None, "REP")]["rows"][("Johnson", "Olathe Precinct 0101")] == {"C Three / D Four": None}
    assert ("Johnson", "COUNTY TOTALS") not in vtd and vtd[("Allen", "Carlyle Township")] == "000010"


def test_a_separate_city_is_taken_out_of_its_township_and_nothing_overlaps():
    crs = "EPSG:4326"
    subs = gpd.GeoDataFrame({"STATEFP": ["20"], "COUNTYFP": ["001"], "COUSUBFP": ["10000"], "GEOID": ["2000110000"], "NAME": ["Carlyle"], "NAMELSAD": ["Carlyle township"], "LSAD": ["44"],
                             "ALAND": [1], "geometry": [box(0, 0, 10, 10)]}, crs=crs)
    places = gpd.GeoDataFrame({"STATEFP": ["20", "20"], "NAME": ["Burlington", "Other"], "NAMELSAD": ["Burlington city", "Other city"], "PLACEFP": ["11111", "22222"], "LSAD": ["25", "25"],
                               "ALAND": [1, 1], "geometry": [box(2, 2, 4, 4), box(6, 6, 8, 8)]}, crs=crs)
    counties = gpd.GeoDataFrame({"STATEFP": ["20"], "GEOID": ["20001"], "geometry": [box(0, 0, 10, 10)]}, crs=crs)
    units = reporting_units(subs, places, counties, ["2000111111"])          # only Burlington has precincts of its own
    assert sorted(units["GEOID"]) == ["2000110000", "2000111111"]
    township = units[units["GEOID"] == "2000110000"].geometry.iloc[0]
    assert abs(township.area - 96) < 1e-6 and not township.intersects(box(2.1, 2.1, 3.9, 3.9))
