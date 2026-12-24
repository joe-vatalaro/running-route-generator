import httpx

from app.config import OVERPASS_URLS
from app.engine.geo import bearing_deg, haversine_m
from app.models import Place

CATEGORY_TAGS = {
    "park": '["leisure"="park"]',
    "parks": '["leisure"="park"]',
    "track": '["leisure"="track"]',
    "tracks": '["leisure"="track"]',
    "cafe": '["amenity"="cafe"]',
    "cafes": '["amenity"="cafe"]',
    "coffee": '["amenity"="cafe"]',
    "trail": '["route"="hiking"]',
    "trails": '["route"="hiking"]',
}


class PlaceLookup:
    def __init__(self, urls: list[str] | None = None) -> None:
        self.urls = urls or OVERPASS_URLS
        self._client = httpx.Client(timeout=30.0)

    def close(self) -> None:
        self._client.close()

    def find(self, query: str, lat: float, lon: float, radius_m: float, limit: int = 10) -> list[Place]:
        tag = CATEGORY_TAGS.get(query.strip().lower())
        if tag:
            filters = f"nwr{tag}(around:{int(radius_m)},{lat},{lon});"
        else:
            safe = query.replace('"', "")
            filters = (
                f'nwr["name"~"{safe}",i](around:{int(radius_m)},{lat},{lon});'
                f'nwr["leisure"]["name"~"{safe}",i](around:{int(radius_m)},{lat},{lon});'
            )
        payload = self._post(f"[out:json][timeout:25];({filters});out center {limit * 2};")
        places: list[Place] = []
        for index, element in enumerate(payload.get("elements", [])):
            place = _place_from_element(element, index, lat, lon)
            if place is not None:
                places.append(place)
        places.sort(key=lambda place: haversine_m(lon, lat, place.lon, place.lat))
        return places[:limit]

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


def place_summary(place: Place, lat: float, lon: float) -> dict:
    distance = haversine_m(lon, lat, place.lon, place.lat)
    heading = bearing_deg(lon, lat, place.lon, place.lat)
    return {
        "id": place.id,
        "name": place.name,
        "distance_m": round(distance),
        "direction_deg": round(heading),
    }


def _place_from_element(element: dict, index: int, lat: float, lon: float) -> Place | None:
    tags = element.get("tags") or {}
    name = tags.get("name")
    if not name:
        return None
    if "lat" in element and "lon" in element:
        place_lat, place_lon = element["lat"], element["lon"]
    elif "center" in element:
        place_lat, place_lon = element["center"]["lat"], element["center"]["lon"]
    else:
        return None
    return Place(id=f"pl{index + 1}", name=name, lat=float(place_lat), lon=float(place_lon))
