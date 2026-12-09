from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from vacancies_search.application.search import VacancySnapshot
from vacancies_search.domain.models import Job


class SqliteSnapshotCache:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS search_snapshots (
                    key TEXT PRIMARY KEY,
                    fetched_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
            """)

    def get(self, key: str) -> Optional[VacancySnapshot]:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT fetched_at, payload FROM search_snapshots WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        timestamp, payload = row
        data = json.loads(payload)
        return VacancySnapshot(
            jobs=[_load_job(job) for job in data["jobs"]],
            source_errors=data["source_errors"],
            sources_succeeded=tuple(data["sources_succeeded"]),
            fetched_at=datetime.fromisoformat(timestamp),
        )

    def save(self, key: str, snapshot: VacancySnapshot) -> None:
        payload = json.dumps(asdict(snapshot), ensure_ascii=False, default=datetime.isoformat)
        cutoff = (snapshot.fetched_at - timedelta(days=7)).isoformat()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                INSERT INTO search_snapshots (key, fetched_at, payload) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET fetched_at = excluded.fetched_at, payload = excluded.payload
            """, (key, snapshot.fetched_at.isoformat(), payload))
            db.execute("DELETE FROM search_snapshots WHERE fetched_at < ?", (cutoff,))


def _load_job(data: dict) -> Job:
    for name in ("published_at", "updated_at"):
        if data.get(name):
            data[name] = datetime.fromisoformat(data[name])
    for name in ("tags", "work_modes"):
        data[name] = tuple(data.get(name, ()))
    return Job(**data)
