from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Optional

from vacancies_search.application.search import SearchProgress
from vacancies_search.domain.apply import ApplyOptions
from vacancies_search.domain.models import Job
from .apply_pages import direct_options, inspect_page, supported_page


CONTACT_CACHE_VERSION = "contacts-v2:"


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

    def resolve(
        self, jobs: list[Job], max_pages: int = 24, *, progress: Optional[SearchProgress] = None,
    ) -> dict[str, ApplyOptions]:
        now = datetime.now(timezone.utc)
        results = {}
        uncached = []
        with self.lock:
            with closing(sqlite3.connect(self.path)) as db:
                cached = {
                    key.removeprefix(CONTACT_CACHE_VERSION): ApplyOptions(**json.loads(payload))
                    for key, payload in db.execute(
                        "SELECT vacancy_key, payload FROM public_applications WHERE expires_at > ? AND vacancy_key LIKE ?",
                        (now.isoformat(), CONTACT_CACHE_VERSION + "%"),
                    )
                }
            for job in jobs:
                direct = direct_options(job)
                prior = cached.get(job.key)
                if direct.email:
                    results[job.key] = replace(direct, status="listed")
                elif prior:
                    results[job.key] = replace(prior, telegram_url=prior.telegram_url or direct.telegram_url)
                elif supported_page(job.url):
                    uncached.append(job)
                    results[job.key] = replace(direct, status="pending")
                else:
                    results[job.key] = direct
            selected = uncached[:max_pages]
            completed = sum(value.status in {"checked", "unavailable"} for value in results.values())
            total = completed + len(uncached)
            if progress:
                progress(completed, total)
            if not selected:
                return results
            fresh = {}
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = {pool.submit(inspect_page, job): job.key for job in selected}
                for future in as_completed(futures):
                    fresh[futures[future]] = future.result()
                    completed += 1
                    if progress:
                        progress(completed, total)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("DELETE FROM public_applications WHERE expires_at <= ?", (now.isoformat(),))
                db.executemany("""
                    INSERT INTO public_applications VALUES (?, ?, ?)
                    ON CONFLICT(vacancy_key) DO UPDATE SET expires_at = excluded.expires_at, payload = excluded.payload
                """, [
                    (CONTACT_CACHE_VERSION + key,
                     (now + (timedelta(hours=1) if value.status == "unavailable" else timedelta(days=1))).isoformat(),
                     json.dumps(asdict(value), ensure_ascii=False))
                    for key, value in fresh.items()
                ])
            results.update(fresh)
        return results
