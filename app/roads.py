import httpx

from app.config import OVERPASS_URLS

STATE_HIGHWAYS = {
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
}
THROUGH_HIGHWAYS = {
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
}


class RoadLookup:
    def __init__(self, urls: list[str] | None = None) -> None:
        self.urls = urls or OVERPASS_URLS
        self._client = httpx.Client(timeout=45.0)
        self._cache: dict[tuple[float, float, float, float], list[dict]] = {}

    def close(self) -> None:
        self._client.close()

    def nearby_roads(self, south: float, west: float, north: float, east: float) -> list[dict]:
        key = (round(south, 3), round(west, 3), round(north, 3), round(east, 3))
        if key in self._cache:
            return self._cache[key]
        query = f"""
        [out:json][timeout:25];
        (
          way["highway"~"^(motorway|trunk|primary|secondary|tertiary|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$"]({south},{west},{north},{east});
        );
        out geom;
        """
        payload = self._post(query)
        roads = []
        for element in payload.get("elements", []):
            highway = (element.get("tags") or {}).get("highway")
            geometry = element.get("geometry") or []
            if not highway or len(geometry) < 2:
                continue
            weight = 1.0 if highway in STATE_HIGHWAYS else 0.6 if highway in THROUGH_HIGHWAYS else 0.0
            if weight == 0:
                continue
            roads.append(
                {
                    "weight": weight,
                    "coordinates": [(point["lon"], point["lat"]) for point in geometry],
                }
            )
        self._cache[key] = roads
        return roads

    def _post(self, query: str) -> dict:
        headers = {"User-Agent": "running-route-generator/0.1 (personal project)"}
        last_error = "Overpass lookup failed"
        for url in self.urls:
            try:
                response = self._client.post(url, data={"data": query}, headers=headers)
            except httpx.HTTPError as error:
                last_error = str(error)
                continue
            if response.status_code == 200:
                return response.json()
            last_error = f"HTTP {response.status_code}"
        raise RuntimeError(last_error)


def bbox_for_points(points: list[tuple[float, float]], pad_deg: float = 0.01) -> tuple[float, float, float, float]:
    lats = [lat for _, lat in points]
    lons = [lon for lon, _ in points]
    return min(lats) - pad_deg, min(lons) - pad_deg, max(lats) + pad_deg, max(lons) + pad_deg
