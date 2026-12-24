from math import asin, atan2, cos, degrees, radians, sin, sqrt

EARTH_RADIUS_M = 6_371_000


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    phi1, phi2 = radians(lat1), radians(lat2)
    d_phi = radians(lat2 - lat1)
    d_lambda = radians(lon2 - lon1)
    a = sin(d_phi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * asin(min(1.0, sqrt(a)))


def destination_point(lat: float, lon: float, bearing_deg: float, distance_m: float) -> tuple[float, float]:
    angular = distance_m / EARTH_RADIUS_M
    bearing = radians(bearing_deg)
    phi1 = radians(lat)
    lambda1 = radians(lon)
    phi2 = asin(sin(phi1) * cos(angular) + cos(phi1) * sin(angular) * cos(bearing))
    lambda2 = lambda1 + atan2(
        sin(bearing) * sin(angular) * cos(phi1),
        cos(angular) - sin(phi1) * sin(phi2),
    )
    return degrees(phi2), (degrees(lambda2) + 540) % 360 - 180


def path_length_m(coordinates: list[tuple[float, float, float]]) -> float:
    total = 0.0
    for start, end in zip(coordinates, coordinates[1:]):
        total += haversine_m(start[0], start[1], end[0], end[1])
    return total


def segment_lengths_m(coordinates: list[tuple[float, float, float]]) -> list[float]:
    return [
        haversine_m(start[0], start[1], end[0], end[1])
        for start, end in zip(coordinates, coordinates[1:])
    ]


def bearing_deg(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    phi1, phi2 = radians(lat1), radians(lat2)
    d_lambda = radians(lon2 - lon1)
    y = sin(d_lambda) * cos(phi2)
    x = cos(phi1) * sin(phi2) - sin(phi1) * cos(phi2) * cos(d_lambda)
    return (degrees(atan2(y, x)) + 360) % 360


def distance_to_segment_m(
    lon: float,
    lat: float,
    lon1: float,
    lat1: float,
    lon2: float,
    lat2: float,
) -> float:
    # Equirectangular projection is accurate enough for nearby road checks.
    lat0 = radians((lat1 + lat2 + lat) / 3)
    x = radians(lon) * cos(lat0) * EARTH_RADIUS_M
    y = radians(lat) * EARTH_RADIUS_M
    x1 = radians(lon1) * cos(lat0) * EARTH_RADIUS_M
    y1 = radians(lat1) * EARTH_RADIUS_M
    x2 = radians(lon2) * cos(lat0) * EARTH_RADIUS_M
    y2 = radians(lat2) * EARTH_RADIUS_M
    dx, dy = x2 - x1, y2 - y1
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return haversine_m(lon, lat, lon1, lat1)
    t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length2))
    nearest_lon = lon1 + (lon2 - lon1) * t
    nearest_lat = lat1 + (lat2 - lat1) * t
    return haversine_m(lon, lat, nearest_lon, nearest_lat)
