from app.agent import spec_from_parse


def test_defaults_fill_loop_distance_and_busy_roads():
    spec = spec_from_parse(
        {
            "distance_value": None,
            "distance_unit": None,
            "shape": None,
            "destination": None,
            "via": [],
            "hills": None,
            "busy_roads": None,
            "surface": None,
        }
    )
    assert spec.distance_m == 5000
    assert spec.shape == "loop"
    assert spec.busy_roads == "avoid"
    assert "Using a default 5 km" in spec.assumptions


def test_minutes_convert_at_ten_minutes_per_mile():
    spec = spec_from_parse(
        {
            "distance_value": 30,
            "distance_unit": "min",
            "shape": "loop",
            "destination": None,
            "via": [],
            "hills": "any",
            "busy_roads": "avoid",
            "surface": "any",
        }
    )
    assert abs(spec.distance_m - 4828.0) < 1
