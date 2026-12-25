from typing import Literal

from pydantic import BaseModel, Field

Coordinate = tuple[float, float, float]


class RouteSpec(BaseModel):
    distance_m: float = Field(default=5000, ge=500, le=50_000)
    shape: Literal["loop", "out_and_back", "point_to_point"] = "loop"
    destination: str | None = None
    via: list[str] = Field(default_factory=list, max_length=2)
    hills: Literal["any", "avoid", "avoid_strong", "seek", "seek_strong"] = "any"
    busy_roads: Literal["any", "avoid", "avoid_strong"] = "avoid"
    surface: Literal["any", "paved", "soft"] = "any"
    surface_weight: Literal[0, 1, 3] = 0
    assumptions: list[str] = Field(default_factory=list)


class RoutePath(BaseModel):
    coordinates: list[Coordinate]
    waytypes: list[int]
    surfaces: list[int]


class Candidate(BaseModel):
    id: str
    direction_deg: float
    coordinates: list[Coordinate]
    distance_m: float
    climb_m: float
    busy_share: float
    repeat_share: float
    surface_mismatch: float
    score: float
    within_tolerance: bool
    notice: str | None = None
    waytypes: list[int] = []
    surfaces: list[int] = []


class Place(BaseModel):
    id: str
    name: str
    lat: float
    lon: float
    detail: str | None = None
    city: str | None = None
    region: str | None = None
    country: str | None = None


class SearchResult(BaseModel):
    candidates: list[Candidate]
    chosen: list[Candidate]
    assumptions: list[str]
    notice: str | None = None
    ors_calls: int = 0
