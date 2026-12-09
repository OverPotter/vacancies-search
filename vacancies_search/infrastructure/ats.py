from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable
from urllib.parse import quote

from vacancies_search.domain.models import Job, SearchRequest
from vacancies_search.domain.policies import detect_work_mode
from .http import request_json
from .normalization import clean_text as text, parse_datetime


@dataclass(frozen=True)
class GreenhouseSource:
    board: str

    @property
    def name(self) -> str:
        return f"greenhouse:{self.board}"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{quote(self.board, safe='')}/jobs?content=true"
        for row in request_json(url)["jobs"]:
            description = text(row.get("content"), keep_mailto=True)
            location = text((row.get("location") or {}).get("name"))
            title = text(row.get("title"))
            mode = detect_work_mode(f"{title} {location}")
            yield Job(
                source=self.name,
                title=title,
                company=text(row.get("company_name")) or self.board,
                url=row.get("absolute_url") or "",
                description=description,
                location=location,
                work_mode=detect_work_mode(description) if mode == "unknown" else mode,
                published_at=parse_datetime(row.get("first_published")),
                updated_at=parse_datetime(row.get("updated_at")),
                apply_url=row.get("absolute_url") or "",
            )


@dataclass(frozen=True)
class AshbySource:
    board: str

    @property
    def name(self) -> str:
        return f"ashby:{self.board}"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{quote(self.board, safe='')}"
        for row in request_json(url)["jobs"]:
            if row.get("isListed") is False:
                continue
            yield Job(
                source=self.name,
                title=text(row.get("title")),
                company=self.board,
                url=row.get("jobUrl") or "",
                description=text(row.get("descriptionHtml") or row.get("descriptionPlain"), keep_mailto=True),
                location=text(row.get("location")),
                work_mode=detect_work_mode(text(row.get("workplaceType")), row.get("isRemote") is True),
                employment=text(row.get("employmentType")),
                published_at=parse_datetime(row.get("publishedAt")),
                apply_url=row.get("applyUrl") or "",
            )


@dataclass(frozen=True)
class LeverSource:
    board: str

    @property
    def name(self) -> str:
        return f"lever:{self.board}"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        url = f"https://api.lever.co/v0/postings/{quote(self.board, safe='')}?mode=json"
        for row in request_json(url):
            categories = row.get("categories") or {}
            sections = [text(row.get("description") or row.get("descriptionPlain"), keep_mailto=True)]
            sections.extend(text(part.get("content"), keep_mailto=True) for part in row.get("lists") or [])
            yield Job(
                source=self.name,
                title=text(row.get("text")),
                company=self.board,
                url=row.get("hostedUrl") or "",
                description=" ".join(sections),
                location=text(categories.get("allLocations") or categories.get("location")),
                work_mode=detect_work_mode(text(row.get("workplaceType"))),
                employment=text(categories.get("commitment")),
                apply_url=row.get("applyUrl") or "",
            )
