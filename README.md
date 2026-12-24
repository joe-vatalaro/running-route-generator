# Running route generator

Private route search. Milestones 2 and 3 add the route engine, API, tokens and storage.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m app.tokens create "Mom"
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Put `ORS_API_KEY` in `.env`. Routing uses `https://api.heigit.org/openrouteservice/v2/directions`. Address search uses Photon at `https://api.heigit.org/photon/v1`.

Command-line engine:

```bash
.venv/bin/python -m app.engine --lat 40.7549 --lon -73.9840 --spec '{"distance_m":3219,"shape":"loop"}'
```

`POST /api/routes` accepts either a `text` request or a hand-written `spec`.
The agent uses Claude Haiku 5.5 to parse the text and pick three routes.
Open the printed link to use the map page.
