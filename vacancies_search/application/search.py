from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional, Protocol

from vacancies_search.domain.deduplication import vacancy_groups
from vacancies_search.domain.models import BUCKETS, Job, SearchRequest, SearchResult
from vacancies_search.domain.policies import age_band, matches_request, publication_age, within_age


SearchProgress = Callable[[int, int], None]


class VacancySource(Protocol):
    name: str

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        ...


@dataclass(frozen=True)
class VacancySnapshot:
    jobs: list[Job]
    source_errors: dict[str, str]
    sources_succeeded: tuple[str, ...]
    fetched_at: datetime

    def matching_jobs(self, request: SearchRequest, now: datetime) -> Iterable[Job]:
        return (
            job for job in self.jobs
            if job.title.strip() and job.key and matches_request(job, request) and within_age(job, request.age, now)
        )

    def select(self, request: SearchRequest, now: datetime) -> SearchResult:
        oldest = datetime.min.replace(tzinfo=timezone.utc)
        jobs = sorted(
            self.matching_jobs(request, now),
            key=lambda job: job.published_at if publication_age(job, now) is not None else oldest,
            reverse=True,
        )
        groups = [tuple(dict.fromkeys(job.key for job in group)) for group in vacancy_groups(self.jobs)]
        identities = {key: group for group in groups for key in group}
        buckets = {band: [] for band in BUCKETS}
        aliases = {}
        seen = set()
        for job in jobs:
            key = job.key
            group = identities[key]
            if group[0] in seen:
                continue
            seen.add(group[0])
            if request.limit is None or len(seen) <= request.limit:
                buckets[age_band(job, now)].append(job)
                if len(group) > 1:
                    aliases[key] = tuple(alias for alias in group if alias != key)

        return SearchResult(buckets, self.source_errors, self.sources_succeeded, self.fetched_at, len(seen), aliases)


class SearchService:
    def __init__(self, sources: Iterable[VacancySource]):
        self._sources = tuple(sources)

    def search(self, request: SearchRequest, now: Optional[datetime] = None) -> SearchResult:
        snapshot = self.collect(request)
        return snapshot.select(request, now or snapshot.fetched_at)

    def collect(self, request: SearchRequest, progress: Optional[SearchProgress] = None) -> VacancySnapshot:
        def collect(source: VacancySource):
            fetched = []
            try:
                fetched.extend(source.fetch(request))
            except Exception as error:
                return fetched, str(error) or type(error).__name__
            return fetched, None

        jobs = []
        errors = {}
        succeeded = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(collect, source): source for source in self._sources}
            if progress:
                total = len(futures)
                progress(0, total)
                for completed, _ in enumerate(as_completed(futures), start=1):
                    progress(completed, total)

            for future, source in futures.items():
                fetched, error = future.result()
                if error is not None:
                    errors[source.name] = error
                if fetched or error is None:
                    succeeded.append(source.name)
                jobs.extend(fetched)

        return VacancySnapshot(jobs, errors, tuple(succeeded), datetime.now(timezone.utc))
