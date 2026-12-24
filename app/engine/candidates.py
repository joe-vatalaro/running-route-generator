from app.engine.metrics import path_metrics, trim_spurs
from app.engine.scoring import score_candidate, within_tolerance
from app.models import Candidate, RoutePath, RouteSpec


def candidate_from_path(
    path: RoutePath,
    spec: RouteSpec,
    candidate_id: str,
    direction_deg: float,
    nearby_roads: list | None = None,
    via_points: list[tuple[float, float]] | None = None,
    notice: str | None = None,
    repeat_share_override: float | None = None,
    trim: bool = True,
    minimum_share: float = 0.4,
) -> Candidate | None:
    trimmed = trim_spurs(path, via_points=via_points) if trim else path
    metrics = path_metrics(trimmed, spec.surface, nearby_roads)
    if metrics["distance_m"] < spec.distance_m * minimum_share:
        return None
    if repeat_share_override is not None:
        metrics["repeat_share"] = repeat_share_override
    return Candidate(
        id=candidate_id,
        direction_deg=direction_deg,
        coordinates=trimmed.coordinates,
        distance_m=metrics["distance_m"],
        climb_m=metrics["climb_m"],
        busy_share=metrics["busy_share"],
        repeat_share=metrics["repeat_share"],
        surface_mismatch=metrics["surface_mismatch"],
        score=score_candidate(metrics, spec),
        within_tolerance=within_tolerance(metrics["distance_m"], spec.distance_m),
        notice=notice,
        waytypes=trimmed.waytypes,
        surfaces=trimmed.surfaces,
    )
