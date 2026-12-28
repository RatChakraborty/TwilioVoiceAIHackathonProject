"""Deals on disk. SQLite keeps local setup to zero steps."""

import json
import sqlite3
import time
from pathlib import Path

KEEP_SECONDS = 30 * 24 * 3600


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS deals (id TEXT PRIMARY KEY, saved_at REAL, data TEXT)"
        )
        # Old deals hold names, emails and private limits, so they do not stay around.
        self.db.execute("DELETE FROM deals WHERE saved_at < ?", (time.time() - KEEP_SECONDS,))
        self.db.commit()

    def save(self, deal_id: str, data: dict) -> None:
        self.db.execute(
            "INSERT INTO deals VALUES (?, ?, ?) ON CONFLICT(id) "
            "DO UPDATE SET saved_at = excluded.saved_at, data = excluded.data",
            (deal_id, time.time(), json.dumps(data)),
        )
        self.db.commit()

    def all(self) -> list[dict]:
        rows = self.db.execute("SELECT data FROM deals ORDER BY saved_at DESC LIMIT 2000")
        return [json.loads(row[0]) for row in rows]

    def close(self) -> None:
        self.db.close()
