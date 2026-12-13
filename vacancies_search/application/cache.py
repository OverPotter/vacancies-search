from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Callable, Optional, Protocol

from vacancies_search.domain.models import SearchRequest
from .search import SearchProgress, SearchService, VacancySnapshot, VacancySource


CACHE_TTL = timedelta(hours=24)


class SnapshotCache(Protocol):
    def get(self, key: str) -> Optional[VacancySnapshot]: ...
    def save(self, key: str, snapshot: VacancySnapshot) -> None: ...


@dataclass(frozen=True)
class CachedSnapshot:
    snapshot: VacancySnapshot
    status: str

    @property
    def expires_at(self) -> datetime:
        return self.snapshot.fetched_at + CACHE_TTL


class CachedSearch:
    def __init__(
        self,
        cache: SnapshotCache,
        service_factory: Callable[[list[VacancySource]], SearchService] = SearchService,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        scope: tuple[str, ...] = (),
    ):
        self.cache = cache
        self.service_factory = service_factory
        self.clock = clock
        self.scope = scope
        self.locks = tuple(Lock() for _ in range(16))

    def load(
        self, sources: list[VacancySource], request: SearchRequest, refresh: bool = False,
        progress: Optional[SearchProgress] = None,
    ) -> CachedSnapshot:
        keywords = tuple(dict.fromkeys(" ".join(term.split()) for term in request.keywords if term.strip()))
        names = [source.name for source in sources]
        scope = [5, [term.casefold() for term in keywords], names, self.scope]
        if request.kind != "vacancies":
            scope.append(request.kind)
        if "hh" in names:
            scope.append([2, sorted(set(request.hh_areas))])
        key = json.dumps(scope)
        started = self.clock()
        with self.locks[hash(key) % len(self.locks)]:
            cached = self.cache.get(key)
            if cached and (
                cached.fetched_at > started
                or (not refresh and self.clock() - cached.fetched_at < CACHE_TTL)
            ):
                return CachedSnapshot(cached, "hit")

            service = self.service_factory(sources)
            source_request = SearchRequest(keywords=keywords, hh_areas=request.hh_areas, kind=request.kind)
            snapshot = service.collect(source_request, progress) if progress else service.collect(source_request)
            snapshot = replace(snapshot, fetched_at=self.clock())
            if snapshot.sources_succeeded:
                self.cache.save(key, snapshot)
                return CachedSnapshot(snapshot, "refreshed")
            if cached:
                snapshot = replace(cached, source_errors=snapshot.source_errors)
                return CachedSnapshot(snapshot, "stale")
            return CachedSnapshot(snapshot, "unavailable")
