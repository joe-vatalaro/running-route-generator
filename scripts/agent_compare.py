#!/usr/bin/env python3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import RouteAgent, RouteParser
from app.engine.generate import generate_routes
from app.geocode import PhotonGeocoder
from app.ors import OrsRouter
from app.places import PlaceLookup
from app.roads import RoadLookup

CASES = [
    ("2 mile loop, few hills, no busy roads", "hills"),
    ("3 mile loop, stay off main roads", "busy"),
    ("2 mile loop, I want hills", "seek"),
    ("out and back 2 miles, flat", "hills"),
]


def metric(candidates, key):
    if not candidates:
        return 999
    return sum(getattr(candidate, key) for candidate in candidates) / len(candidates)


def main() -> None:
    router = OrsRouter()
    geocoder = PhotonGeocoder()
    roads = RoadLookup()
    places = PlaceLookup()
    agent = RouteAgent(RouteParser(), router, geocoder, roads, places)
    wins = 0
    try:
        for index, (text, goal) in enumerate(CASES, start=1):
            result, picks, usage = agent.search(text, 40.7549, -73.9840, units="mi", seed=index)
            spec = agent.parser.parse(text, units="mi")
            scored = generate_routes(router, geocoder, roads, 40.7549, -73.9840, spec, seed=index)
            if goal == "busy":
                agent_value = metric(result.chosen, "busy_share")
                score_value = metric(scored.chosen, "busy_share")
                won = agent_value <= score_value
            elif goal == "seek":
                agent_value = metric(result.chosen, "climb_m")
                score_value = metric(scored.chosen, "climb_m")
                won = agent_value >= score_value
            else:
                agent_value = metric(result.chosen, "climb_m")
                score_value = metric(scored.chosen, "climb_m")
                won = agent_value <= score_value
            wins += int(won)
            print(
                f"{index} {'WIN' if won else 'LOSE'} {text} "
                f"agent={agent_value:.2f} score={score_value:.2f} cost=${usage.cost_usd:.4f}"
            )
            print("  picks", [pick["label"] for pick in picks])
    finally:
        router.close()
        geocoder.close()
        roads.close()
        places.close()
    print(f"{wins}/{len(CASES)} agent results beat or matched score order")


if __name__ == "__main__":
    main()
