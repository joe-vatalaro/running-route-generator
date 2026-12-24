from math import sqrt

from app.engine.candidates import candidate_from_path
from app.engine.geo import bearing_deg, destination_point, haversine_m
from app.engine.scoring import within_tolerance
from app.engine.waypoints import DEFAULT_DETOUR_FACTOR
from app.models import Candidate, Place, RouteSpec
from app.ors import Router, RoutingError


def generate_point_to_points(
    router: Router,
    lat: float,
    lon: float,
    spec: RouteSpec,
    destinations: list[Place],
    nearby_roads: list | None = None,
    detour_factor: float = DEFAULT_DETOUR_FACTOR,
) -> list[Candidate]:
    candidates: list[Candidate] = []
    for index, destination in enumerate(destinations[:3]):
        try:
            direct = router.route([(lon, lat), (destination.lon, destination.lat)])
        except RoutingError:
            continue
        direct_candidate = candidate_from_path(
            direct,
            spec,
            candidate_id=f"p{index + 1}",
            direction_deg=bearing_deg(lon, lat, destination.lon, destination.lat),
            nearby_roads=nearby_roads,
            minimum_share=0.0,
        )
        if direct_candidate is None:
            continue
        if within_tolerance(direct_candidate.distance_m, spec.distance_m):
            candidates.append(direct_candidate)
            continue
        if direct_candidate.distance_m > spec.distance_m:
            continue
        candidates.extend(
            _lengthen_short_route(
                router,
                lat,
                lon,
                spec,
                destination,
                direct_candidate.distance_m,
                nearby_roads,
                detour_factor,
                index,
            )
        )
    return candidates


def _lengthen_short_route(
    router: Router,
    lat: float,
    lon: float,
    spec: RouteSpec,
    destination: Place,
    direct_m: float,
    nearby_roads: list | None,
    detour_factor: float,
    index: int,
) -> list[Candidate]:
    straight_m = haversine_m(lon, lat, destination.lon, destination.lat)
    target_straight = spec.distance_m / detour_factor
    if straight_m >= target_straight:
        return []
    offset_m = 0.5 * sqrt(target_straight**2 - straight_m**2)
    mid_lat = (lat + destination.lat) / 2
    mid_lon = (lon + destination.lon) / 2
    heading = bearing_deg(lon, lat, destination.lon, destination.lat)
    candidates: list[Candidate] = []
    for side, turn in (("a", 90), ("b", -90)):
        via_lat, via_lon = destination_point(mid_lat, mid_lon, (heading + turn) % 360, offset_m)
        try:
            path = router.route([(lon, lat), (via_lon, via_lat), (destination.lon, destination.lat)])
        except RoutingError:
            continue
        candidate = candidate_from_path(
            path,
            spec,
            candidate_id=f"p{index + 1}{side}",
            direction_deg=heading,
            nearby_roads=nearby_roads,
        )
        if candidate is None:
            continue
        if abs(candidate.distance_m - spec.distance_m) < abs(direct_m - spec.distance_m):
            candidates.append(candidate)
    return candidates
