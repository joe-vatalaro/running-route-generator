from app.engine.loops import MAX_ORS_CALLS, generate_loops
from app.engine.metrics import busy_share
from app.engine.out_and_back import generate_out_and_backs
from app.engine.point_to_point import generate_point_to_points
from app.engine.scoring import keep_in_tolerance_or_closest, score_candidate, select_distinct
from app.models import Candidate, RoutePath
from app.engine.waypoints import DEFAULT_DETOUR_FACTOR
from app.geocode import GeocodeError, PhotonGeocoder
from app.models import Place, RouteSpec, SearchResult
from app.ors import OrsRouter, RoutingError
from app.roads import RoadLookup, bbox_for_points


def generate_routes(
    router: OrsRouter,
    geocoder: PhotonGeocoder,
    roads: RoadLookup,
    lat: float,
    lon: float,
    spec: RouteSpec,
    seed: int = 1,
    directions: list[float] | None = None,
    via_places: list[Place] | None = None,
    destinations: list[Place] | None = None,
) -> SearchResult:
    assumptions = list(spec.assumptions)
    notice = None
    start_calls = router.call_count
    router.begin_search(MAX_ORS_CALLS)
    try:
        via_places = via_places if via_places is not None else _resolve_via(geocoder, spec, lat, lon)
        nearby_roads = _load_roads(roads, lat, lon, spec)
        if spec.shape == "loop":
            candidates = generate_loops(
                router,
                lat,
                lon,
                spec,
                seed=seed,
                nearby_roads=nearby_roads,
                via_places=via_places,
                directions=directions,
            )
        elif spec.shape == "out_and_back":
            candidates = generate_out_and_backs(
                router, lat, lon, spec, seed=seed, nearby_roads=nearby_roads, via_places=via_places
            )
        else:
            destinations = destinations if destinations is not None else _resolve_destination(geocoder, spec, lat, lon)
            if not destinations:
                return SearchResult(
                    candidates=[],
                    chosen=[],
                    assumptions=assumptions,
                    notice="Could not find that destination. Try a different name or an address.",
                    ors_calls=router.call_count - start_calls,
                )
            candidates = generate_point_to_points(
                router, lat, lon, spec, destinations, nearby_roads=nearby_roads
            )
    except RoutingError as error:
        return SearchResult(
            candidates=[],
            chosen=[],
            assumptions=assumptions,
            notice="Routing is unavailable right now.",
            ors_calls=router.call_count - start_calls,
        )
    finally:
        router.end_search()

    if not nearby_roads and candidates:
        nearby_roads = _load_roads_for_candidates(roads, candidates)
    if nearby_roads:
        candidates = [_with_busy_roads(candidate, spec, nearby_roads) for candidate in candidates]

    usable = keep_in_tolerance_or_closest(candidates, spec.distance_m)
    chosen = select_distinct(usable, limit=3)
    if not candidates:
        notice = "Start is not near a mapped path. Move the pin and try again."
    elif candidates and not any(candidate.within_tolerance for candidate in chosen):
        notice = f"No route came within 15% of {round(spec.distance_m)} m."
    elif len(chosen) < 3:
        notice = "Fewer than three distinct routes were found."
    notices = [candidate.notice for candidate in chosen if candidate.notice]
    if notices and notice is None:
        notice = notices[0]
    return SearchResult(
        candidates=candidates,
        chosen=chosen,
        assumptions=assumptions,
        notice=notice,
        ors_calls=router.call_count - start_calls,
    )


def _resolve_via(geocoder: PhotonGeocoder, spec: RouteSpec, lat: float, lon: float) -> list[Place]:
    places: list[Place] = []
    for name in spec.via:
        found = geocoder.places_within(name, lat, lon, max_distance_m=spec.distance_m, limit=1)
        if found:
            places.append(found[0])
    return places


def _resolve_destination(
    geocoder: PhotonGeocoder, spec: RouteSpec, lat: float, lon: float
) -> list[Place]:
    if not spec.destination:
        return []
    max_distance = spec.distance_m / DEFAULT_DETOUR_FACTOR
    try:
        return geocoder.places_within(spec.destination, lat, lon, max_distance, limit=3)
    except GeocodeError:
        return []


def _load_roads(roads: RoadLookup, lat: float, lon: float, spec: RouteSpec) -> list[dict]:
    reach_m = spec.distance_m / DEFAULT_DETOUR_FACTOR
    pad_deg = max(0.02, reach_m / 111_000)
    south, west, north, east = bbox_for_points([(lon, lat)], pad_deg=pad_deg)
    try:
        return roads.nearby_roads(south, west, north, east)
    except Exception:
        return []


def _load_roads_for_candidates(roads: RoadLookup, candidates: list[Candidate]) -> list[dict]:
    points = [(point[0], point[1]) for candidate in candidates for point in candidate.coordinates]
    if not points:
        return []
    south, west, north, east = bbox_for_points(points, pad_deg=0.005)
    try:
        return roads.nearby_roads(south, west, north, east)
    except Exception:
        return []


def _with_busy_roads(candidate: Candidate, spec: RouteSpec, nearby_roads: list[dict]) -> Candidate:
    path = RoutePath(
        coordinates=candidate.coordinates,
        waytypes=candidate.waytypes or [0] * max(len(candidate.coordinates) - 1, 0),
        surfaces=candidate.surfaces or [0] * max(len(candidate.coordinates) - 1, 0),
    )
    updated_busy = busy_share(path, nearby_roads)
    metrics = {
        "distance_m": candidate.distance_m,
        "climb_m": candidate.climb_m,
        "busy_share": updated_busy,
        "repeat_share": candidate.repeat_share,
        "surface_mismatch": candidate.surface_mismatch,
    }
    return candidate.model_copy(
        update={"busy_share": updated_busy, "score": score_candidate(metrics, spec)}
    )
