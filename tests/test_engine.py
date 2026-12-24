import json
from pathlib import Path
from random import Random

from app.engine.geo import destination_point, haversine_m, path_length_m
from app.engine.metrics import busy_share, climb_m, trim_spurs
from app.engine.paths import cut_path, mirror_path
from app.engine.scoring import is_near_duplicate, score_candidate, within_tolerance
from app.engine.waypoints import loop_radius_m, loop_waypoints
from app.models import RoutePath, RouteSpec
from app.ors import path_from_geojson
from app.roads import STATE_HIGHWAYS, THROUGH_HIGHWAYS

FIXTURES = Path(__file__).parent / "fixtures"


def test_destination_point_moves_north_about_one_km():
    lat, lon = destination_point(40.0, -75.0, 0, 1000)
    assert abs(haversine_m(-75.0, 40.0, lon, lat) - 1000) < 1
    assert lat > 40.0


def test_loop_waypoints_sit_near_the_circle():
    rng = Random(1)
    distance_m = 3218.688
    radius = loop_radius_m(distance_m)
    waypoints = loop_waypoints(40.7549, -73.9840, 0, distance_m, rng)
    assert len(waypoints) == 3
    centre_lat, centre_lon = destination_point(40.7549, -73.9840, 0, radius)
    for lon, lat in waypoints:
        gap = haversine_m(centre_lon, centre_lat, lon, lat)
        assert 0.8 * radius < gap < 1.2 * radius


def test_climb_ignores_noise_under_threshold():
    coords = [
        (0, 0, 10),
        (0, 0.0001, 11),
        (0, 0.0002, 12),
        (0, 0.0003, 11),
        (0, 0.0004, 16),
    ]
    assert climb_m(coords) == 6


def test_trim_spurs_removes_short_retrace():
    outbound = [_point_east(i * 20) for i in range(8)]
    inbound = list(reversed(outbound[:-1]))
    continue_north = [_point_north(20), _point_north(40)]
    coordinates = outbound + inbound + continue_north
    path = RoutePath(
        coordinates=coordinates,
        waytypes=[3] * (len(coordinates) - 1),
        surfaces=[3] * (len(coordinates) - 1),
    )
    trimmed = trim_spurs(path)
    assert path_length_m(trimmed.coordinates) < path_length_m(coordinates) - 200
    assert trimmed.coordinates[0] == coordinates[0]
    assert trimmed.coordinates[-1] == coordinates[-1]


def test_score_prefers_closer_distance():
    spec = RouteSpec(distance_m=3000, hills="any", busy_roads="avoid")
    close = {
        "distance_m": 3000,
        "climb_m": 20,
        "busy_share": 0.1,
        "repeat_share": 0.0,
        "surface_mismatch": 0.0,
    }
    far = dict(close, distance_m=4000)
    assert score_candidate(close, spec) < score_candidate(far, spec)
    assert within_tolerance(3300, 3000)
    assert not within_tolerance(3600, 3000)


def test_near_duplicate_detects_overlapping_paths():
    first = [_point_east(i * 25) for i in range(20)]
    second = [_point_east(i * 25 + 5) for i in range(20)]
    far = [_point_north(i * 25) for i in range(20)]
    assert is_near_duplicate(first, second)
    assert not is_near_duplicate(first, far)


def test_cut_and_mirror_doubles_a_path():
    path = RoutePath(
        coordinates=[_point_east(i * 50) for i in range(11)],
        waytypes=[3] * 10,
        surfaces=[1] * 10,
    )
    half = cut_path(path, 200)
    assert half is not None
    mirrored = mirror_path(half)
    assert abs(path_length_m(mirrored.coordinates) - 400) < 5
    assert mirrored.coordinates[0][:2] == mirrored.coordinates[-1][:2]


def test_saved_flat_route_climbs_less_than_saved_hill():
    flat = _load_path("hudson_flat.json")
    hill = _load_path("sf_hill.json")
    manhattan = _load_path("manhattan_flat.json")
    flat_per_km = climb_m(flat.coordinates) / (path_length_m(flat.coordinates) / 1000)
    hill_per_km = climb_m(hill.coordinates) / (path_length_m(hill.coordinates) / 1000)
    manhattan_per_km = climb_m(manhattan.coordinates) / (path_length_m(manhattan.coordinates) / 1000)
    assert hill_per_km > flat_per_km
    assert flat_per_km < 10
    assert manhattan_per_km < 20


def test_sidewalk_beside_main_road_counts_as_busy():
    path = _load_path("manhattan_flat.json")
    roads = _load_roads("manhattan_roads.json")
    plain = busy_share(path)
    enriched = busy_share(path, roads)
    assert plain == 0
    assert enriched > 0.2


def _load_path(name: str) -> RoutePath:
    payload = json.loads((FIXTURES / name).read_text())
    return path_from_geojson(payload["features"][0])


def _load_roads(name: str) -> list[dict]:
    payload = json.loads((FIXTURES / name).read_text())
    roads = []
    for element in payload.get("elements", []):
        highway = (element.get("tags") or {}).get("highway")
        geometry = element.get("geometry") or []
        if highway in STATE_HIGHWAYS:
            weight = 1.0
        elif highway in THROUGH_HIGHWAYS:
            weight = 0.6
        else:
            continue
        roads.append(
            {
                "weight": weight,
                "coordinates": [(point["lon"], point["lat"]) for point in geometry],
            }
        )
    return roads


def _point_east(metres: float) -> tuple[float, float, float]:
    lat, lon = destination_point(40.75, -73.98, 90, metres)
    return (lon, lat, 10.0)


def _point_north(metres: float) -> tuple[float, float, float]:
    lat, lon = destination_point(40.75, -73.98, 0, metres)
    return (lon, lat, 10.0)
