from app.engine.candidates import candidate_from_path
from app.engine.geo import bearing_deg, destination_point, haversine_m
from app.engine.paths import cut_path, mirror_path
from app.engine.waypoints import DEFAULT_DETOUR_FACTOR, compass_directions
from app.models import Candidate, Place, RouteSpec
from app.ors import Router, RoutingError


def generate_out_and_backs(
    router: Router,
    lat: float,
    lon: float,
    spec: RouteSpec,
    seed: int = 1,
    nearby_roads: list | None = None,
    via_places: list[Place] | None = None,
    detour_factor: float = DEFAULT_DETOUR_FACTOR,
) -> list[Candidate]:
    via_places = via_places or []
    aims = _aim_points(lat, lon, spec, via_places, detour_factor, seed)
    candidates: list[Candidate] = []
    for index, (heading, aim_lat, aim_lon, notice) in enumerate(aims):
        try:
            path = router.route([(lon, lat), (aim_lon, aim_lat)])
        except RoutingError:
            continue
        half = cut_path(path, spec.distance_m / 2)
        if half is None:
            continue
        candidate = candidate_from_path(
            mirror_path(half),
            spec,
            candidate_id=f"o{index + 1}",
            direction_deg=heading,
            nearby_roads=nearby_roads,
            via_points=[(place.lon, place.lat) for place in via_places],
            notice=notice,
            repeat_share_override=0.0,
            trim=False,
        )
        if candidate is not None:
            candidates.append(candidate)
        if len(candidates) >= 8:
            break
    return candidates


def _aim_points(
    lat: float,
    lon: float,
    spec: RouteSpec,
    via_places: list[Place],
    detour_factor: float,
    seed: int,
) -> list[tuple[float, float, float, str | None]]:
    reach_m = 1.8 * spec.distance_m / (2 * detour_factor)
    if via_places:
        place = via_places[0]
        heading = bearing_deg(lon, lat, place.lon, place.lat)
        distance = haversine_m(lon, lat, place.lon, place.lat)
        if distance > spec.distance_m / 2:
            fraction = (spec.distance_m / 2) / max(distance, 1.0)
            aim_lat = lat + (place.lat - lat) * fraction
            aim_lon = lon + (place.lon - lon) * fraction
            notice = f"Turned around before {place.name} to keep the distance."
            return [(heading, aim_lat, aim_lon, notice)]
        return [(heading, place.lat, place.lon, None)]

    aims = []
    for heading in compass_directions(offset_deg=(seed * 17) % 60):
        aim_lat, aim_lon = destination_point(lat, lon, heading, reach_m)
        aims.append((heading, aim_lat, aim_lon, None))
    return aims
