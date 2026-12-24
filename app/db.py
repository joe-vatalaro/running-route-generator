import hashlib
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import DAILY_SEARCH_CAP, DATABASE_PATH

_LOCK = threading.Lock()


def connect(path: Path = DATABASE_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def init_db(connection: sqlite3.Connection) -> None:
    with _LOCK:
        _init_db(connection)


def _init_db(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS tokens (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            daily_cap INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            revoked_at TEXT
        );
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY,
            token_id INTEGER NOT NULL,
            session_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY(token_id) REFERENCES tokens(id)
        );
        CREATE TABLE IF NOT EXISTS usage (
            id INTEGER PRIMARY KEY,
            token_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL,
            duration_ms INTEGER,
            ors_calls INTEGER,
            input_tokens INTEGER,
            output_tokens INTEGER,
            web_searches INTEGER,
            cost_usd REAL,
            FOREIGN KEY(token_id) REFERENCES tokens(id)
        );
        CREATE TABLE IF NOT EXISTS cache (
            key TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS searches (
            id INTEGER PRIMARY KEY,
            token_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            text TEXT NOT NULL,
            start_lat REAL NOT NULL,
            start_lon REAL NOT NULL,
            units TEXT NOT NULL,
            result_json TEXT NOT NULL,
            FOREIGN KEY(token_id) REFERENCES tokens(id)
        );
        CREATE INDEX IF NOT EXISTS searches_token_created
            ON searches (token_id, created_at DESC);
        """
    )
    connection.commit()


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def create_token(connection: sqlite3.Connection, name: str, token: str, daily_cap: int = DAILY_SEARCH_CAP) -> int:
    with _LOCK:
        cursor = connection.execute(
            """
            INSERT INTO tokens (name, token_hash, daily_cap, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (name, hash_secret(token), daily_cap, utc_now().isoformat()),
        )
        connection.commit()
        return int(cursor.lastrowid)


def token_by_raw(connection: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    with _LOCK:
        return connection.execute(
            "SELECT * FROM tokens WHERE token_hash = ?",
            (hash_secret(token),),
        ).fetchone()


def list_tokens(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    with _LOCK:
        return connection.execute(
            """
            SELECT tokens.*, COUNT(usage.id) AS use_count, MAX(usage.created_at) AS last_used
            FROM tokens
            LEFT JOIN usage ON usage.token_id = tokens.id
            GROUP BY tokens.id
            ORDER BY tokens.id
            """
        ).fetchall()


def revoke_token(connection: sqlite3.Connection, name: str) -> bool:
    with _LOCK:
        cursor = connection.execute(
            "UPDATE tokens SET revoked_at = ? WHERE name = ? AND revoked_at IS NULL",
            (utc_now().isoformat(), name),
        )
        connection.commit()
        return cursor.rowcount > 0


def create_session(connection: sqlite3.Connection, token_id: int, session_token: str) -> None:
    now = utc_now()
    with _LOCK:
        connection.execute(
            """
            INSERT INTO sessions (token_id, session_hash, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (token_id, hash_secret(session_token), now.isoformat(), (now + timedelta(days=365)).isoformat()),
        )
        connection.commit()


def token_for_session(connection: sqlite3.Connection, session_token: str) -> sqlite3.Row | None:
    with _LOCK:
        return connection.execute(
            """
            SELECT tokens.*
            FROM sessions
            JOIN tokens ON tokens.id = sessions.token_id
            WHERE sessions.session_hash = ? AND sessions.expires_at > ?
            """,
            (hash_secret(session_token), utc_now().isoformat()),
        ).fetchone()


def searches_today(connection: sqlite3.Connection, token_id: int) -> int:
    start = utc_now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    with _LOCK:
        row = connection.execute(
            """
            SELECT COUNT(*) AS n FROM usage
            WHERE token_id = ? AND created_at >= ? AND status = 'ok'
            """,
            (token_id, start),
        ).fetchone()
        return int(row["n"])


def record_usage(
    connection: sqlite3.Connection,
    token_id: int,
    status: str,
    duration_ms: int,
    ors_calls: int,
    input_tokens: int = 0,
    output_tokens: int = 0,
    web_searches: int = 0,
    cost_usd: float = 0,
) -> None:
    with _LOCK:
        connection.execute(
            """
            INSERT INTO usage (
                token_id, created_at, status, duration_ms, ors_calls,
                input_tokens, output_tokens, web_searches, cost_usd
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                token_id,
                utc_now().isoformat(),
                status,
                duration_ms,
                ors_calls,
                input_tokens,
                output_tokens,
                web_searches,
                cost_usd,
            ),
        )
        connection.commit()


def save_search(
    connection: sqlite3.Connection,
    token_id: int,
    text: str,
    start_lat: float,
    start_lon: float,
    units: str,
    result_json: str,
    keep: int = 50,
) -> int:
    with _LOCK:
        cursor = connection.execute(
            """
            INSERT INTO searches (token_id, created_at, text, start_lat, start_lon, units, result_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (token_id, utc_now().isoformat(), text, start_lat, start_lon, units, result_json),
        )
        search_id = int(cursor.lastrowid)
        connection.execute(
            """
            DELETE FROM searches
            WHERE token_id = ? AND id NOT IN (
                SELECT id FROM searches WHERE token_id = ? ORDER BY id DESC LIMIT ?
            )
            """,
            (token_id, token_id, keep),
        )
        connection.commit()
        return search_id


def list_searches(connection: sqlite3.Connection, token_id: int, limit: int = 20) -> list[sqlite3.Row]:
    with _LOCK:
        return connection.execute(
            """
            SELECT id, created_at, text, start_lat, start_lon, units
            FROM searches
            WHERE token_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (token_id, limit),
        ).fetchall()


def search_for_token(connection: sqlite3.Connection, token_id: int, search_id: int) -> sqlite3.Row | None:
    with _LOCK:
        return connection.execute(
            """
            SELECT id, created_at, text, start_lat, start_lon, units, result_json
            FROM searches
            WHERE id = ? AND token_id = ?
            """,
            (search_id, token_id),
        ).fetchone()


def cache_get(connection: sqlite3.Connection, key: str) -> str | None:
    with _LOCK:
        row = connection.execute(
            "SELECT payload_json, expires_at FROM cache WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None or row["expires_at"] <= utc_now().isoformat():
            return None
        return row["payload_json"]


def cache_set(
    connection: sqlite3.Connection,
    key: str,
    kind: str,
    payload_json: str,
    days: int,
) -> None:
    expires = (utc_now() + timedelta(days=days)).isoformat()
    with _LOCK:
        connection.execute(
            """
            INSERT INTO cache (key, kind, payload_json, expires_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                kind = excluded.kind,
                payload_json = excluded.payload_json,
                expires_at = excluded.expires_at
            """,
            (key, kind, payload_json, expires),
        )
        connection.commit()
