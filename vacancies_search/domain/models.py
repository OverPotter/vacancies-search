from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


AGE_WINDOWS = {"24h": 24, "3d": 72, "7d": 168}
BUCKETS = ("last_24_hours", "last_3_days", "last_7_days", "older", "unknown")
ENGLISH_OPTIONS = ("any", "required", "not-required", "unknown")
BELARUS_OPTIONS = ("any", "yes", "no", "unknown")
LOCATION_STATUS = ("any", "known", "unknown")
WORK_MODES = ("any", "remote", "hybrid", "office", "unknown")
SEARCH_KINDS = ("vacancies", "freelance")
SearchKind = Literal["vacancies", "freelance"]
ENGAGEMENTS = ("any", "project", "part-time", "unknown")
PAYMENT_TYPES = ("any", "fixed", "hourly", "unknown")


def canonical_job_url(value: str) -> str:
    try:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
            return ""
    except ValueError:
        return ""
    query = urlencode(
        sorted(
            (key, value)
            for key, value in parse_qsl(url.query, keep_blank_values=True)
            if not key.lower().startswith("utm_")
        )
    )
    return urlunsplit((url.scheme.lower(), url.netloc.lower(), url.path.rstrip("/"), query, ""))


@dataclass(frozen=True)
class Job:
    source: str
    title: str
    company: str
    url: str
    description: str = ""
    location: str = ""
    work_mode: str = "unknown"
    employment: str = ""
    published_at: Optional[datetime] = None
    tags: tuple[str, ...] = ()
    updated_at: Optional[datetime] = None
    publication_day_only: bool = False
    summary: str = ""
    work_modes: tuple[str, ...] = ()
    application_email: str = ""
    apply_url: str = ""
    country_code: str = ""
    engagement: str = "unknown"
    payment: str = "unknown"
    budget: str = ""
    duration: str = ""

    @property
    def key(self) -> str:
        return canonical_job_url(self.url)


@dataclass(frozen=True)
class SearchRequest:
    keywords: tuple[str, ...] = ()
    english: str = "any"
    belarus: str = "any"
    work_mode: str = "any"
    age: str = "all"
    limit: Optional[int] = None
    location_terms: tuple[str, ...] = ()
    location_status: str = "any"
    company: str = ""
    tags: tuple[str, ...] = ()
    source_filter: str = ""
    hh_areas: tuple[str, ...] = ()
    kind: SearchKind = "vacancies"
    engagement: str = "any"
    payment: str = "any"

    def __post_init__(self):
        if any(not area.isascii() or not area.isdecimal() or int(area) < 1 for area in self.hh_areas):
            raise ValueError("area: укажите числовой идентификатор региона HH.ru")
        terms = tuple(dict.fromkeys(" ".join(term.split()) for term in self.location_terms if term.strip()))
        object.__setattr__(self, "location_terms", terms)
        options = {
            "english": ENGLISH_OPTIONS,
            "belarus": BELARUS_OPTIONS,
            "work_mode": WORK_MODES,
            "age": (*AGE_WINDOWS, "all"),
            "location_status": LOCATION_STATUS,
            "kind": SEARCH_KINDS,
            "engagement": ENGAGEMENTS,
            "payment": PAYMENT_TYPES,
        }
        for field, choices in options.items():
            if getattr(self, field) not in choices:
                raise ValueError(f"{field}: допустимые значения {', '.join(choices)}")
        if self.limit is not None and self.limit < 1:
            raise ValueError("limit должен быть положительным числом")


@dataclass(frozen=True)
class SearchResult:
    buckets: dict[str, list[Job]]
    source_errors: dict[str, str]
    sources_succeeded: tuple[str, ...]
    fetched_at: datetime
    total: int
    aliases: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False, compare=False)

    @property
    def jobs(self) -> list[Job]:
        return [job for jobs in self.buckets.values() for job in jobs]

    def is_listed_in(self, job: Job, keys: set[str]) -> bool:
        return job.key in keys or not keys.isdisjoint(self.aliases.get(job.key, ()))
