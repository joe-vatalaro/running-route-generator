import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

ORS_API_KEY = os.environ.get("ORS_API_KEY", "").strip().strip('"')
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip().strip('"')
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")
ORS_DIRECTIONS_URL = os.environ.get(
    "ORS_DIRECTIONS_URL",
    "https://api.heigit.org/openrouteservice/v2/directions/foot-walking/geojson",
)
PHOTON_BASE_URL = os.environ.get("PHOTON_BASE_URL", "https://api.heigit.org/photon/v1")
OVERPASS_URLS = [
    url.strip()
    for url in os.environ.get(
        "OVERPASS_URLS",
        "https://overpass.private.coffee/api/interpreter,https://overpass-api.de/api/interpreter",
    ).split(",")
    if url.strip()
]
ORS_CALLS_PER_MINUTE = int(os.environ.get("ORS_CALLS_PER_MINUTE", "38"))
DATABASE_PATH = Path(os.environ.get("DATABASE_PATH", ROOT / "data" / "app.db"))
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() == "true"
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://127.0.0.1:8000")
DAILY_SEARCH_CAP = int(os.environ.get("DAILY_SEARCH_CAP", "25"))
