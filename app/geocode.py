import httpx

from app.config import ORS_API_KEY, PHOTON_BASE_URL
from app.engine.geo import haversine_m
from app.models import Place


class GeocodeError(Exception):
    pass


class PhotonGeocoder:
    def __init__(self, api_key: str = ORS_API_KEY, base_url: str = PHOTON_BASE_URL) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(timeout=20.0)

    def close(self) -> None:
        self._client.close()

    def search(
        self,
        query: str,
        lat: float | None = None,
        lon: float | None = None,
        limit: int = 5,
    ) -> list[Place]:
        params: dict[str, str | int | float] = {"q": query, "limit": limit}
        if lat is not None and lon is not None:
            params["lat"] = lat
            params["lon"] = lon
        payload = self._get("/api", params)
        return [_place_from_feature(feature, index) for index, feature in enumerate(payload.get("features", []))]

    def reverse(self, lat: float, lon: float) -> Place | None:
        payload = self._get("/reverse", {"lat": lat, "lon": lon, "limit": 1})
        features = payload.get("features") or []
        if not features:
            return None
        return _place_from_feature(features[0], 0)

    def places_within(
        self,
        query: str,
        lat: float,
        lon: float,
        max_distance_m: float,
        limit: int = 3,
    ) -> list[Place]:
        found = self.search(query, lat=lat, lon=lon, limit=8)
        nearby = [
            place
            for place in found
            if haversine_m(lon, lat, place.lon, place.lat) <= max_distance_m
        ]
        nearby.sort(key=lambda place: haversine_m(lon, lat, place.lon, place.lat))
        return nearby[:limit]

    def _get(self, path: str, params: dict) -> dict:
        response = self._client.get(
            f"{self.base_url}{path}",
            params=params,
            headers={"Authorization": self.api_key, "User-Agent": "running-route-generator/0.1"},
        )
        if response.status_code >= 400:
            raise GeocodeError(f"Geocoding failed with HTTP {response.status_code}")
        return response.json()


def _place_from_feature(feature: dict, index: int) -> Place:
    lon, lat = feature["geometry"]["coordinates"][:2]
    props = feature.get("properties") or {}
    name = props.get("name") or props.get("street") or props.get("city") or "Unnamed place"
    return Place(
        id=f"p{index + 1}",
        name=name,
        lat=float(lat),
        lon=float(lon),
        city=props.get("city") or props.get("locality"),
        region=props.get("state"),
        country=props.get("country"),
    )
