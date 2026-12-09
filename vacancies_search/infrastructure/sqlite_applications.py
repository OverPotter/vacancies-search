import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from vacancies_search.domain.applications import Application, ApplicationChannel
from vacancies_search.domain.models import Job


class SqliteApplications:
    def __init__(self, path: Path):
        self.path = path
        with closing(self._connect()) as db, db:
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
                    UNIQUE (vacancy_key, channel)
                )
            """)

    def _connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def list(self) -> list[Application]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM vacancy_applications ORDER BY id DESC").fetchall()
        return [Application(**row) for row in rows]

    def vacancy_keys(self) -> set[str]:
        with closing(self._connect()) as db:
            return {row[0] for row in db.execute("SELECT DISTINCT vacancy_key FROM vacancy_applications")}

    def record(self, job: Job, channel: ApplicationChannel) -> Application:
        with closing(self._connect()) as db, db:
            return record_application(db, job, channel)

    def remove(self, application_id: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM vacancy_applications WHERE id = ?", (application_id,))


def record_application(db: sqlite3.Connection, job: Job, channel: ApplicationChannel) -> Application:
    key = job.key
    if not key:
        raise ValueError("У вакансии должна быть обычная ссылка HTTP или HTTPS.")
    db.execute("""
        INSERT INTO vacancy_applications (vacancy_key, url, title, company, source, channel, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (vacancy_key, channel) DO NOTHING
    """, (key, job.url, job.title, job.company, job.source, channel, datetime.now(timezone.utc).isoformat()))
    row = db.execute(
        "SELECT * FROM vacancy_applications WHERE vacancy_key = ? AND channel = ?", (key, channel),
    ).fetchone()
    return Application(**row)
