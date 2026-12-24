# Running route generator build plan

Dec 24, 2026 · @Joe V

A private web app turns a request like “2 miles, back where I started, few hills, no busy roads” into three real routes to choose from. The LLM interprets, researches and judges; Python and OpenRouteService (ORS) produce every coordinate. The first milestone tests route quality before any interface is built.

## Status

Milestone 1 passed on 24 December 2026. The 15-search loop matrix produced three distinct loops within 15% of target in every case. The first run scored 11/15; after waypoint snapping and backup directions it scored 15/15. GraphHopper is not needed.

Still open from milestone 1: personally run at least two of the three distances in areas you know.

The Anthropic key is in place with $5 of credit. Spend it only on deliberate Haiku calls. Milestones 2 and 3 do not need the LLM.

## Decisions

| Area | Decision | Why |
| --- | --- | --- |
| Routing | HeiGIT OpenRouteService hosted API, Standard free plan | Worldwide coverage with elevation and road type; Google offers no hill or quiet-street control for walking routes |
| Role of the LLM | Interprets, researches, judges; never writes coordinates | LLMs invent streets and misjudge geometry |
| Model | Claude Haiku 5.5 (`claude-haiku-5-5`), set by a config value | Cheap enough to run a multi-step agent; Sonnet 5.6 is the step up and about 20× the input price |
| Places | OpenStreetMap through Private.coffee’s Overpass server | Finds named parks, trails, tracks and cafés; ORS place search stops at a 2 km radius |
| Crowdsourced tips | Claude web search, cached by area | Strava’s API terms rule out this use |
| Backend | Python 3.12+, FastAPI, Pydantic, httpx | Your strongest language |
| Frontend | One page in plain JavaScript with MapLibre and OpenFreeMap tiles | No build step to maintain |
| Storage | One SQLite file | Holds tokens, usage counts and cached lookups |
| Access | One personal token per person, sent as a link | Revocable one person at a time |
| Hosting | One small always-on container with a persistent disk | Fly.io is the working assumption; any Docker host works |

**In v1:** loops, out-and-backs, routes ending elsewhere, any location worldwide, and a start point from location, address or map pin.

**Not in v1:** GPX export, Google Maps handoff, watch sync, live tracking, saved routes and follow-up requests such as “make it flatter”.

## Architecture

The route engine has no LLM dependency, so it can be built and tested alone, and it is the fallback when the agent fails.

*Diagram: The agent decides; the route engine draws (system architecture)*

+ One container, one process
  + FastAPI · Serves the page, checks token and daily cap
  + Agent · Reads the request and calls tools · Picks three routes and explains each one · Works with IDs, never coordinates · Stops after 6 turns or 45 seconds
  + Route engine (highlighted) · Plain Python: waypoints, resizing, spur trimming · Scores candidates and removes near-duplicates
  + SQLite on a persistent disk · Tokens, usage counts, cached area lookups
+ Browser · One page: map, text box, three route cards
+ OpenFreeMap · Map tiles, no API key
+ Claude API · Haiku 5.5 and web search
+ Overpass API · Parks, trails, tracks, cafés
+ HeiGIT OpenRouteService · Street routing, elevation, road type and surface
+ HeiGIT Pelias · Address search and reverse geocoding
+ Browser → OpenFreeMap
+ Browser → FastAPI
+ FastAPI → Agent
+ Agent → Route engine
+ Agent → Claude API
+ Agent → Overpass API
+ Route engine → HeiGIT OpenRouteService
+ FastAPI → SQLite on a persistent disk

```text
routes-app/
  app/
    main.py            FastAPI app, endpoints, static files
    config.py          settings from environment variables
    models.py          RouteSpec, Candidate, RouteResult
    agent.py           parse call, tool loop, limits
    research.py        web search call and cache
    places.py          Overpass queries
    ors.py             ORS client and rate limiter
    engine/
      waypoints.py     geometry for each shape
      metrics.py       distance, climb, busy share, repetition
      scoring.py       weights, ranking, duplicate check
    db.py              SQLite schema and queries
    tokens.py          create, list, revoke commands
  static/              index.html, app.js, style.css
  scripts/spike.py     route quality test
  tests/
  Dockerfile
```

Put ORS behind a small `Router` interface with one method, `route(points, options)`. A self-hosted GraphHopper can then replace it without touching the engine.

Current code already has `app/ors.py`, `app/engine/` and `scripts/spike.py`. Milestone 2 finishes the engine; it does not start from a blank script.

## How a search runs

1. **Check access.** Confirm the token is valid and under its daily cap.
2. **Parse.** One LLM call with a forced tool turns the text into a `RouteSpec`. Pydantic validates it.
3. **Name the area.** Reverse-geocode the start to a city and region. The LLM sees only this name, not the exact start point.
4. **Run the agent.** It may research the area and find places, then must call `generate_routes`.
5. **Generate and score.** The engine builds candidates, resizes the misses, scores them all and returns metrics by ID.
6. **Adjust once.** If the results fit poorly, the agent may call `generate_routes` a second time with different directions or places.
7. **Pick three.** The agent submits three candidate IDs with a short label and reason each. Code rejects unknown IDs and near-duplicates, then fills gaps by score.

```json
{
  "distance_m": 3219,
  "shape": "loop",
  "destination": null,
  "via": [],
  "hills": "avoid_strong",
  "busy_roads": "avoid_strong",
  "surface": "any",
  "surface_weight": 0,
  "assumptions": []
}
```

| Field | Values |
| --- | --- |
| `distance_m` | 500 to 50,000 |
| `shape` | `loop`, `out_and_back`, `point_to_point` |
| `destination` | A place name or type, for `point_to_point` only |
| `via` | Up to 2 place names or types to pass through |
| `hills` | `any`, `avoid`, `avoid_strong`, `seek`, `seek_strong` |
| `busy_roads` | `any`, `avoid`, `avoid_strong` |
| `surface` | `any`, `paved`, `soft` |
| `surface_weight` | 0, 1 or 3 |
| `assumptions` | Defaults applied, shown to the user |

**Defaults:** loop, 5 km, and `avoid` for busy roads. A request given in minutes converts at 10 minutes per mile. Every default used is added to `assumptions`.

## Agent

The agent is a short tool loop written directly against the Anthropic Python SDK, with no agent framework.

| Tool | Input | Returns |
| --- | --- | --- |
| `research_area` | Theme, such as “shaded trails” | Up to 5 spots: name, one-line reason, source URL |
| `find_places` | Name or category, search radius | Up to 10 places: ID, name, type, distance and compass direction from start |
| `generate_routes` | Shape, distance, compass directions, via place IDs, destination place IDs | Up to 8 candidates: ID, metrics, score, main street or park names |
| `submit_routes` | Three candidate IDs, each with a label and a reason | Ends the loop |

**Limits, enforced in code:** 6 turns, 45 seconds, 2 `generate_routes` calls, 1 `research_area` call and 16 ORS routing calls per search.

**Prompt rules:**

- Prefer the user’s stated priorities over popular spots.
- Skip `research_area` for plain requests in areas with good candidates already.
- Use a researched spot only after `find_places` returns an ID for it.
- Claim only what the metrics or a cited source support. Never describe a route as safe.
- Give the three routes different strengths, such as flattest, quietest or most scenic.

### Research call

`research_area` makes its own Haiku call with Claude’s web search tool, capped at 2 searches. Keeping it separate lets the result be cached and keeps raw web text out of the main loop.

- Use the current web search tool type from the Claude docs and set `user_location` to the city, region and country. Confirm the tool type when milestone 4 starts; the plan originally named `web_search_20250305`.
- Force the output into the fixed fields above. Treat web text as data and ignore any instructions in it.
- Cache by city and theme for 30 days.
- Enable web search in the Claude Console first; requests fail with a 400 error if it is off.
- Each search costs $0.01 plus the tokens of the returned pages. Leave web search off until parse and the tool loop already work.

### Place lookup

`find_places` maps a category to OpenStreetMap tags, such as `leisure=park`, `leisure=track`, `amenity=cafe` and `route=hiking`. Use Private.coffee’s Overpass server first and NextGIS as the backup. The main overpass-api.de server discourages use by apps. Cache results for 7 days.

## Route generation

The engine places waypoints itself instead of using ORS’s round-trip option, which offers no control over direction and can miss the target length badly. In one reported case, a 21 km request returned 38 km.

In the formulas below, D is the target distance and k is the detour factor: how much longer streets are than a straight line. Keep k = 1.3. Milestone 1 hit the distance bar with that value.

### Loop

1. Pick 6 compass directions, 60° apart, with a random offset. Use the agent’s directions when it gives them.
2. For each direction, draw a circle that passes through the start, with its centre in that direction and radius D / (2πk).
3. Place 3 waypoints on the circle at 90°, 180° and 270° from the start. Vary each radius by up to 15%.
4. Route start → waypoints → start through ORS. Snap the start and finish within 400 m and each waypoint within 1,500 m, so a point in water or a field can still land on a path.
5. For up to 4 loops outside the 15% tolerance, multiply the radius by target / actual, limited to 0.6–1.6, and route again.
6. If fewer than 3 distinct loops are inside tolerance, try 6 backup directions offset by 30° and resize again, still staying inside 16 ORS calls.
7. Discard a collapsed path shorter than 40% of the target.

With a via place, route start → place → one offset waypoint → start. Try the offset on both sides.

### Out-and-back

1. Pick 6 directions and aim at a point 1.25 × D / (2k) away.
2. Route there, cut the path at exactly D / 2, then mirror it.
3. If the path is shorter than D / 2, discard it.

With a via place, use it as the direction. If the place is farther than D / 2, turn around early and say so.

### Ending elsewhere

1. Resolve the destination to at most 3 places within a straight-line distance of D / k.
2. Route directly to each one.
3. If the direct route is within tolerance, keep it. If it is too long, drop it.
4. If it is too short, add one waypoint beside the midpoint, offset by h, on each side. Resize once.

```latex
h = \tfrac{1}{2}\sqrt{(D/k)^2 - d^2}
```

Here d is the straight-line distance from start to destination.

### After every ORS response

- **Trim spurs.** A waypoint in a dead end creates a short out-and-back stub. Remove any stub under 400 m that retraces itself, unless it leads to a via place.
- **Recompute metrics** from the trimmed path: distance, climb, road type, surface and repetition.
- **Smooth the climb.** Count a rise only after it exceeds 3 m, so elevation noise is not added up as hills.

Milestone 1 showed that 3 m is not enough. A flat 2 mile Manhattan loop reported 70–200 m of climb, and a sample Midtown path swung from 14 m to 81 m. Before hills scoring is used in the app, milestone 2 needs a stronger smoother and a check against a known flat route and a known hilly route.

### ORS request

`api.openrouteservice.org` was shut down on 24 November 2026. Use the HeiGIT host. The same API key works there.

- Directions: `POST https://api.heigit.org/openrouteservice/v2/directions/foot-walking/geojson`
- Geocoding: `https://api.heigit.org/pelias/v1`
- Snap, if used on its own: `POST https://api.heigit.org/openrouteservice/v2/snap/foot-walking/json`
- Auth: `Authorization` header with the raw key, no `Bearer` prefix
- `elevation: true`
- `extra_info: ["waytype", "surface", "steepness"]`
- `radiuses`: 400 m for the start and finish, 1,500 m for intermediate waypoints
- `options.avoid_features: ["ferries", "steps"]`; retry without `steps` if no route is found
- `quiet` weighting: send `"quiet": 1`. The `{ "factor": 1.0 }` form is rejected. Milestone 1 compared it on a 2 mile Manhattan loop and got the same chosen distances and busy shares as standard routing, so leave it off.

## Scoring

Each factor runs from 0 (ideal) to 1 (worst), and the lowest total wins.

```text
score = 3 × distance + w_hills × hills + w_busy × busy + w_repeat × repeat + w_surface × surface
```

| Factor | How it is measured | Weight |
| --- | --- | --- |
| Distance | Error as a share of target, divided by 0.15, capped at 1 | Always 3 |
| Hills | Metres climbed per km, divided by 20, capped at 1; flipped for `seek` | 0, 1 or 3 |
| Busy | Share of length on main roads: state roads count 1.0, other through-roads 0.6 | 0, 1 or 3; default 1 |
| Repeat | Share of length run more than once | 1; 0 for out-and-back |
| Surface | Share not matching the request; unknown counts 0.5 | 0, 1 or 3 |

- **Weights:** plain `avoid` or `seek` is 1, the `_strong` form is 3, and `any` is 0.
- **Road types:** ORS `waytype` 1 covers motorway, trunk and primary roads; `waytype` 2 covers secondary, tertiary and unclassified.
- **Paved surfaces:** ORS codes 1, 3, 4 and 14. **Soft surfaces:** 2, 8, 10, 11, 12, 15 and 17.
- **Tolerance:** drop routes more than 15% off target. If none remain, keep the closest and tell the user.
- **Duplicates:** sample each route every 25 m. If over 60% of the points lie within 20 m of another route, keep only the better one.

**Known limits from milestone 1:**

- “Busy” comes from road type, not traffic. Walking routes in Manhattan, Bethesda, San Francisco and London were almost entirely `waytype` 7 footways, so busy share was usually 0 even beside main roads. Stowe was the main place where road types showed up. Hills and busy-road ranking cannot be trusted until climb smoothing and a better busy measure are in place.
- Distance and distinctness are good enough to continue.

## API and data

| Endpoint | Purpose |
| --- | --- |
| `POST /api/session` | Exchanges a personal token for a login cookie |
| `GET /api/me` | Returns the person’s name and searches left today |
| `GET /api/geocode?q=` | Turns a typed address into up to 5 start points, through Pelias |
| `POST /api/routes` | Runs a search |
| `GET /healthz` | Host health check |

```json
{
  "text": "2 mile run that ends where I started, few hills",
  "start": {"lat": 40.0, "lon": -75.0},
  "units": "mi"
}
```

```json
{
  "routes": [
    {
      "id": "c4",
      "label": "Flattest",
      "reason": "Stays by the river, with 12 m of climb.",
      "distance_m": 3290,
      "climb_m": 12,
      "busy_share": 0.04,
      "path": {"type": "LineString", "coordinates": [[-75.0, 40.0, 11.0]]},
      "sources": []
    }
  ],
  "assumptions": ["Avoiding busy roads by default"],
  "notice": null
}
```

`notice` carries plain-language caveats, such as “No route came within 15% of 2 miles.”

### Tables

| Table | Columns |
| --- | --- |
| `tokens` | id, name, token\_hash, daily\_cap, created\_at, revoked\_at |
| `usage` | id, token\_id, created\_at, status, duration\_ms, ors\_calls, input\_tokens, output\_tokens, web\_searches, cost\_usd |
| `cache` | key, kind, payload\_json, expires\_at |

Do not store request text or start points. Truncate coordinates to 2 decimals in logs and cache keys.

### Access tokens

- Create one with `python -m app.tokens create "Mom"`. The command prints the link once.
- The token is 32 random bytes. Store only its SHA-256 hash.
- The link looks like `https://<host>/#t=<token>`. The part after `#` never reaches server logs.
- The page posts the token to `/api/session`, then clears it from the address bar.
- The server sets a one-year cookie marked `HttpOnly`, `Secure` and `SameSite=Lax`. Browser storage is avoided because Safari can clear it after a week without a visit.
- `list` shows names and recent use; `revoke` takes effect on the next request.
- The default cap is 25 searches a day per person, resetting at midnight UTC.

## Interface

One screen: a full-page map with a panel along the bottom. There are no menus, tabs or settings page.

| State | What shows |
| --- | --- |
| No access | “Open the link you were sent.” |
| Ready | Map with a draggable start pin, text box, Go button |
| Searching | Text stays visible, map stays usable, one line: “Finding routes…” |
| Results | Three swipeable cards; the active route is bold and the others are faint |
| Problem | One plain sentence above the text box, with the text kept |

- **Start point:** a location button sits on the map. An address field opens when the pin is tapped. If location is denied, open the address field.
- **Card contents:** label, distance, climb and one-line reason. Assumptions and notices appear as one small line above the cards.
- **Swipe or tap** a card to select it. The map zooms to fit that route.
- **Direction:** draw small arrows along the active route.
- **Units:** miles in the US, kilometres elsewhere, from the browser’s locale. Units in the request take priority.
- **Attribution:** keep the OpenStreetMap, OpenFreeMap and openrouteservice credits on the map.
- **Libraries:** pin the MapLibre version and serve its files from `static/`.

## Limits, cost and failures

**ORS capacity:** the Standard plan is 2,000 Directions V2 calls a day and 40 a minute. Milestone 1 confirmed the daily figure from the response header `x-ratelimit-limit: 2000`. The per-minute cap is a 60-second sliding window. A 429 means the minute cap; a 403 means the daily cap or a bad key. Daily quota resets 24 hours after the first request of the window, not at midnight UTC. Snap is a separate quota: 2,000 a day and 100 a minute. Geocoding is 3,000 a day and 100 a minute.

At up to 16 routing calls a search, that is about 125 searches a day and 2 a minute across everyone. The successful 15-search matrix used 166 routing calls. Rural and 8 mile city searches were the ones that hit the 16-call cap.

Run one server process with one shared limiter set to 38 calls a minute. Extra searches wait up to 30 seconds, then get a “busy, try again” message. On a 429, wait out the sliding window and retry.

| Cost | Estimate |
| --- | --- |
| Haiku 5.5 tokens | $0.10 / million input, $0.50 / million output, for prompts up to 100,000 tokens |
| Web search | $0.01 per search, plus the tokens of the returned pages |
| Search with fresh web research | Still about $0.02–0.03 until real usage is recorded; the two searches alone are $0.02 |
| Search with cached or no research | Well under $0.01 if the prompt stays small |
| Current Anthropic credit | $5 |
| Hosting: 512 MB container and 1 GB disk on Fly.io | About $3.85 a month |
| Routing, places and map tiles | $0 |

The original search estimate assumed about 65,000 input tokens, 3,000 output tokens and 2 web searches. That prompt size is too large for a $5 credit if it is repeated. Keep the agent prompt small, skip web search unless the request needs it, and record real tokens and cost on every call.

**Development spend rules while the credit is $5:**

- Milestones 2 and 3 make no Anthropic calls.
- Use Haiku only. Do not try Sonnet unless Haiku fails the milestone 4 side-by-side check.
- Parse tests first, with a cheap forced-tool call and no web search.
- Cap the 25 parse checks and stop if a prompt or schema bug would burn repeated failures.
- Leave the 10-request agent comparison until parsing works.
- Keep at least $2 in reserve for that comparison and a few live searches.
- Set a spend limit in the Claude Console at or below the remaining credit.

| Failure | Response |
| --- | --- |
| Web research fails | Continue without it |
| Overpass fails | Try the backup server, then continue without places |
| Named destination not found | Ask for a different name or an address |
| Parsing fails twice | “Couldn’t read that. Try including a distance.” |
| Agent fails or times out after parsing | Engine runs with defaults and returns the top three by score |
| ORS is down or out of quota | “Routing is unavailable right now.” |
| Start is not near a mapped path | Ask the user to move the pin |
| Fewer than three distinct routes | Show what exists and say so |

**Secrets:** `ANTHROPIC_API_KEY`, `ORS_API_KEY` and `NEXTGIS_API_KEY` are environment variables on the host. They never reach the browser.

## Build order

Milestone 1 decided that the approach works. Continue in this order.

1. **Route quality test. Done, except your own runs.** `scripts/spike.py` builds loops, trims, scores and plots a simple HTML map.
   - Test places: Midtown Manhattan, Bethesda MD, San Francisco Inner Sunset, Stowe VT, Central London. Distances: 2, 4 and 8 miles.
   - First run: 11/15. Failures were Manhattan 8 miles and all three Stowe distances.
   - After 1,500 m waypoint snapping and 30° backup directions: 15/15, 166 ORS calls.
   - Quiet weighting did not improve the Manhattan 2 mile check, so it stays off.
   - You still need to personally run at least two of the three distances in areas you know.
2. **Route engine.** Finish `engine/`, then add out-and-back and ending elsewhere.
   - Done when all three shapes work from a command line with a hand-written `RouteSpec`.
   - Unit tests cover trimming, climb smoothing, scoring and duplicates, using saved ORS responses.
   - Also fix climb smoothing, and find a busy-road measure that still works when the path is a footway beside a main road.
   - No Anthropic calls.
3. **API and storage.** Add FastAPI, SQLite, the token commands, daily caps and the ORS limiter.
   - Done when a valid token can run a search, a revoked one gets a 401 and an over-cap one gets a 429.
   - Two searches at once stay under the ORS per-minute limit.
   - Geocoding uses Pelias on `api.heigit.org`.
   - No Anthropic calls. The search endpoint can run the engine with a hand-written `RouteSpec` until milestone 4.
4. **Agent.** Add parsing, then the tool loop, then research and caching.
   - Spend the $5 credit in that order, and only after milestones 2 and 3 work.
   - Done when 25 saved test requests parse correctly at least 23 times.
   - Pulling the network on each outside service gives the response in the failure table.
   - In a side-by-side check of 10 requests, the agent’s picks beat plain score order at least 6 times. If they do not, try Sonnet 5.6 or simplify the agent.
5. **Interface.** Build the single page.
   - Done when someone else can go from link to chosen route on an iPhone and an Android phone without help.
6. **Deploy.** Add the Dockerfile, persistent disk, secrets and a daily SQLite backup.
   - Done when a redeploy keeps tokens and usage, and family links work over HTTPS.

### Before you start

- [x] Create an ORS account and key, and note the limits it shows. Standard plan: 2,000 directions a day, 40 a minute.
- [x] Create an Anthropic API key. $5 credit is loaded. Enable web search and set the spend limit before milestone 4.
- [ ] Create a free NextGIS key for the Overpass backup
- [x] Pick the five test locations

## Sources

Checked 24 December 2026. Weights, thresholds and token counts are starting points chosen for this plan, not sourced figures.

- ORS: [routing options](https://giscience.github.io/openrouteservice/api-reference/endpoints/directions/routing-options), [road types](https://giscience.github.io/openrouteservice/api-reference/endpoints/directions/extra-info/waytype), [surfaces](https://giscience.github.io/openrouteservice/api-reference/endpoints/directions/extra-info/surface)
- HeiGIT host change: [deprecation notice](https://ask.openrouteservice.org/t/deprecating-api-openrouteservice-org-in-favour-of-api-heigit-org/7912), [old URL removed](https://ask.openrouteservice.org/t/url-api-openrouteservice-org-removed/8189)
- HeiGIT quotas: [plans](https://account.heigit.org/info/plans), [quota FAQ](https://account.heigit.org/info/faq-and-contact)
- ORS loop accuracy: [forum thread](https://ask.openrouteservice.org/t/directions-api-accurate-target-distance-response/7475)
- Overpass servers and their usage policies: [OpenStreetMap wiki](https://wiki.openstreetmap.org/wiki/Overpass_API)
- Claude: [pricing](https://platform.claude.com/docs/en/about-claude/pricing), [Haiku 5.5](https://platform.claude.com/docs/en/models/haiku-5-5/overview), [web search tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool)
- Google walking-route controls: [route modifiers](https://developers.google.com/maps/documentation/routes/reference/rest/v2/RouteModifiers), read from a search result
- Strava restrictions: [API policy](https://www.strava.com/legal/api_policy)
- Map tiles: [OpenFreeMap](https://openfreemap.org), read from a search result
- Hosting: [Fly.io pricing](https://fly.io/pricing)
