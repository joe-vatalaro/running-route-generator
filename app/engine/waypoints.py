from random import Random

from app.engine.geo import destination_point

DEFAULT_DETOUR_FACTOR = 1.3
LOOP_DIRECTION_COUNT = 6
LOOP_WAYPOINT_ANGLES = (90, 180, 270)


def compass_directions(count: int = LOOP_DIRECTION_COUNT, offset_deg: float = 0.0) -> list[float]:
    step = 360 / count
    return [(offset_deg + i * step) % 360 for i in range(count)]


def loop_radius_m(distance_m: float, detour_factor: float = DEFAULT_DETOUR_FACTOR) -> float:
    return distance_m / (2 * 3.141592653589793 * detour_factor)


def loop_waypoints(
    lat: float,
    lon: float,
    direction_deg: float,
    distance_m: float,
    rng: Random,
    detour_factor: float = DEFAULT_DETOUR_FACTOR,
    radius_scale: float = 1.0,
) -> list[tuple[float, float]]:
    radius_m = loop_radius_m(distance_m, detour_factor) * radius_scale
    centre_lat, centre_lon = destination_point(lat, lon, direction_deg, radius_m)
    start_bearing_from_centre = (direction_deg + 180) % 360
    waypoints: list[tuple[float, float]] = []
    for angle in LOOP_WAYPOINT_ANGLES:
        jitter = rng.uniform(0.85, 1.15)
        bearing = (start_bearing_from_centre + angle) % 360
        point_lat, point_lon = destination_point(
            centre_lat, centre_lon, bearing, radius_m * jitter
        )
        waypoints.append((point_lon, point_lat))
    return waypoints
