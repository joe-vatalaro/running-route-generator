from random import Random

from app.engine.candidates import candidate_from_path
from app.engine.geo import destination_point
from app.engine.scoring import select_distinct, within_tolerance
from app.engine.waypoints import compass_directions, loop_radius_m, loop_waypoints
from app.models import Candidate, Place, RouteSpec
from app.ors import Router, RoutingError

MAX_RESIZES = 4
MAX_ORS_CALLS = 16
RESIZE_MIN = 0.6
RESIZE_MAX = 1.6
BACKUP_DIRECTION_OFFSET = 30


def generate_loops(
    router: Router,
    lat: float,
    lon: float,
    spec: RouteSpec,
    seed: int = 1,
    quiet: bool = False,
    detour_factor: float = 1.3,
    nearby_roads: list | None = None,
    via_places: list[Place] | None = None,
    directions: list[float] | None = None,
) -> list[Candidate]:
    rng = Random(seed)
    offset = rng.uniform(0, 60)
    directions = directions or compass_directions(offset_deg=offset)
    options = _route_options(quiet)
    start_calls = getattr(router, "call_count", 0)
    via_places = via_places or []
    managed_budget = hasattr(router, "begin_search") and getattr(router, "search_call_limit", None) is None
    if managed_budget:
        router.begin_search(MAX_ORS_CALLS)

    attempts: list[_Attempt] = []
    try:
        for index, direction in enumerate(directions):
            if _calls_used(router, start_calls) >= MAX_ORS_CALLS:
                break
            attempt = _route_loop(
                router=router,
                lat=lat,
                lon=lon,
                spec=spec,
                direction=direction,
                rng=Random(seed + index + 1),
                options=options,
                detour_factor=detour_factor,
                radius_scale=1.0,
                candidate_id=f"c{index + 1}",
                nearby_roads=nearby_roads,
                via_places=via_places,
            )
            if attempt is not None:
                attempts.append(attempt)

        attempts = _resize_misses(
            router, lat, lon, spec, attempts, seed, options, detour_factor, start_calls,
            nearby_roads, via_places,
        )

        if _distinct_in_tolerance(attempts, spec) < 3:
            for index, direction in enumerate(directions):
                if _calls_used(router, start_calls) >= MAX_ORS_CALLS:
                    break
                backup = (direction + BACKUP_DIRECTION_OFFSET) % 360
                attempt = _route_loop(
                    router=router,
                    lat=lat,
                    lon=lon,
                    spec=spec,
                    direction=backup,
                    rng=Random(seed + index + 31),
                    options=options,
                    detour_factor=detour_factor,
                    radius_scale=1.0,
                    candidate_id=f"b{index + 1}",
                    nearby_roads=nearby_roads,
                    via_places=via_places,
                )
                if attempt is not None:
                    attempts.append(attempt)
            attempts = _resize_misses(
                router, lat, lon, spec, attempts, seed + 50, options, detour_factor, start_calls,
                nearby_roads, via_places,
            )
    finally:
        if managed_budget:
            router.end_search()
    return [attempt.candidate for attempt in attempts]


class _Attempt:
    def __init__(self, candidate: Candidate, direction: float, radius_scale: float) -> None:
        self.candidate = candidate
        self.direction = direction
        self.radius_scale = radius_scale


def _route_loop(
    router: Router,
    lat: float,
    lon: float,
    spec: RouteSpec,
    direction: float,
    rng: Random,
    options: dict,
    detour_factor: float,
    radius_scale: float,
    candidate_id: str,
    nearby_roads: list | None = None,
    via_places: list[Place] | None = None,
) -> _Attempt | None:
    via_places = via_places or []
    if via_places:
        radius_m = loop_radius_m(spec.distance_m, detour_factor) * radius_scale
        offset_lat, offset_lon = destination_point(lat, lon, direction, radius_m)
        points = [(lon, lat), (via_places[0].lon, via_places[0].lat), (offset_lon, offset_lat), (lon, lat)]
    else:
        waypoints = loop_waypoints(
            lat=lat,
            lon=lon,
            direction_deg=direction,
            distance_m=spec.distance_m,
            rng=rng,
            detour_factor=detour_factor,
            radius_scale=radius_scale,
        )
        points = [(lon, lat), *waypoints, (lon, lat)]
    try:
        path = router.route(points, options)
    except RoutingError as error:
        if "budget" not in str(error).lower():
            print(f"route failed ({candidate_id}, {direction:.0f}°): {error}")
        return None
    candidate = candidate_from_path(
        path,
        spec,
        candidate_id,
        direction,
        nearby_roads=nearby_roads,
        via_points=[(place.lon, place.lat) for place in via_places],
    )
    if candidate is None:
        return None
    return _Attempt(candidate, direction, radius_scale)


def _route_options(quiet: bool) -> dict:
    options: dict = {"avoid_features": ["ferries", "steps"]}
    if quiet:
        options["profile_params"] = {"weightings": {"quiet": 1}}
    return options


def _resize_misses(
    router: Router,
    lat: float,
    lon: float,
    spec: RouteSpec,
    attempts: list[_Attempt],
    seed: int,
    options: dict,
    detour_factor: float,
    start_calls: int,
    nearby_roads: list | None = None,
    via_places: list[Place] | None = None,
) -> list[_Attempt]:
    misses = [
        attempt
        for attempt in attempts
        if not within_tolerance(attempt.candidate.distance_m, spec.distance_m)
    ]
    misses.sort(key=lambda attempt: abs(attempt.candidate.distance_m - spec.distance_m))
    resized_count = 0
    for attempt in misses:
        if resized_count >= MAX_RESIZES or _calls_used(router, start_calls) >= MAX_ORS_CALLS:
            break
        scale = spec.distance_m / max(attempt.candidate.distance_m, 1.0)
        scale = min(max(scale, RESIZE_MIN), RESIZE_MAX)
        resized = _route_loop(
            router=router,
            lat=lat,
            lon=lon,
            spec=spec,
            direction=attempt.direction,
            rng=Random(seed + int(attempt.direction) + 17),
            options=options,
            detour_factor=detour_factor,
            radius_scale=attempt.radius_scale * scale,
            candidate_id=attempt.candidate.id + "r",
            nearby_roads=nearby_roads,
            via_places=via_places,
        )
        resized_count += 1
        if resized is None:
            continue
        if abs(resized.candidate.distance_m - spec.distance_m) < abs(
            attempt.candidate.distance_m - spec.distance_m
        ):
            attempts = [resized if item is attempt else item for item in attempts]
    return attempts


def _distinct_in_tolerance(attempts: list[_Attempt], spec: RouteSpec) -> int:
    inside = [
        attempt.candidate
        for attempt in attempts
        if within_tolerance(attempt.candidate.distance_m, spec.distance_m)
    ]
    return len(select_distinct(inside, limit=3))


def _calls_used(router: Router, start_calls: int) -> int:
    used = getattr(getattr(router, "_search_state", None), "used", None)
    if used is not None:
        return used
    return getattr(router, "call_count", 0) - start_calls
