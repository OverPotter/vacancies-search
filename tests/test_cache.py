from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from vacancies_search.application.cache import CachedSearch
from vacancies_search.application.search import SearchService
from vacancies_search.domain.models import SearchRequest
from vacancies_search.infrastructure.sqlite_cache import SqliteSnapshotCache
from test_domain_and_reporting import BASE_JOB, NOW, BrokenSource, FakeSource


class CacheTests(TestCase):
    def test_ttl_recalculates_recency_and_retains_last_snapshot_on_failure(self):
        with TemporaryDirectory() as path:
            now = NOW
            calls = 0
            healthy = True

            def clock():
                return now

            def factory(sources):
                nonlocal calls
                calls += 1
                return SearchService(sources if healthy else [BrokenSource()])

            service = CachedSearch(SqliteSnapshotCache(Path(path) / "cache.sqlite3"), factory, clock)
            sources = [FakeSource([BASE_JOB])]
            request = SearchRequest(keywords=("Python",), age="24h")
            first = service.load(sources, request)
            self.assertEqual(first.snapshot.select(request, now).total, 1)
            now += timedelta(hours=21)
            second = service.load(sources, request)
            self.assertEqual(second.snapshot.select(request, now).total, 0)
            self.assertEqual(second.status, "hit")
            self.assertEqual(calls, 1)
            now += timedelta(hours=3)
            healthy = False
            stale = service.load(sources, request)
            self.assertEqual(stale.status, "stale")
            self.assertEqual(stale.snapshot.jobs, [BASE_JOB])
            self.assertEqual(stale.snapshot.fetched_at, NOW)
            healthy = True
            self.assertEqual(service.load(sources, request).status, "refreshed")
            self.assertEqual(calls, 3)
