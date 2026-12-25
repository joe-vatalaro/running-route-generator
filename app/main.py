import json
import secrets
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import COOKIE_SECURE, ROOT
from app.db import (
    connect,
    create_session,
    init_db,
    list_searches,
    record_usage,
    save_search,
    search_for_token,
    searches_today,
    token_by_raw,
    token_for_session,
)
from app.agent import ParseError, RouteAgent, RouteParser
from app.engine.generate import generate_routes
from app.geocode import GeocodeError, PhotonGeocoder
from app.models import RouteSpec
from app.ors import BusyError, OrsRouter, RoutingError
from app.places import PlaceLookup
from app.research import AreaResearch
from app.roads import RoadLookup

SESSION_COOKIE = "session"


class StartPoint(BaseModel):
    lat: float
    lon: float


class SessionRequest(BaseModel):
    token: str


class RouteRequest(BaseModel):
    text: str | None = None
    start: StartPoint
    units: str = "mi"
    spec: RouteSpec | None = None
    seed: int = 1


@asynccontextmanager
async def lifespan(app: FastAPI):
    connection = connect()
    init_db(connection)
    router = OrsRouter()
    router.wait_timeout_s = 30
    app.state.db = connection
    app.state.router = router
    app.state.geocoder = PhotonGeocoder()
    app.state.roads = RoadLookup()
    app.state.places = PlaceLookup()
    app.state.agent = RouteAgent(
        RouteParser(),
        router,
        app.state.geocoder,
        app.state.roads,
        app.state.places,
        AreaResearch(connection),
    )
    yield
    router.close()
    app.state.geocoder.close()
    app.state.roads.close()
    app.state.places.close()
    connection.close()


app = FastAPI(lifespan=lifespan)
static_dir = ROOT / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(static_dir / "index.html")


@app.post("/api/session")
def create_login(body: SessionRequest, response: Response) -> dict:
    token = token_by_raw(app.state.db, body.token)
    if token is None or token["revoked_at"]:
        raise HTTPException(status_code=401, detail="Open the link you were sent.")
    session_token = secrets.token_urlsafe(32)
    create_session(app.state.db, token["id"], session_token)
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=365 * 24 * 3600,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    return {"name": token["name"]}


@app.get("/api/me")
def me(request: Request) -> dict:
    token = _require_token(request)
    used = searches_today(app.state.db, token["id"])
    return {
        "name": token["name"],
        "searches_left": max(token["daily_cap"] - used, 0),
    }


@app.get("/api/geocode")
def geocode(q: str, request: Request, lat: float | None = None, lon: float | None = None) -> dict:
    _require_token(request)
    try:
        places = app.state.geocoder.search(q, lat=lat, lon=lon, limit=5)
    except GeocodeError:
        raise HTTPException(status_code=502, detail="Address lookup is unavailable right now.")
    return {
        "places": [
            {"name": place.name, "detail": place.detail, "lat": place.lat, "lon": place.lon}
            for place in places
        ]
    }


@app.post("/api/routes")
def routes(body: RouteRequest, request: Request) -> dict:
    token = _require_token(request)
    used = searches_today(app.state.db, token["id"])
    if used >= token["daily_cap"]:
        raise HTTPException(status_code=429, detail="No searches left today.")

    started = time.monotonic()
    usage_tokens = {"input_tokens": 0, "output_tokens": 0, "web_searches": 0, "cost_usd": 0.0}
    picks = []
    try:
        if body.spec is not None:
            spec = body.spec
            result = generate_routes(
                app.state.router,
                app.state.geocoder,
                app.state.roads,
                body.start.lat,
                body.start.lon,
                spec,
                seed=body.seed,
            )
        elif body.text:
            result, picks, usage = app.state.agent.search(
                body.text,
                body.start.lat,
                body.start.lon,
                units=body.units,
                seed=body.seed,
            )
            usage_tokens = {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "web_searches": usage.web_searches,
                "cost_usd": usage.cost_usd,
            }
        else:
            raise HTTPException(status_code=400, detail="Couldn't read that. Try including a distance.")
    except ParseError:
        record_usage(app.state.db, token["id"], "parse_error", int((time.monotonic() - started) * 1000), 0)
        raise HTTPException(status_code=400, detail="Couldn't read that. Try including a distance.")
    except BusyError:
        record_usage(app.state.db, token["id"], "busy", int((time.monotonic() - started) * 1000), 0)
        raise HTTPException(status_code=503, detail="Busy, try again.")
    except RoutingError:
        record_usage(app.state.db, token["id"], "ors_error", int((time.monotonic() - started) * 1000), 0)
        raise HTTPException(status_code=503, detail="Routing is unavailable right now.")

    record_usage(
        app.state.db,
        token["id"],
        "ok",
        int((time.monotonic() - started) * 1000),
        result.ors_calls,
        **usage_tokens,
    )
    payload = _route_payload(result, picks)
    search_id = save_search(
        app.state.db,
        token["id"],
        (body.text or "").strip() or "Saved search",
        body.start.lat,
        body.start.lon,
        body.units,
        json.dumps(payload),
    )
    return {"id": search_id, **payload}


@app.get("/api/searches")
def saved_searches(request: Request) -> dict:
    token = _require_token(request)
    return {
        "searches": [
            {
                "id": row["id"],
                "text": row["text"],
                "created_at": row["created_at"],
                "start": {"lat": row["start_lat"], "lon": row["start_lon"]},
                "units": row["units"],
            }
            for row in list_searches(app.state.db, token["id"])
        ]
    }


@app.get("/api/searches/{search_id}")
def saved_search(search_id: int, request: Request) -> dict:
    token = _require_token(request)
    row = search_for_token(app.state.db, token["id"], search_id)
    if row is None:
        raise HTTPException(status_code=404, detail="That search is not saved.")
    payload = json.loads(row["result_json"])
    return {
        "id": row["id"],
        "text": row["text"],
        "created_at": row["created_at"],
        "start": {"lat": row["start_lat"], "lon": row["start_lon"]},
        "units": row["units"],
        **payload,
    }


def _route_payload(result, picks: list) -> dict:
    pick_by_id = {pick["id"]: pick for pick in picks}
    return {
        "routes": [
            {
                "id": candidate.id,
                "label": pick_by_id.get(candidate.id, {}).get("label") or f"Route {index + 1}",
                "reason": pick_by_id.get(candidate.id, {}).get("reason")
                or (
                    f"{round(candidate.distance_m)} m, "
                    f"{round(candidate.climb_m)} m climb, "
                    f"busy share {candidate.busy_share:.2f}."
                ),
                "distance_m": round(candidate.distance_m, 1),
                "climb_m": round(candidate.climb_m, 1),
                "busy_share": round(candidate.busy_share, 3),
                "path": {
                    "type": "LineString",
                    "coordinates": [list(point) for point in candidate.coordinates],
                },
                "sources": [],
            }
            for index, candidate in enumerate(result.chosen)
        ],
        "assumptions": result.assumptions,
        "notice": result.notice,
    }


def _require_token(request: Request):
    session_token = request.cookies.get(SESSION_COOKIE)
    if not session_token:
        raise HTTPException(status_code=401, detail="Open the link you were sent.")
    token = token_for_session(app.state.db, session_token)
    if token is None or token["revoked_at"]:
        raise HTTPException(status_code=401, detail="Open the link you were sent.")
    return token
