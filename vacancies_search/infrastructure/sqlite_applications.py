from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4

from vacancies_search.domain.applications import Application, ApplicationChannel
from vacancies_search.domain.models import Job


class SqliteApplications:
    def __init__(self, path: Path):
        self.path = path
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS vacancy_applications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vacancy_key TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    source TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    automatic INTEGER NOT NULL DEFAULT 0,
                    UNIQUE (vacancy_key, channel)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS hh_application_previews (
                    id TEXT PRIMARY KEY, expires_at TEXT NOT NULL, urls TEXT NOT NULL
                )
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(vacancy_applications)")}
            if "automatic" not in columns:
                db.execute("ALTER TABLE vacancy_applications ADD COLUMN automatic INTEGER NOT NULL DEFAULT 0")
                db.execute("UPDATE vacancy_applications SET channel = 'hh' WHERE source = 'hh' AND channel = 'site'")
                outgoing_columns = {row["name"] for row in db.execute("PRAGMA table_info(outgoing_mail)")}
                if outgoing_columns:
                    delivery_channel = "sent.channel" if "channel" in outgoing_columns else "'email'"
                    db.execute(f"""
                        UPDATE vacancy_applications AS entry SET automatic = 1
                        WHERE EXISTS (
                            SELECT 1 FROM outgoing_mail AS sent
                            WHERE sent.status = 'sent' AND sent.vacancy_key = entry.vacancy_key
                              AND {delivery_channel} = entry.channel
                        )
                    """)

    def _connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def list(self) -> list[Application]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM vacancy_applications ORDER BY id DESC").fetchall()
        return [_read_application(row) for row in rows]

    def vacancy_keys(self) -> set[str]:
        with closing(self._connect()) as db:
            return {row[0] for row in db.execute("SELECT DISTINCT vacancy_key FROM vacancy_applications")}

    def record(self, job: Job, channel: ApplicationChannel, automatic: bool = False) -> Application:
        with closing(self._connect()) as db, db:
            return record_application(db, job, channel, automatic)

    def remove(self, application_id: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM vacancy_applications WHERE id = ?", (application_id,))

    def save_hh_preview(self, urls: list[str], now: datetime) -> str:
        identifier = uuid4().hex
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM hh_application_previews WHERE expires_at <= ?", (now.isoformat(),))
            db.execute("INSERT INTO hh_application_previews VALUES (?, ?, ?)", (
                identifier, (now + timedelta(minutes=30)).isoformat(), json.dumps(urls),
            ))
        return identifier

    def hh_preview(self, identifier: str, now: datetime) -> Optional[list[str]]:
        with closing(self._connect()) as db:
            row = db.execute("SELECT urls FROM hh_application_previews WHERE id = ? AND expires_at > ?",
                             (identifier, now.isoformat())).fetchone()
        return json.loads(row["urls"]) if row else None


def _read_application(row: sqlite3.Row) -> Application:
    return Application(**{**row, "automatic": bool(row["automatic"])})


def record_application(
    db: sqlite3.Connection, job: Job, channel: ApplicationChannel, automatic: bool = False,
) -> Application:
    key = job.key
    if not key:
        raise ValueError("У вакансии должна быть обычная ссылка HTTP или HTTPS.")
    db.execute("""
        INSERT INTO vacancy_applications (vacancy_key, url, title, company, source, channel, recorded_at, automatic)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (vacancy_key, channel) DO UPDATE SET automatic = 1
        WHERE excluded.automatic = 1 AND vacancy_applications.automatic = 0
    """, (key, job.url, job.title, job.company, job.source, channel, datetime.now(timezone.utc).isoformat(), automatic))
    row = db.execute(
        "SELECT * FROM vacancy_applications WHERE vacancy_key = ? AND channel = ?", (key, channel),
    ).fetchone()
    return _read_application(row)
