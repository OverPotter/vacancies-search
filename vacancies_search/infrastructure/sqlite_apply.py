from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock

from vacancies_search.domain.apply import ApplyOptions
from vacancies_search.domain.models import Job
from .apply_pages import direct_options, inspect_page, supported_page


class PublicApplications:
    def __init__(self, path: Path):
        self.path = path
        self.lock = Lock()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS public_applications (
                    vacancy_key TEXT PRIMARY KEY, expires_at TEXT NOT NULL, payload TEXT NOT NULL
                )
            """)

    def resolve(self, jobs: list[Job], max_pages: int = 24) -> dict[str, ApplyOptions]:
        now = datetime.now(timezone.utc)
        results = {}
        uncached = []
        with self.lock:
            with closing(sqlite3.connect(self.path)) as db:
                cached = {
                    key: ApplyOptions(**json.loads(payload))
                    for key, payload in db.execute(
                        "SELECT vacancy_key, payload FROM public_applications WHERE expires_at > ?",
                        (now.isoformat(),),
                    )
                }
            for job in jobs:
                direct = direct_options(job)
                prior = cached.get(job.key)
                if direct.email:
                    results[job.key] = replace(direct, status="listed")
                elif prior:
                    results[job.key] = replace(prior, telegram_url=direct.telegram_url or prior.telegram_url)
                elif supported_page(job.url):
                    uncached.append(job)
                    results[job.key] = replace(direct, status="pending")
                else:
                    results[job.key] = direct
            selected = uncached[:max_pages]
            if not selected:
                return results
            with ThreadPoolExecutor(max_workers=8) as pool:
                fresh = dict(zip((job.key for job in selected), pool.map(inspect_page, selected)))
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("DELETE FROM public_applications WHERE expires_at <= ?", (now.isoformat(),))
                db.executemany("""
                    INSERT INTO public_applications VALUES (?, ?, ?)
                    ON CONFLICT(vacancy_key) DO UPDATE SET expires_at = excluded.expires_at, payload = excluded.payload
                """, [
                    (key, (now + (timedelta(hours=1) if value.status == "unavailable" else timedelta(days=1))).isoformat(),
                     json.dumps(asdict(value), ensure_ascii=False))
                    for key, value in fresh.items()
                ])
            results.update(fresh)
        return results
