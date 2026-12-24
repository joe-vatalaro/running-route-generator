from app.engine.geo import haversine_m
from app.models import Coordinate, RoutePath


def cut_path(path: RoutePath, distance_m: float) -> RoutePath | None:
    if distance_m <= 0 or len(path.coordinates) < 2:
        return None
    coordinates: list[Coordinate] = [path.coordinates[0]]
    waytypes: list[int] = []
    surfaces: list[int] = []
    travelled = 0.0
    for index, (start, end) in enumerate(zip(path.coordinates, path.coordinates[1:])):
        segment = haversine_m(start[0], start[1], end[0], end[1])
        if travelled + segment >= distance_m:
            remain = distance_m - travelled
            fraction = 0.0 if segment == 0 else remain / segment
            cut = (
                start[0] + (end[0] - start[0]) * fraction,
                start[1] + (end[1] - start[1]) * fraction,
                start[2] + (end[2] - start[2]) * fraction,
            )
            coordinates.append(cut)
            waytypes.append(path.waytypes[index])
            surfaces.append(path.surfaces[index])
            return RoutePath(coordinates=coordinates, waytypes=waytypes, surfaces=surfaces)
        coordinates.append(end)
        waytypes.append(path.waytypes[index])
        surfaces.append(path.surfaces[index])
        travelled += segment
    return None


def mirror_path(path: RoutePath) -> RoutePath:
    outbound = path.coordinates
    inbound = list(reversed(outbound[:-1]))
    coordinates = outbound + inbound
    waytypes = path.waytypes + list(reversed(path.waytypes))
    surfaces = path.surfaces + list(reversed(path.surfaces))
    return RoutePath(coordinates=coordinates, waytypes=waytypes, surfaces=surfaces)


def join_paths(first: RoutePath, second: RoutePath) -> RoutePath:
    if not first.coordinates:
        return second
    if not second.coordinates:
        return first
    coordinates = first.coordinates + second.coordinates[1:]
    waytypes = first.waytypes + second.waytypes
    surfaces = first.surfaces + second.surfaces
    return RoutePath(coordinates=coordinates, waytypes=waytypes, surfaces=surfaces)
