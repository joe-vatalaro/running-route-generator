from __future__ import annotations

import threading
import time
from collections import deque
from typing import Protocol

import httpx

from app.config import ORS_API_KEY, ORS_CALLS_PER_MINUTE, ORS_DIRECTIONS_URL
from app.models import Coordinate, RoutePath


class RoutingError(Exception):
    pass


class BusyError(RoutingError):
    pass


class Router(Protocol):
    def route(self, points: list[tuple[float, float]], options: dict | None = None) -> RoutePath:
        ...


class RateLimiter:
    def __init__(self, calls_per_minute: int) -> None:
        self.calls_per_minute = calls_per_minute
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def wait(self, timeout_s: float | None = None) -> None:
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        while True:
            with self._lock:
                now = time.monotonic()
                while self._timestamps and now - self._timestamps[0] >= 60:
                    self._timestamps.popleft()
                if len(self._timestamps) < self.calls_per_minute:
                    self._timestamps.append(now)
                    return
                sleep_for = 60 - (now - self._timestamps[0]) + 0.05
            if deadline is not None and time.monotonic() + sleep_for > deadline:
                raise BusyError("busy, try again")
            time.sleep(max(sleep_for, 0.05))


class OrsRouter:
    def __init__(
        self,
        api_key: str = ORS_API_KEY,
        url: str = ORS_DIRECTIONS_URL,
        limiter: RateLimiter | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        if not api_key:
            raise RoutingError("ORS_API_KEY is missing")
        self.api_key = api_key
        self.url = url
        self.limiter = limiter or RateLimiter(ORS_CALLS_PER_MINUTE)
        self.timeout_s = timeout_s
        self.call_count = 0
        self.wait_timeout_s: float | None = None
        self._client = httpx.Client(timeout=timeout_s)
        self._budget_lock = threading.Lock()
        self._route_lock = threading.Lock()
        self._search_state = threading.local()

    @property
    def search_call_limit(self) -> int | None:
        return getattr(self._search_state, "limit", None)

    def close(self) -> None:
        self._client.close()

    def begin_search(self, call_limit: int) -> None:
        self._search_state.start = self.call_count
        self._search_state.limit = call_limit
        self._search_state.used = 0

    def end_search(self) -> None:
        self._search_state.limit = None
        self._search_state.used = 0

    def _search_budget_exhausted(self) -> bool:
        limit = getattr(self._search_state, "limit", None)
        if limit is None:
            return False
        return getattr(self._search_state, "used", 0) >= limit

    def route(self, points: list[tuple[float, float]], options: dict | None = None) -> RoutePath:
        request_options = {
            "avoid_features": ["ferries", "steps"],
        }
        if options:
            request_options.update(options)

        with self._route_lock:
            try:
                return self._post(points, request_options)
            except RoutingError as error:
                if "steps" in request_options.get("avoid_features", []) and _is_no_route(error):
                    retry_options = dict(request_options)
                    retry_options["avoid_features"] = [
                        feature for feature in retry_options["avoid_features"] if feature != "steps"
                    ]
                    return self._post(points, retry_options)
                raise

    def _post(self, points: list[tuple[float, float]], options: dict) -> RoutePath:
        response = None
        for attempt in range(4):
            if self._search_budget_exhausted():
                raise RoutingError("ORS call budget exhausted")
            self.limiter.wait(self.wait_timeout_s)
            with self._budget_lock:
                self.call_count += 1
                if getattr(self._search_state, "limit", None) is not None:
                    self._search_state.used = getattr(self._search_state, "used", 0) + 1
            response = self._client.post(
                self.url,
                headers={
                    "Authorization": self.api_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json, application/geo+json",
                },
                json={
                    "coordinates": [[lon, lat] for lon, lat in points],
                    "elevation": True,
                    "extra_info": ["waytype", "surface", "steepness"],
                    "instructions": False,
                    "radiuses": _snap_radiuses(len(points)),
                    "options": options,
                },
            )
            if response.status_code != 429:
                break
            time.sleep(65)
        if response is None or response.status_code >= 400:
            raise RoutingError(_error_message(response) if response is not None else "ORS request failed")
        payload = response.json()
        features = payload.get("features") or []
        if not features:
            raise RoutingError("ORS returned no route")
        return path_from_geojson(features[0])


def path_from_geojson(feature: dict) -> RoutePath:
    raw_coords = feature["geometry"]["coordinates"]
    coordinates: list[Coordinate] = []
    for point in raw_coords:
        lon = float(point[0])
        lat = float(point[1])
        ele = float(point[2]) if len(point) > 2 else 0.0
        coordinates.append((lon, lat, ele))
    extras = feature.get("properties", {}).get("extras", {})
    waytypes = _values_per_segment(extras.get("waytype", {}).get("values", []), len(coordinates))
    surfaces = _values_per_segment(extras.get("surface", {}).get("values", []), len(coordinates))
    return RoutePath(coordinates=coordinates, waytypes=waytypes, surfaces=surfaces)


def _snap_radiuses(point_count: int) -> list[float]:
    if point_count <= 2:
        return [400] * point_count
    return [400, *([1500] * (point_count - 2)), 400]


def _values_per_segment(values: list, coordinate_count: int) -> list[int]:
    segment_count = max(coordinate_count - 1, 0)
    per_segment = [0] * segment_count
    for item in values:
        start, end, value = int(item[0]), int(item[1]), int(item[2])
        for index in range(start, min(end, segment_count)):
            per_segment[index] = value
    return per_segment


def _error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return f"ORS HTTP {response.status_code}"
    error = payload.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error)
    if error:
        return str(error)
    return f"ORS HTTP {response.status_code}"


def _is_no_route(error: RoutingError) -> bool:
    text = str(error).lower()
    return "route" in text or "404" in text or "could not find" in text
