from __future__ import annotations

from anthropic import Anthropic
from pydantic import ValidationError

import time

from app.config import ANTHROPIC_API_KEY, CLAUDE_MODEL
from app.engine.generate import generate_routes
from app.engine.scoring import keep_in_tolerance_or_closest, select_distinct
from app.geocode import PhotonGeocoder
from app.models import Candidate, Place, RouteSpec, SearchResult
from app.ors import OrsRouter
from app.places import PlaceLookup, place_summary
from app.roads import RoadLookup

MILES_TO_M = 1609.344
KM_TO_M = 1000
MINUTES_PER_MILE = 10

PARSE_TOOL = {
    "name": "write_route_spec",
    "description": "Turn the runner's request into a route specification.",
    "strict": True,
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "distance_value": {"anyOf": [{"type": "number"}, {"type": "null"}]},
            "distance_unit": {"anyOf": [{"type": "string", "enum": ["mi", "km", "min"]}, {"type": "null"}]},
            "shape": {
                "anyOf": [
                    {"type": "string", "enum": ["loop", "out_and_back", "point_to_point"]},
                    {"type": "null"},
                ]
            },
            "destination": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "via": {"type": "array", "items": {"type": "string"}},
            "hills": {
                "anyOf": [
                    {"type": "string", "enum": ["any", "avoid", "avoid_strong", "seek", "seek_strong"]},
                    {"type": "null"},
                ]
            },
            "busy_roads": {
                "anyOf": [
                    {"type": "string", "enum": ["any", "avoid", "avoid_strong"]},
                    {"type": "null"},
                ]
            },
            "surface": {
                "anyOf": [
                    {"type": "string", "enum": ["any", "paved", "soft"]},
                    {"type": "null"},
                ]
            },
        },
        "required": [
            "distance_value",
            "distance_unit",
            "shape",
            "destination",
            "via",
            "hills",
            "busy_roads",
            "surface",
        ],
    },
}

PARSE_SYSTEM = """You convert a running-route request into write_route_spec.
Use only the fields in the tool. Do not invent coordinates.
If the user gives miles, kilometres or minutes, keep that unit.
Minutes convert later at 10 minutes per mile.
If a field is not stated, leave it null or empty.
shape is loop when they want to finish where they started, out_and_back when they turn around, point_to_point when they end somewhere else.
hills avoid_strong means they strongly want few hills. seek means they want hills.
busy_roads avoid_strong means they strongly want quiet streets.
"""


class ParseError(Exception):
    pass


class ClaudeUsage:
    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.web_searches = 0

    def add(self, usage) -> None:
        self.input_tokens += getattr(usage, "input_tokens", 0) or 0
        self.output_tokens += getattr(usage, "output_tokens", 0) or 0
        server = getattr(usage, "server_tool_use", None)
        if server is not None:
            self.web_searches += getattr(server, "web_search_requests", 0) or 0

    @property
    def cost_usd(self) -> float:
        return (self.input_tokens * 0.10 + self.output_tokens * 0.50) / 1_000_000 + self.web_searches * 0.01


class RouteParser:
    def __init__(self, api_key: str = ANTHROPIC_API_KEY, model: str = CLAUDE_MODEL) -> None:
        if not api_key:
            raise ParseError("ANTHROPIC_API_KEY is missing")
        self.client = Anthropic(api_key=api_key)
        self.model = model

    def parse(self, text: str, units: str = "mi", usage: ClaudeUsage | None = None) -> RouteSpec:
        last_error = "parse failed"
        for _ in range(2):
            try:
                raw = self._call(text, units, usage)
                return spec_from_parse(raw, units)
            except (ParseError, ValidationError, KeyError, TypeError, ValueError) as error:
                last_error = str(error)
        raise ParseError(last_error)

    def _call(self, text: str, units: str, usage: ClaudeUsage | None) -> dict:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=400,
            thinking={"type": "disabled"},
            system=PARSE_SYSTEM,
            tools=[PARSE_TOOL],
            tool_choice={"type": "tool", "name": "write_route_spec", "disable_parallel_tool_use": True},
            messages=[
                {
                    "role": "user",
                    "content": f"Units preference: {units}. Request: {text}",
                }
            ],
        )
        if usage is not None:
            usage.add(response.usage)
        for block in response.content:
            if getattr(block, "type", None) == "tool_use" and block.name == "write_route_spec":
                return dict(block.input)
        raise ParseError("model did not write a route spec")


def spec_from_parse(raw: dict, units: str = "mi") -> RouteSpec:
    assumptions: list[str] = []
    distance_m = _distance_m(raw.get("distance_value"), raw.get("distance_unit"), units, assumptions)
    shape = raw.get("shape") or "loop"
    if not raw.get("shape"):
        assumptions.append("Using a loop")
    hills = raw.get("hills") or "any"
    busy = raw.get("busy_roads") or None
    if busy is None:
        busy = "avoid"
        assumptions.append("Avoiding busy roads by default")
    surface = raw.get("surface") or "any"
    surface_weight = 0 if surface == "any" else 1
    destination = raw.get("destination") or None
    via = [item for item in (raw.get("via") or []) if item][:2]
    if shape == "point_to_point" and not destination:
        shape = "loop"
        assumptions.append("No destination given, using a loop")
    return RouteSpec(
        distance_m=distance_m,
        shape=shape,
        destination=destination,
        via=via,
        hills=hills,
        busy_roads=busy,
        surface=surface,
        surface_weight=surface_weight,
        assumptions=assumptions,
    )


def _distance_m(value, unit, units: str, assumptions: list[str]) -> float:
    if value is None:
        assumptions.append("Using a default 5 km")
        return 5000
    unit = unit or units or "mi"
    if unit == "min":
        miles = float(value) / MINUTES_PER_MILE
        assumptions.append("Converted minutes at 10 minutes per mile")
        return miles * MILES_TO_M
    if unit == "km":
        return float(value) * KM_TO_M
    return float(value) * MILES_TO_M


AGENT_TOOLS = [
    {
        "name": "research_area",
        "description": "Look up local running tips for a theme. Use only for scenic or specific requests.",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"theme": {"type": "string"}},
            "required": ["theme"],
        },
    },
    {
        "name": "find_places",
        "description": "Find named places or a category near the start. Returns IDs, never coordinates.",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "query": {"type": "string"},
                "radius_m": {"type": "number"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "generate_routes",
        "description": "Build candidate routes. Returns IDs and metrics only.",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "directions": {"type": "array", "items": {"type": "number"}},
                "via_ids": {"type": "array", "items": {"type": "string"}},
                "destination_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "submit_routes",
        "description": "Pick three candidate IDs, each with a short label and reason.",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "routes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "id": {"type": "string"},
                            "label": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["id", "label", "reason"],
                    },
                }
            },
            "required": ["routes"],
        },
    },
]

AGENT_SYSTEM = """You help pick three running routes.
You never invent coordinates or street names.
Use find_places only when the request names a place, category or scenic goal.
Use research_area only for scenic or specific local requests, at most once.
A researched spot is usable only after find_places returns an ID for it.
Then call generate_routes. You may call it twice.
Submit three different candidate IDs with a short label and reason.
Prefer the user's stated priorities. Give the three routes different strengths.
Claim only what the metrics support. Never describe a route as safe.
Skip extra place lookups for a plain distance-and-shape request.
"""


class RouteAgent:
    def __init__(
        self,
        parser: RouteParser,
        router: OrsRouter,
        geocoder: PhotonGeocoder,
        roads: RoadLookup,
        places: PlaceLookup,
        research=None,
    ) -> None:
        self.parser = parser
        self.router = router
        self.geocoder = geocoder
        self.roads = roads
        self.places = places
        self.research = research

    def search(
        self,
        text: str,
        lat: float,
        lon: float,
        units: str = "mi",
        spec: RouteSpec | None = None,
        seed: int = 1,
    ) -> tuple[SearchResult, list[dict], ClaudeUsage]:
        usage = ClaudeUsage()
        if spec is None:
            spec = self.parser.parse(text, units=units, usage=usage)
        area = self._area_name(lat, lon)
        try:
            result, picks = self._run_loop(text, lat, lon, spec, area, seed, usage)
        except Exception:
            result = generate_routes(self.router, self.geocoder, self.roads, lat, lon, spec, seed=seed)
            picks = _score_picks(result.chosen)
            if result.notice is None:
                result.notice = "Used the closest scored routes."
        return result, picks, usage

    def _run_loop(
        self,
        text: str,
        lat: float,
        lon: float,
        spec: RouteSpec,
        area: str,
        seed: int,
        usage: ClaudeUsage,
    ) -> tuple[SearchResult, list[dict]]:
        model_time = 0.0
        known_places: dict[str, Place] = {}
        latest = SearchResult(candidates=[], chosen=[], assumptions=list(spec.assumptions))
        generate_calls = 0
        research_calls = 0
        self._area = area
        self._usage = usage
        self._research_calls = 0
        messages = [
            {
                "role": "user",
                "content": f"Area: {area}. Request: {text}. Spec: {spec.model_dump()}.",
            }
        ]
        picks = None
        for _ in range(6):
            if model_time > 45:
                break
            turn_started = time.monotonic()
            response = self.parser.client.messages.create(
                model=self.parser.model,
                max_tokens=600,
                thinking={"type": "disabled"},
                system=AGENT_SYSTEM,
                tools=AGENT_TOOLS,
                messages=messages,
            )
            model_time += time.monotonic() - turn_started
            usage.add(response.usage)
            tool_uses = [block for block in response.content if getattr(block, "type", None) == "tool_use"]
            if not tool_uses:
                break
            messages.append({"role": "assistant", "content": response.content})
            tool_results = []
            for tool in tool_uses:
                payload, latest, generate_calls, picks = self._handle_tool(
                    tool, lat, lon, spec, seed, known_places, latest, generate_calls, picks
                )
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": tool.id, "content": payload}
                )
                if picks is not None:
                    result = _apply_picks(latest, picks)
                    return result, picks
            messages.append({"role": "user", "content": tool_results})
        if not latest.chosen:
            latest = generate_routes(self.router, self.geocoder, self.roads, lat, lon, spec, seed=seed)
        return latest, picks or _score_picks(latest.chosen)

    def _handle_tool(
        self,
        tool,
        lat: float,
        lon: float,
        spec: RouteSpec,
        seed: int,
        known_places: dict[str, Place],
        latest: SearchResult,
        generate_calls: int,
        picks: list[dict] | None,
    ):
        if tool.name == "research_area":
            if self.research is None or self._research_calls >= 1:
                return "Research is unavailable or already used.", latest, generate_calls, picks
            self._research_calls += 1
            spots = self.research.research(tool.input["theme"], self._area, self._usage)
            if not spots:
                return "Web research failed. Continue without it.", latest, generate_calls, picks
            return str(spots), latest, generate_calls, picks
        if tool.name == "find_places":
            radius = float(tool.input.get("radius_m") or min(spec.distance_m, 3000))
            try:
                found = self.places.find(tool.input["query"], lat, lon, radius)
            except Exception:
                return "Place lookup failed. Continue without places.", latest, generate_calls, picks
            for place in found:
                known_places[place.id] = place
            return str([place_summary(place, lat, lon) for place in found]), latest, generate_calls, picks
        if tool.name == "generate_routes":
            if generate_calls >= 2:
                return "generate_routes limit reached.", latest, generate_calls, picks
            via = [known_places[item] for item in tool.input.get("via_ids") or [] if item in known_places]
            destinations = [
                known_places[item] for item in tool.input.get("destination_ids") or [] if item in known_places
            ]
            latest = generate_routes(
                self.router,
                self.geocoder,
                self.roads,
                lat,
                lon,
                spec,
                seed=seed + generate_calls,
                directions=tool.input.get("directions"),
                via_places=via or None,
                destinations=destinations or None,
            )
            return _candidate_brief(latest.candidates), latest, generate_calls + 1, picks
        if tool.name == "submit_routes":
            picks = list(tool.input.get("routes") or [])
            return "submitted", latest, generate_calls, picks
        return "unknown tool", latest, generate_calls, picks

    def _area_name(self, lat: float, lon: float) -> str:
        try:
            place = self.geocoder.reverse(lat, lon)
        except Exception:
            return "unknown area"
        if place is None:
            return "unknown area"
        parts = [place.city, place.region, place.country]
        return ", ".join(part for part in parts if part) or place.name


def _candidate_brief(candidates: list[Candidate]) -> str:
    rows = []
    for candidate in candidates[:8]:
        rows.append(
            {
                "id": candidate.id,
                "distance_m": round(candidate.distance_m),
                "climb_m": round(candidate.climb_m),
                "busy_share": round(candidate.busy_share, 3),
                "score": round(candidate.score, 3),
            }
        )
    return str(rows)


def _score_picks(candidates: list[Candidate]) -> list[dict]:
    labels = ["Best score", "Second", "Third"]
    picks = []
    for index, candidate in enumerate(candidates[:3]):
        picks.append(
            {
                "id": candidate.id,
                "label": labels[index],
                "reason": (
                    f"{round(candidate.distance_m)} m, "
                    f"{round(candidate.climb_m)} m climb, "
                    f"busy share {candidate.busy_share:.2f}."
                ),
            }
        )
    return picks


def _apply_picks(result: SearchResult, picks: list[dict]) -> SearchResult:
    by_id = {candidate.id: candidate for candidate in result.candidates}
    chosen: list[Candidate] = []
    for pick in picks:
        candidate = by_id.get(pick.get("id"))
        if candidate is None:
            continue
        if any(candidate.id == kept.id for kept in chosen):
            continue
        chosen.append(candidate)
        if len(chosen) == 3:
            break
    if len(chosen) < 3:
        filler = select_distinct(
            keep_in_tolerance_or_closest(result.candidates, result.candidates[0].distance_m if result.candidates else 0)
            if result.candidates
            else [],
            limit=3,
        )
        for candidate in filler:
            if all(candidate.id != kept.id for kept in chosen):
                chosen.append(candidate)
            if len(chosen) == 3:
                break
    result.chosen = chosen
    return result

