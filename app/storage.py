"""SQLite storage for finished runs and a small key-value cache for external API responses.

Standard-library sqlite3 only: no server, no ORM, nearly zero memory on a small VPS.
"""

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from app.models import Run


class Storage:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    value TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    # Runs

    def save_run(self, run: Run) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO runs (id, created_at, status, data) VALUES (?, ?, ?, ?)",
                (run.id, run.created_at, run.status, run.model_dump_json()),
            )
            self._conn.commit()

    def get_run(self, run_id: str) -> Run | None:
        with self._lock:
            row = self._conn.execute("SELECT data FROM runs WHERE id = ?", (run_id,)).fetchone()
        return Run.model_validate_json(row[0]) if row else None

    def list_runs(self, limit: int = 30) -> list[Run]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [Run.model_validate_json(r[0]) for r in rows]

    def mark_interrupted(self) -> int:
        """Runs left 'running' by a previous process can never finish: mark them as failed."""
        count = 0
        for run in self.list_runs(limit=1000):
            if run.status in ("queued", "running"):
                run.status = "error"
                run.error = "Сервер було перезапущено під час обробки"
                self.save_run(run)
                count += 1
        return count

    # Cache

    def cache_get(self, key: str, ttl_seconds: float) -> Any | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT created_at, value FROM cache WHERE key = ?", (key,)
            ).fetchone()
        if not row or time.time() - row[0] > ttl_seconds:
            return None
        return json.loads(row[1])

    def cache_set(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO cache (key, created_at, value) VALUES (?, ?, ?)",
                (key, time.time(), json.dumps(value, ensure_ascii=False)),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
