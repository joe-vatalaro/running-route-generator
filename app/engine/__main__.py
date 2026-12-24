import argparse
import json

from app.engine.generate import generate_routes
from app.geocode import PhotonGeocoder
from app.models import RouteSpec
from app.ors import OrsRouter
from app.roads import RoadLookup


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate routes from a hand-written RouteSpec")
    parser.add_argument("--lat", type=float, required=True)
    parser.add_argument("--lon", type=float, required=True)
    parser.add_argument("--spec", required=True, help="RouteSpec JSON")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    spec = RouteSpec.model_validate(json.loads(args.spec))
    router = OrsRouter()
    geocoder = PhotonGeocoder()
    roads = RoadLookup()
    try:
        result = generate_routes(router, geocoder, roads, args.lat, args.lon, spec, seed=args.seed)
    finally:
        router.close()
        geocoder.close()
        roads.close()

    print(json.dumps(
        {
            "notice": result.notice,
            "ors_calls": result.ors_calls,
            "chosen": [
                {
                    "id": candidate.id,
                    "distance_m": round(candidate.distance_m, 1),
                    "climb_m": round(candidate.climb_m, 1),
                    "busy_share": round(candidate.busy_share, 3),
                    "score": round(candidate.score, 3),
                    "within_tolerance": candidate.within_tolerance,
                }
                for candidate in result.chosen
            ],
        },
        indent=2,
    ))


if __name__ == "__main__":
    main()
