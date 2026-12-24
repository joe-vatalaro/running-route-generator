#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.engine.loops import generate_loops
from app.engine.scoring import keep_in_tolerance_or_closest, select_distinct
from app.models import Candidate, RouteSpec
from app.ors import OrsRouter

MILES_TO_M = 1609.344
OUTPUT_DIR = ROOT / "spike_output"

PLACES = [
    ("dense_city", "Midtown Manhattan", 40.7549, -73.9840),
    ("suburb", "Bethesda MD", 38.9847, -77.0947),
    ("hilly", "San Francisco Inner Sunset", 37.7600, -122.4660),
    ("rural", "Stowe VT", 44.4654, -72.6874),
    ("outside_us", "Central London", 51.5074, -0.1278),
]
DISTANCES_MI = (2, 4, 8)
ROUTE_COLOURS = ["#d9480f", "#1c7ed6", "#2f9e44", "#9c36b5", "#e67700", "#0b7285"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Milestone 1 loop quality spike")
    parser.add_argument("--lat", type=float)
    parser.add_argument("--lon", type=float)
    parser.add_argument("--miles", type=float, default=2)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--matrix", action="store_true")
    parser.add_argument("--quiet-compare", action="store_true")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(exist_ok=True)
    router = OrsRouter()
    try:
        if args.matrix:
            run_matrix(router, seed=args.seed, quiet=args.quiet)
        elif args.quiet_compare:
            run_quiet_compare(router, seed=args.seed)
        else:
            if args.lat is None or args.lon is None:
                parser.error("provide --lat and --lon, or use --matrix / --quiet-compare")
            run_one(
                router,
                slug="custom",
                lat=args.lat,
                lon=args.lon,
                miles=args.miles,
                seed=args.seed,
                quiet=args.quiet,
            )
    finally:
        router.close()


def run_matrix(router: OrsRouter, seed: int, quiet: bool) -> None:
    rows = []
    passed = 0
    for place_id, name, lat, lon in PLACES:
        for miles in DISTANCES_MI:
            result = run_one(router, f"{place_id}_{miles}mi", lat, lon, miles, seed, quiet, name)
            rows.append(result)
            if result["passed"]:
                passed += 1
            print(
                f"{name:32} {miles} mi  "
                f"{result['distinct_in_tolerance']}/3 distinct in tolerance  "
                f"{'PASS' if result['passed'] else 'FAIL'}  "
                f"calls={result['ors_calls']}"
            )
    summary = {
        "passed": passed,
        "total": len(rows),
        "needed": 12,
        "quiet": quiet,
        "ors_calls": router.call_count,
        "searches": rows,
    }
    (OUTPUT_DIR / "matrix.json").write_text(json.dumps(summary, indent=2))
    write_index(rows, passed, len(rows), quiet)
    print(f"\n{passed}/{len(rows)} searches passed; need 12. Map index: {OUTPUT_DIR / 'index.html'}")


def run_quiet_compare(router: OrsRouter, seed: int) -> None:
    place_id, name, lat, lon = PLACES[0]
    miles = 2
    normal = run_one(router, f"{place_id}_{miles}mi_normal", lat, lon, miles, seed, False, name)
    quiet = run_one(router, f"{place_id}_{miles}mi_quiet", lat, lon, miles, seed, True, name)
    print("normal", _brief(normal))
    print("quiet ", _brief(quiet))
    (OUTPUT_DIR / "quiet_compare.json").write_text(
        json.dumps({"normal": normal, "quiet": quiet}, indent=2)
    )


def run_one(
    router: OrsRouter,
    slug: str,
    lat: float,
    lon: float,
    miles: float,
    seed: int,
    quiet: bool,
    name: str | None = None,
) -> dict:
    spec = RouteSpec(distance_m=miles * MILES_TO_M, shape="loop")
    calls_before = router.call_count
    candidates = generate_loops(router, lat, lon, spec, seed=seed, quiet=quiet)
    usable = keep_in_tolerance_or_closest(candidates, spec.distance_m)
    chosen = select_distinct(usable, limit=3)
    distinct_in_tolerance = sum(1 for candidate in chosen if candidate.within_tolerance)
    passed = distinct_in_tolerance >= 3
    result = {
        "slug": slug,
        "name": name or slug,
        "lat": lat,
        "lon": lon,
        "miles": miles,
        "target_m": spec.distance_m,
        "quiet": quiet,
        "ors_calls": router.call_count - calls_before,
        "candidate_count": len(candidates),
        "distinct_in_tolerance": distinct_in_tolerance,
        "passed": passed,
        "chosen": [_candidate_summary(candidate) for candidate in chosen],
        "candidates": [_candidate_summary(candidate) for candidate in candidates],
    }
    write_map(OUTPUT_DIR / f"{slug}.html", result, chosen, candidates, lat, lon)
    if name is None:
        print(json.dumps({k: result[k] for k in result if k != "candidates"}, indent=2))
        print(f"map: {OUTPUT_DIR / f'{slug}.html'}")
    return result


def write_map(
    path: Path,
    result: dict,
    chosen: list[Candidate],
    candidates: list[Candidate],
    lat: float,
    lon: float,
) -> None:
    chosen_ids = {candidate.id for candidate in chosen}
    features = []
    for index, candidate in enumerate(candidates):
        features.append(
            {
                "id": candidate.id,
                "chosen": candidate.id in chosen_ids,
                "colour": ROUTE_COLOURS[index % len(ROUTE_COLOURS)],
                "distance_m": round(candidate.distance_m),
                "climb_m": round(candidate.climb_m),
                "busy_share": round(candidate.busy_share, 3),
                "score": round(candidate.score, 3),
                "within_tolerance": candidate.within_tolerance,
                "coordinates": [[point[1], point[0]] for point in candidate.coordinates],
            }
        )
    html = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>{result['name']} {result['miles']} mi</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
  <style>
    html, body, #map {{ height: 100%; margin: 0; }}
    #panel {{
      position: absolute; z-index: 1000; top: 12px; left: 56px; right: 12px;
      max-width: 420px; max-height: 42vh; overflow: auto;
      background: white; padding: 12px 14px; border-radius: 8px;
      font: 14px/1.4 sans-serif; box-shadow: 0 1px 6px rgba(0,0,0,.2);
    }}
    .muted {{ color: #666; }}
  </style>
</head>
<body>
  <div id="panel">
    <strong>{result['name']} · {result['miles']} miles</strong>
    <div class="muted">target {round(result['target_m'])} m ·
      {result['distinct_in_tolerance']}/3 distinct in tolerance ·
      {'quiet' if result['quiet'] else 'standard'} weighting</div>
    <div id="legend"></div>
  </div>
  <div id="map"></div>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <script>
    const start = [{lat}, {lon}];
    const routes = {json.dumps(features)};
    const map = L.map('map').setView(start, 14);
    L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
      attribution: '&copy; OpenStreetMap'
    }}).addTo(map);
    L.marker(start).addTo(map);
    const bounds = [];
    const legend = document.getElementById('legend');
    for (const route of routes) {{
      const line = L.polyline(route.coordinates, {{
        color: route.colour,
        weight: route.chosen ? 5 : 2,
        opacity: route.chosen ? 0.9 : 0.35
      }}).addTo(map);
      if (route.chosen) bounds.push(...route.coordinates);
      const item = document.createElement('div');
      item.innerHTML = `<span style="color:${{route.colour}}">●</span>
        ${{route.id}} ${{route.distance_m}} m, climb ${{route.climb_m}} m,
        busy ${{route.busy_share}}, score ${{route.score}}
        ${{route.chosen ? '· chosen' : ''}}
        ${{route.within_tolerance ? '' : '· off target'}}`;
      legend.appendChild(item);
    }}
    if (bounds.length) map.fitBounds(bounds, {{ padding: [40, 40] }});
  </script>
</body>
</html>
"""
    path.write_text(html)


def write_index(rows: list[dict], passed: int, total: int, quiet: bool) -> None:
    items = []
    for row in rows:
        status = "PASS" if row["passed"] else "FAIL"
        items.append(
            f"<li><a href='{row['slug']}.html'>{row['name']} · {row['miles']} mi</a> "
            f"— {row['distinct_in_tolerance']}/3 — {status}</li>"
        )
    html = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>Route quality spike</title>
  <style>
    body {{ font: 16px/1.5 sans-serif; margin: 32px; color: #111; background: #fff; }}
    a {{ color: #1c4d8c; }}
  </style>
</head>
<body>
  <h1>Route quality spike</h1>
  <p>{passed}/{total} searches produced three distinct loops within 15% of target.
     Need 12. Quiet weighting: {quiet}.</p>
  <ul>
    {''.join(items)}
  </ul>
</body>
</html>
"""
    (OUTPUT_DIR / "index.html").write_text(html)


def _candidate_summary(candidate: Candidate) -> dict:
    return {
        "id": candidate.id,
        "distance_m": round(candidate.distance_m, 1),
        "climb_m": round(candidate.climb_m, 1),
        "busy_share": round(candidate.busy_share, 3),
        "repeat_share": round(candidate.repeat_share, 3),
        "score": round(candidate.score, 3),
        "within_tolerance": candidate.within_tolerance,
        "direction_deg": round(candidate.direction_deg, 1),
    }


def _brief(result: dict) -> str:
    chosen = result["chosen"]
    busy = [route["busy_share"] for route in chosen]
    distances = [route["distance_m"] for route in chosen]
    return (
        f"{result['distinct_in_tolerance']}/3 in tolerance, "
        f"distances={distances}, busy={busy}"
    )


if __name__ == "__main__":
    main()
