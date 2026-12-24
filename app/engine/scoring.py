from app.engine.geo import haversine_m
from app.engine.metrics import SAMPLE_EVERY_M, sample_every
from app.models import Candidate, Coordinate, RouteSpec

DISTANCE_TOLERANCE = 0.15
DUPLICATE_SHARE = 0.60
DUPLICATE_NEAR_M = 20.0


def preference_weight(value: str) -> int:
    if value == "any":
        return 0
    if value.endswith("_strong"):
        return 3
    return 1


def score_candidate(metrics: dict[str, float], spec: RouteSpec) -> float:
    distance_error = abs(metrics["distance_m"] - spec.distance_m) / spec.distance_m
    distance_factor = min(distance_error / DISTANCE_TOLERANCE, 1.0)

    climb_per_km = metrics["climb_m"] / max(metrics["distance_m"] / 1000, 0.001)
    hills_factor = min(climb_per_km / 20, 1.0)
    if spec.hills.startswith("seek"):
        hills_factor = 1.0 - hills_factor

    repeat_weight = 0 if spec.shape == "out_and_back" else 1
    return (
        3 * distance_factor
        + preference_weight(spec.hills) * hills_factor
        + preference_weight(spec.busy_roads) * metrics["busy_share"]
        + repeat_weight * metrics["repeat_share"]
        + spec.surface_weight * metrics["surface_mismatch"]
    )


def within_tolerance(distance_m: float, target_m: float) -> bool:
    return abs(distance_m - target_m) / target_m <= DISTANCE_TOLERANCE


def is_near_duplicate(first: list[Coordinate], second: list[Coordinate]) -> bool:
    return _share_near(first, second) > DUPLICATE_SHARE or _share_near(second, first) > DUPLICATE_SHARE


def select_distinct(candidates: list[Candidate], limit: int = 3) -> list[Candidate]:
    ranked = sorted(candidates, key=lambda candidate: candidate.score)
    chosen: list[Candidate] = []
    for candidate in ranked:
        if any(is_near_duplicate(candidate.coordinates, kept.coordinates) for kept in chosen):
            continue
        chosen.append(candidate)
        if len(chosen) == limit:
            break
    return chosen


def keep_in_tolerance_or_closest(candidates: list[Candidate], target_m: float) -> list[Candidate]:
    inside = [candidate for candidate in candidates if candidate.within_tolerance]
    if inside:
        return inside
    if not candidates:
        return []
    closest = min(candidates, key=lambda candidate: abs(candidate.distance_m - target_m))
    return [closest]


def _share_near(first: list[Coordinate], second: list[Coordinate]) -> float:
    samples = sample_every(first, SAMPLE_EVERY_M)
    others = sample_every(second, SAMPLE_EVERY_M)
    if not samples or not others:
        return 0.0
    hits = 0
    for point in samples:
        nearest = min(haversine_m(point[0], point[1], other[0], other[1]) for other in others)
        if nearest <= DUPLICATE_NEAR_M:
            hits += 1
    return hits / len(samples)
