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
        self._area_cache: tuple[tuple[float, float], str | None] | None = None

    def close(self) -> None:
        self._client.close()

    def search(
        self,
        query: str,
        lat: float | None = None,
        lon: float | None = None,
        limit: int = 5,
    ) -> list[Place]:
        fetch_limit = max(limit * 2, 8)
        expanded = expand_address_query(query)
        places = self._search_places(expanded, fetch_limit, lat=lat, lon=lon)
        places.extend(self._search_places(expanded, fetch_limit))
        if lat is not None and lon is not None:
            city = self._city_near(lat, lon)
            if city and city.lower() not in expanded.lower():
                places.extend(self._search_places(f"{expanded} {city}", fetch_limit, lat=lat, lon=lon))
        if _house_number(expanded) and not any(_matches_house_number(expanded, place) for place in places):
            street_query = expanded.split(" ", 1)[1] if " " in expanded else expanded
            places.extend(self._search_places(street_query, fetch_limit, lat=lat, lon=lon))
        ranked = sorted(
            places,
            key=lambda place: _query_score(expanded, place, lat, lon),
            reverse=True,
        )
        unique = _unique_places(ranked)
        if lat is not None and lon is not None:
            local = [place for place in unique if _local_match(expanded, place, lat, lon)]
            if local:
                unique = local
        return unique[:limit]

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

    def _city_near(self, lat: float, lon: float) -> str | None:
        key = (round(lat, 2), round(lon, 2))
        if self._area_cache and self._area_cache[0] == key:
            return self._area_cache[1]
        place = self.reverse(lat, lon)
        city = place.city if place else None
        self._area_cache = (key, city)
        return city

    def _search_places(
        self,
        query: str,
        limit: int,
        lat: float | None = None,
        lon: float | None = None,
    ) -> list[Place]:
        params: dict[str, str | int | float] = {"q": query, "limit": limit, "lang": "en"}
        if lat is not None and lon is not None:
            params["lat"] = lat
            params["lon"] = lon
            params["zoom"] = 10
            params["location_bias_scale"] = 0.4
        payload = self._get("/api", params)
        return [_place_from_feature(feature, index) for index, feature in enumerate(payload.get("features", []))]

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
    name, detail = address_lines(props)
    return Place(
        id=f"p{index + 1}",
        name=name,
        detail=detail,
        lat=float(lat),
        lon=float(lon),
        city=props.get("city") or props.get("locality"),
        region=props.get("state"),
        country=props.get("country"),
    )


def address_lines(props: dict) -> tuple[str, str | None]:
    housenumber = _clean(props.get("housenumber"))
    street = _clean(props.get("street"))
    name = _clean(props.get("name"))
    city = _clean(props.get("city") or props.get("locality") or props.get("district"))
    state = _clean(props.get("state"))
    country = _clean(props.get("country"))
    street_address = " ".join(part for part in [housenumber, street] if part)
    title = street_address or name or street or city or "Unnamed place"

    detail_parts = []
    if name and name != title and name != street:
        detail_parts.append(name)
    locality = ", ".join(part for part in [city, state] if part)
    if locality and locality != title:
        detail_parts.append(locality)
    elif country and country != title:
        detail_parts.append(country)
    return title, " · ".join(detail_parts) or None


def _unique_places(places: list[Place]) -> list[Place]:
    seen: set[tuple[str, str, str]] = set()
    unique: list[Place] = []
    for place in places:
        key = (place.name.lower(), (place.city or "").lower(), (place.region or "").lower())
        if key in seen:
            continue
        seen.add(key)
        unique.append(place)
    return unique


def expand_address_query(query: str) -> str:
    suffixes = {
        "st": "Street",
        "st.": "Street",
        "ave": "Avenue",
        "ave.": "Avenue",
        "rd": "Road",
        "rd.": "Road",
        "blvd": "Boulevard",
        "blvd.": "Boulevard",
        "dr": "Drive",
        "ln": "Lane",
        "hwy": "Highway",
        "pkwy": "Parkway",
        "ct": "Court",
    }
    directions = {"n": "North", "s": "South", "e": "East", "w": "West"}
    tokens = query.split()
    expanded = []
    starts_with_number = bool(tokens) and tokens[0][:1].isdigit()
    for index, token in enumerate(tokens):
        key = token.lower().rstrip(",")
        if starts_with_number and index == 1 and key in directions:
            expanded.append(directions[key])
        elif index > 0 and key in suffixes:
            expanded.append(suffixes[key])
        else:
            expanded.append(token)
    return " ".join(expanded)


def _query_score(
    query: str,
    place: Place,
    lat: float | None = None,
    lon: float | None = None,
) -> int:
    words = [word for word in query.lower().replace(",", " ").split() if word]
    title = place.name.lower()
    detail = (place.detail or "").lower()
    score = 0
    for word in words:
        if word in title:
            score += 2
        elif word in detail:
            score += 1
    number = _house_number(query)
    if number:
        if _matches_house_number(query, place):
            score += 6
        elif title[:1].isdigit():
            score -= 6
    street_words = [word for word in words if word != number and word not in {"street", "avenue", "road"}]
    street_match = bool(street_words) and all(word in title for word in street_words)
    if lat is not None and lon is not None and street_match:
        distance_km = haversine_m(lon, lat, place.lon, place.lat) / 1000
        if distance_km <= 40:
            score += 9
    return score


def _house_number(query: str) -> str | None:
    first = query.strip().split(" ", 1)[0]
    return first if first[:1].isdigit() else None


def _matches_house_number(query: str, place: Place) -> bool:
    number = _house_number(query)
    return bool(number) and place.name.lower().startswith(number.lower())


def _local_match(query: str, place: Place, lat: float, lon: float) -> bool:
    if haversine_m(lon, lat, place.lon, place.lat) > 40_000:
        return False
    words = [word for word in query.lower().replace(",", " ").split() if word]
    number = _house_number(query)
    street_words = [word for word in words if word != number and word not in {"street", "avenue", "road"}]
    haystack = f"{place.name} {place.detail or ''}".lower()
    return bool(street_words) and all(word in haystack for word in street_words)


def _clean(value: str | None) -> str:
    return (value or "").strip()
