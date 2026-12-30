"""Deals on disk. SQLite keeps local setup to zero steps."""

import json
import sqlite3
import time
from pathlib import Path

KEEP_SECONDS = 30 * 24 * 3600
KEEP_PROFILE_SECONDS = 90 * 24 * 3600


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS deals (id TEXT PRIMARY KEY, saved_at REAL, data TEXT)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS profiles (id TEXT PRIMARY KEY, saved_at REAL, data TEXT)"
        )
        unused = time.time() - KEEP_PROFILE_SECONDS
        self.db.execute("DELETE FROM profiles WHERE saved_at < ?", (unused,))
        # Old deals hold names, emails and private limits, so they do not stay around.
        self.db.execute("DELETE FROM deals WHERE saved_at < ?", (time.time() - KEEP_SECONDS,))
        self.db.commit()

    def save(self, deal_id: str, data: dict) -> None:
        self._put("deals", deal_id, data)

    def save_profile(self, profile_id: str, data: dict) -> None:
        self._put("profiles", profile_id, data)

    def _put(self, table: str, key: str, data: dict) -> None:
        self.db.execute(
            f"INSERT INTO {table} VALUES (?, ?, ?) ON CONFLICT(id) "
            "DO UPDATE SET saved_at = excluded.saved_at, data = excluded.data",
            (key, time.time(), json.dumps(data)),
        )
        self.db.commit()

    def forget(self, profile_id: str) -> None:
        self.db.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
        self.db.commit()

    def profiles(self) -> list[dict]:
        return [json.loads(row[0]) for row in self.db.execute("SELECT data FROM profiles")]

    def all(self) -> list[dict]:
        rows = self.db.execute("SELECT data FROM deals ORDER BY saved_at DESC LIMIT 2000")
        return [json.loads(row[0]) for row in rows]

    def close(self) -> None:
        self.db.close()
