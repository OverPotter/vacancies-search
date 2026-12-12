from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Iterable
from urllib.error import URLError
from urllib.parse import quote

from vacancies_search.domain.apply import https_url
from vacancies_search.domain.models import Job, SearchRequest
from vacancies_search.domain.policies import matches_keywords
from .feeds import RssSource
from .http import request_json
from .normalization import clean_text, parse_datetime


class WorkingNomadsSource:
    name = "workingnomads"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        rows = request_json("https://www.workingnomads.com/api/exposed_jobs/")
        for row in rows:
            job = Job(
                source=self.name,
                title=clean_text(row.get("title")),
                company=clean_text(row.get("company_name")),
                url=row.get("url") or "",
                description=clean_text(row.get("description"), keep_mailto=True),
                location=clean_text(row.get("location")),
                work_mode="remote",
                published_at=parse_datetime(row.get("pub_date")),
                tags=tuple(tag.strip() for tag in clean_text(row.get("tags")).split(",") if tag.strip()),
            )
            if matches_keywords(job, request.keywords):
                yield job


@dataclass(frozen=True)
class DevITJobsSource:
    name: str
    origin: str

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        feed = RssSource(self.name, f"{self.origin}/rss")
        jobs = list(feed.fetch(request))
        details = self._details()
        for job in jobs:
            title, separator, company = job.title.rpartition(" @ ")
            if separator:
                job = replace(job, title=title, company=re.sub(r"\s+\[[^\]]+\]$", "", company))
            if row := details.get(job.key):
                job = self._enrich(job, row)
            if matches_keywords(job, request.keywords):
                yield job

    def _details(self) -> dict:
        try:
            rows = request_json(f"{self.origin}/api/jobsLight", timeout=6)
        except (URLError, TimeoutError, ValueError):
            return {}
        if not isinstance(rows, list):
            return {}
        return {
            f"{self.origin}/jobs/{quote(row['jobUrl'], safe='')}": row
            for row in rows if isinstance(row, dict) and isinstance(row.get("jobUrl"), str)
        }

    @staticmethod
    def _enrich(job: Job, row: dict) -> Job:
        mode = row.get("workplace")
        city = clean_text(row.get("actualCity") or row.get("cityCategory"))
        region = clean_text(row.get("stateCategory"))
        location = ", ".join(dict.fromkeys(filter(None, (city, region))))
        if mode == "remote" and row.get("remoteType") == "anywhere":
            location = "Worldwide"
        return replace(
            job,
            title=clean_text(row.get("name")) or job.title,
            company=clean_text(row.get("company")) or job.company,
            work_mode=mode if mode in {"remote", "hybrid", "office"} else job.work_mode,
            location=location or job.location,
            employment=clean_text(row.get("jobType")),
            tags=tuple(clean_text(tag) for tag in (row.get("technologies") or []) if clean_text(tag)),
            apply_url=https_url(row.get("redirectJobUrl") or ""),
        )
