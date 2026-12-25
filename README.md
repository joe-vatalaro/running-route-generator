# Running route generator

A private web app that turns a request like “2 miles, back where I started, few hills” into a few running routes on a map.

## Setup

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Create a `.env` file with:

```bash
ORS_API_KEY=your-openrouteservice-key
ANTHROPIC_API_KEY=your-anthropic-key
```

## Run

```bash
.venv/bin/python -m app.tokens create "Your name"
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open the link printed by the token command. Each person gets their own link.

## Use

Set a start point with current location or an address, then describe the run. The app returns a few routes to compare on the map. Recent searches are saved for each person.

To list or revoke access:

```bash
.venv/bin/python -m app.tokens list
.venv/bin/python -m app.tokens revoke "Your name"
```
