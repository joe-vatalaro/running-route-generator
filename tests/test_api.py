from pathlib import Path

from fastapi.testclient import TestClient

from app.db import create_token, init_db, revoke_token
from app.main import app
from app.models import Candidate, SearchResult


def test_session_search_revoke_and_cap(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    monkeypatch.setattr("app.main.connect", lambda: __import__("app.db", fromlist=["connect"]).connect(db_path))
    monkeypatch.setattr("app.config.DATABASE_PATH", db_path)

    with TestClient(app) as client:
        connection = client.app.state.db
        init_db(connection)
        create_token(connection, "Mom", "good-token", daily_cap=1)
        create_token(connection, "Revoked", "revoked-token", daily_cap=5)
        revoke_token(connection, "Revoked")

        denied = client.post("/api/session", json={"token": "revoked-token"})
        assert denied.status_code == 401

        login = client.post("/api/session", json={"token": "good-token"})
        assert login.status_code == 200
        me = client.get("/api/me")
        assert me.status_code == 200
        assert me.json()["searches_left"] == 1

        monkeypatch.setattr(
            "app.main.generate_routes",
            lambda *args, **kwargs: SearchResult(
                candidates=[],
                chosen=[
                    Candidate(
                        id="c1",
                        direction_deg=0,
                        coordinates=[(-73.98, 40.75, 10.0), (-73.97, 40.76, 12.0)],
                        distance_m=3200,
                        climb_m=12,
                        busy_share=0.1,
                        repeat_share=0.0,
                        surface_mismatch=0.0,
                        score=0.2,
                        within_tolerance=True,
                    )
                ],
                assumptions=[],
                notice=None,
                ors_calls=4,
            ),
        )
        search = client.post(
            "/api/routes",
            json={
                "text": "2 mile loop",
                "start": {"lat": 40.75, "lon": -73.98},
                "spec": {"distance_m": 3219, "shape": "loop"},
            },
        )
        assert search.status_code == 200
        assert search.json()["routes"][0]["id"] == "c1"
        saved_id = search.json()["id"]

        history = client.get("/api/searches")
        assert history.status_code == 200
        assert history.json()["searches"][0]["id"] == saved_id
        assert history.json()["searches"][0]["text"] == "2 mile loop"

        reopened = client.get(f"/api/searches/{saved_id}")
        assert reopened.status_code == 200
        assert reopened.json()["routes"][0]["id"] == "c1"
        assert reopened.json()["start"]["lat"] == 40.75

        over_cap = client.post(
            "/api/routes",
            json={"start": {"lat": 40.75, "lon": -73.98}, "spec": {"distance_m": 3219, "shape": "loop"}},
        )
        assert over_cap.status_code == 429

        revoke_token(connection, "Mom")
        after_revoke = client.get("/api/me")
        assert after_revoke.status_code == 401


def test_saved_searches_stay_with_their_user(tmp_path, monkeypatch):
    db_path = tmp_path / "history.db"
    monkeypatch.setattr("app.main.connect", lambda: __import__("app.db", fromlist=["connect"]).connect(db_path))
    monkeypatch.setattr("app.config.DATABASE_PATH", db_path)

    with TestClient(app) as client:
        connection = client.app.state.db
        init_db(connection)
        create_token(connection, "Mom", "mom-token", daily_cap=2)
        create_token(connection, "Dad", "dad-token", daily_cap=2)
        monkeypatch.setattr(
            "app.main.generate_routes",
            lambda *args, **kwargs: SearchResult(
                candidates=[],
                chosen=[
                    Candidate(
                        id="c1",
                        direction_deg=0,
                        coordinates=[(-73.98, 40.75, 10.0), (-73.97, 40.76, 12.0)],
                        distance_m=3200,
                        climb_m=12,
                        busy_share=0.1,
                        repeat_share=0.0,
                        surface_mismatch=0.0,
                        score=0.2,
                        within_tolerance=True,
                    )
                ],
                assumptions=[],
                notice=None,
                ors_calls=4,
            ),
        )

        client.post("/api/session", json={"token": "mom-token"})
        saved = client.post(
            "/api/routes",
            json={
                "text": "Mom loop",
                "start": {"lat": 40.75, "lon": -73.98},
                "spec": {"distance_m": 3219, "shape": "loop"},
            },
        )
        mom_id = saved.json()["id"]

        client.post("/api/session", json={"token": "dad-token"})
        dad_history = client.get("/api/searches")
        assert dad_history.json()["searches"] == []
        hidden = client.get(f"/api/searches/{mom_id}")
        assert hidden.status_code == 404


def test_healthz():
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"ok": True}
