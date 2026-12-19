"""Thread-safe SQLite WAL connection manager and schema migrator."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from backend.config import DEFAULT_SETTINGS, bundle_root, db_path


MIGRATIONS_DIR = bundle_root() / "backend" / "db" / "migrations"


class Database:
    """Thread-safe SQLite database wrapper with WAL mode and auto-migration."""

    def __init__(self, path: Path | str | None = None) -> None:
        self._is_memory = str(path) == ":memory:"
        self.path = Path(":memory:") if self._is_memory else (Path(path) if path is not None else db_path())
        if not self._is_memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._local = threading.local()
        self._shared_memory_conn: sqlite3.Connection | None = None
        self._connections: list[sqlite3.Connection] = []
        self._conn_lock = threading.Lock()
        self.migrate()
        self._ensure_default_settings()

    def _get_connection(self) -> sqlite3.Connection:
        if self._is_memory:
            with self._conn_lock:
                if self._shared_memory_conn is None:
                    conn = sqlite3.connect(":memory:", timeout=30.0, isolation_level=None, check_same_thread=False)
                    conn.row_factory = sqlite3.Row
                    conn.execute("PRAGMA foreign_keys=ON;")
                    self._shared_memory_conn = conn
                    self._connections.append(conn)
                return self._shared_memory_conn
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(
                str(self.path),
                timeout=30.0,
                isolation_level=None,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=15000;")
            self._local.conn = conn
            with self._conn_lock:
                self._connections.append(conn)
        return conn

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        yield self._get_connection()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._get_connection()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if self._is_memory:
            with self._write_lock:
                rows = self._get_connection().execute(sql, params).fetchall()
                return [dict(row) for row in rows]
        with self.read() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(row) for row in rows]

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        if self._is_memory:
            with self._write_lock:
                row = self._get_connection().execute(sql, params).fetchone()
                return dict(row) if row is not None else None
        with self.read() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self.transaction() as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount

    def migrate(self) -> None:
        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        with self._write_lock:
            conn = self._get_connection()
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL)"
            )
            applied = {
                int(row["version"])
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for sql_file in migration_files:
                prefix = sql_file.stem.split("_", 1)[0]
                if not prefix.isdigit():
                    continue
                version = int(prefix)
                if version in applied:
                    continue
                script = sql_file.read_text(encoding="utf-8")
                conn.executescript(script)
                conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (version, int(time.time())),
                )

    def _ensure_default_settings(self) -> None:
        now = int(time.time())
        with self.transaction() as conn:
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                    (key, json.dumps(value, ensure_ascii=False), now),
                )

    def get_settings(self) -> dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        for row in self.query_all("SELECT key, value_json FROM app_settings"):
            try:
                result[str(row["key"])] = json.loads(str(row["value_json"]))
            except ValueError:
                pass
        return result

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value_json FROM app_settings WHERE key = ?", (key,))
        if row is None:
            return DEFAULT_SETTINGS.get(key, default)
        try:
            return json.loads(str(row["value_json"]))
        except ValueError:
            return DEFAULT_SETTINGS.get(key, default)

    def set_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        now = int(time.time())
        with self.transaction() as conn:
            for key, value in updates.items():
                conn.execute(
                    "INSERT INTO app_settings(key, value_json, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
                    (str(key), json.dumps(value, ensure_ascii=False), now),
                )
        return self.get_settings()

    def close(self) -> None:
        with self._conn_lock:
            for conn in self._connections:
                try:
                    conn.close()
                except Exception:
                    pass
            self._connections.clear()
        if hasattr(self._local, "conn"):
            delattr(self._local, "conn")
