from app.engine.geo import distance_to_segment_m, haversine_m, path_length_m, segment_lengths_m
from app.models import Coordinate, RoutePath

CLIMB_THRESHOLD_M = 6.0
CLIMB_SAMPLE_M = 30.0
CLIMB_MEDIAN_WINDOW = 7
SPUR_MAX_M = 400.0
SPUR_SNAP_M = 25.0
SAMPLE_EVERY_M = 25.0
REPEAT_NEAR_M = 20.0
STATE_ROAD = 1
THROUGH_ROAD = 2
FOOTWAY_TYPES = {4, 5, 6, 7, 8}
PAVED_SURFACES = {1, 3, 4, 14}
SOFT_SURFACES = {2, 8, 10, 11, 12, 15, 17}
NEARBY_ROAD_M = 25.0


def trim_spurs(path: RoutePath, via_points: list[tuple[float, float]] | None = None) -> RoutePath:
    via_points = via_points or []
    kept = list(range(len(path.coordinates)))

    changed = True
    while changed and len(kept) >= 4:
        changed = False
        coordinates = [path.coordinates[index] for index in kept]
        spur = _find_spur(coordinates, via_points)
        if spur is None:
            break
        start, end = spur
        kept = kept[: start + 1] + kept[end:]
        kept = _drop_duplicate_neighbour_indices(path.coordinates, kept)
        changed = True

    return _path_from_indices(path, kept)


def climb_m(coordinates: list[Coordinate], threshold_m: float = CLIMB_THRESHOLD_M) -> float:
    if len(coordinates) < 2:
        return 0.0
    elevations = _smoothed_elevations(coordinates)
    gain = 0.0
    reference = elevations[0]
    for elevation in elevations[1:]:
        delta = elevation - reference
        if delta >= threshold_m:
            gain += delta
            reference = elevation
        elif delta <= -threshold_m:
            reference = elevation
    return gain


def busy_share(path: RoutePath, nearby_roads: list | None = None) -> float:
    lengths = segment_lengths_m(path.coordinates)
    total = sum(lengths)
    if total <= 0:
        return 0.0
    busy = 0.0
    for index, (length, waytype) in enumerate(zip(lengths, path.waytypes)):
        busy += length * _segment_busy_weight(path, index, waytype, nearby_roads)
    return busy / total


def surface_mismatch(path: RoutePath, surface: str) -> float:
    if surface == "any":
        return 0.0
    lengths = segment_lengths_m(path.coordinates)
    total = sum(lengths)
    if total <= 0:
        return 0.0
    wanted = PAVED_SURFACES if surface == "paved" else SOFT_SURFACES
    mismatch = 0.0
    for length, code in zip(lengths, path.surfaces):
        if code == 0:
            mismatch += 0.5 * length
        elif code not in wanted:
            mismatch += length
    return mismatch / total


def repeat_share(coordinates: list[Coordinate]) -> float:
    samples = sample_every(coordinates, SAMPLE_EVERY_M)
    if len(samples) < 3:
        return 0.0
    repeated = 0
    for i, point in enumerate(samples):
        for j, other in enumerate(samples):
            if abs(i - j) * SAMPLE_EVERY_M < 40:
                continue
            if _near_loop_closure(i, j, len(samples)):
                continue
            if haversine_m(point[0], point[1], other[0], other[1]) <= REPEAT_NEAR_M:
                repeated += 1
                break
    return repeated / len(samples)


def sample_every(coordinates: list[Coordinate], every_m: float) -> list[Coordinate]:
    if not coordinates:
        return []
    samples = [coordinates[0]]
    carried = 0.0
    for start, end in zip(coordinates, coordinates[1:]):
        segment = haversine_m(start[0], start[1], end[0], end[1])
        if segment <= 0:
            continue
        remaining = every_m - carried
        travelled = remaining
        while travelled <= segment:
            fraction = travelled / segment
            samples.append(
                (
                    start[0] + (end[0] - start[0]) * fraction,
                    start[1] + (end[1] - start[1]) * fraction,
                    start[2] + (end[2] - start[2]) * fraction,
                )
            )
            travelled += every_m
        carried = segment - (travelled - every_m)
    if samples[-1] != coordinates[-1]:
        samples.append(coordinates[-1])
    return samples


def path_metrics(path: RoutePath, surface: str = "any", nearby_roads: list | None = None) -> dict[str, float]:
    return {
        "distance_m": path_length_m(path.coordinates),
        "climb_m": climb_m(path.coordinates),
        "busy_share": busy_share(path, nearby_roads),
        "repeat_share": repeat_share(path.coordinates),
        "surface_mismatch": surface_mismatch(path, surface),
    }


def _smoothed_elevations(coordinates: list[Coordinate]) -> list[float]:
    samples = sample_every(coordinates, CLIMB_SAMPLE_M)
    elevations = [point[2] for point in samples]
    if len(elevations) < CLIMB_MEDIAN_WINDOW:
        return elevations
    half = CLIMB_MEDIAN_WINDOW // 2
    smoothed: list[float] = []
    for index in range(len(elevations)):
        start = max(0, index - half)
        end = min(len(elevations), index + half + 1)
        window = sorted(elevations[start:end])
        smoothed.append(window[len(window) // 2])
    return smoothed


def _segment_busy_weight(
    path: RoutePath,
    index: int,
    waytype: int,
    nearby_roads: list | None,
) -> float:
    if waytype == STATE_ROAD:
        return 1.0
    if waytype == THROUGH_ROAD:
        return 0.6
    if nearby_roads and waytype in FOOTWAY_TYPES:
        start = path.coordinates[index]
        end = path.coordinates[index + 1]
        mid_lon = (start[0] + end[0]) / 2
        mid_lat = (start[1] + end[1]) / 2
        return _nearby_road_weight(mid_lon, mid_lat, nearby_roads)
    return 0.0


def _nearby_road_weight(lon: float, lat: float, nearby_roads: list) -> float:
    best = 0.0
    for road in nearby_roads:
        weight = road["weight"]
        coords = road["coordinates"]
        for start, end in zip(coords, coords[1:]):
            gap = distance_to_segment_m(lon, lat, start[0], start[1], end[0], end[1])
            if gap <= NEARBY_ROAD_M:
                best = max(best, weight)
                if best >= 1.0:
                    return 1.0
    return best


def _find_spur(
    coordinates: list[Coordinate],
    via_points: list[tuple[float, float]],
) -> tuple[int, int] | None:
    cumulative = [0.0]
    for start, end in zip(coordinates, coordinates[1:]):
        cumulative.append(cumulative[-1] + haversine_m(start[0], start[1], end[0], end[1]))

    for start in range(len(coordinates) - 2):
        for end in range(start + 2, len(coordinates)):
            outbound_and_back = cumulative[end] - cumulative[start]
            if outbound_and_back < 40:
                continue
            if outbound_and_back > SPUR_MAX_M * 2:
                break
            gap = haversine_m(
                coordinates[start][0],
                coordinates[start][1],
                coordinates[end][0],
                coordinates[end][1],
            )
            if gap > SPUR_SNAP_M:
                continue
            stub = coordinates[start : end + 1]
            if not _is_retrace(stub):
                continue
            if _covers_via(stub, via_points):
                continue
            return (start, end)
    return None


def _is_retrace(coordinates: list[Coordinate]) -> bool:
    start = coordinates[0]
    farthest_index = max(
        range(len(coordinates)),
        key=lambda index: haversine_m(start[0], start[1], coordinates[index][0], coordinates[index][1]),
    )
    if farthest_index == 0 or farthest_index == len(coordinates) - 1:
        return False
    outbound = coordinates[: farthest_index + 1]
    inbound = coordinates[farthest_index:]
    step = max(1, len(outbound) // 8)
    samples = outbound[::step]
    hits = 0
    for point in samples:
        nearest = min(haversine_m(point[0], point[1], other[0], other[1]) for other in inbound)
        if nearest <= SPUR_SNAP_M:
            hits += 1
    return hits / len(samples) >= 0.7


def _covers_via(coordinates: list[Coordinate], via_points: list[tuple[float, float]]) -> bool:
    for lon, lat in via_points:
        for point in coordinates:
            if haversine_m(lon, lat, point[0], point[1]) <= 40:
                return True
    return False


def _path_from_indices(path: RoutePath, kept: list[int]) -> RoutePath:
    coordinates = [path.coordinates[index] for index in kept]
    waytypes: list[int] = []
    surfaces: list[int] = []
    for start, end in zip(kept, kept[1:]):
        if end == start + 1:
            waytypes.append(path.waytypes[start])
            surfaces.append(path.surfaces[start])
        else:
            waytypes.append(0)
            surfaces.append(0)
    return RoutePath(coordinates=coordinates, waytypes=waytypes, surfaces=surfaces)


def _drop_duplicate_neighbour_indices(coordinates: list[Coordinate], kept: list[int]) -> list[int]:
    if not kept:
        return kept
    cleaned = [kept[0]]
    for index in kept[1:]:
        previous = coordinates[cleaned[-1]]
        point = coordinates[index]
        if haversine_m(previous[0], previous[1], point[0], point[1]) < 1:
            if index == kept[-1]:
                cleaned[-1] = index
            continue
        cleaned.append(index)
    return cleaned


def _near_loop_closure(i: int, j: int, sample_count: int) -> bool:
    from_start = min(i, j)
    from_end = sample_count - 1 - max(i, j)
    return from_start * SAMPLE_EVERY_M < 40 and from_end * SAMPLE_EVERY_M < 40
