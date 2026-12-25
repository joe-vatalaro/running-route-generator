from app.geocode import (
    _place_from_feature,
    _query_score,
    _unique_places,
    address_lines,
    expand_address_query,
)
from app.models import Place


def test_expand_address_query_opens_common_abbreviations():
    assert expand_address_query("20 W 34th St") == "20 West 34th Street"
    assert expand_address_query("St Louis") == "St Louis"


def test_address_lines_keep_street_number():
    title, detail = address_lines(
        {
            "name": "Empire State Building",
            "housenumber": "350",
            "street": "5th Avenue",
            "city": "New York",
            "state": "NY",
        }
    )
    assert title == "350 5th Avenue"
    assert detail == "Empire State Building · New York, NY"


def test_address_lines_use_place_name_without_street():
    title, detail = address_lines({"name": "Bryant Park", "city": "New York", "state": "NY"})
    assert title == "Bryant Park"
    assert detail == "New York, NY"


def test_duplicate_building_names_collapse_to_one_address():
    features = [
        {
            "geometry": {"coordinates": [-73.985, 40.748]},
            "properties": {
                "name": "Empire State Building",
                "housenumber": "350",
                "street": "5th Avenue",
                "city": "New York",
                "state": "NY",
            },
        },
        {
            "geometry": {"coordinates": [-73.985, 40.748]},
            "properties": {
                "name": "WNEW-FM (New York)",
                "housenumber": "350",
                "street": "5th Avenue",
                "city": "New York",
                "state": "NY",
            },
        },
    ]
    places = _unique_places([_place_from_feature(feature, index) for index, feature in enumerate(features)])
    assert len(places) == 1
    assert places[0].name == "350 5th Avenue"


def test_query_score_prefers_matching_street_address():
    white_house = Place(
        id="p1",
        name="1600 Pennsylvania Avenue Northwest",
        detail="White House · Washington, DC",
        lat=38.9,
        lon=-77.0,
    )
    nearby = Place(
        id="p2",
        name="1600 Spring Avenue",
        detail="Abington Township, Pennsylvania",
        lat=40.1,
        lon=-75.1,
    )
    assert _query_score("1600 Pennsylvania Avenue", white_house) > _query_score(
        "1600 Pennsylvania Avenue", nearby
    )
    local_street = Place(
        id="p3",
        name="West 34th Street",
        detail="New York, New York",
        lat=40.751,
        lon=-73.991,
    )
    far_number = Place(
        id="p4",
        name="20 West 34th Street",
        detail="Erie, Pennsylvania",
        lat=42.13,
        lon=-80.08,
    )
    assert _query_score("20 West 34th Street", local_street, 40.7549, -73.984) > _query_score(
        "20 West 34th Street", far_number, 40.7549, -73.984
    )
