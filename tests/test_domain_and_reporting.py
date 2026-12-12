import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from vacancies_search.application.search import SearchService
from vacancies_search.domain.models import Job, SearchRequest
from vacancies_search.domain.policies import belarus_status, detect_work_mode, english_status
from vacancies_search.reporting.markdown import render_markdown


NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
BASE_JOB = Job(
    "example", "Python Developer", "Example", "https://example.test/1",
    description="English B2 required. Work from Belarus.",
    location="Worldwide", work_mode="remote", published_at=NOW - timedelta(hours=4),
)


class FakeSource:
    name = "example"

    def __init__(self, jobs):
        self.jobs = jobs

    def fetch(self, request):
        return self.jobs


class BrokenSource:
    name = "broken"

    def fetch(self, request):
        raise TimeoutError("источник не ответил")


class SearchTests(unittest.TestCase):
    def search(self, jobs, **filters):
        return SearchService([FakeSource(jobs)]).search(SearchRequest(**filters), now=NOW)

    def test_exact_time_boundaries_and_disjoint_buckets(self):
        ages = [
            timedelta(hours=24),
            timedelta(hours=24, seconds=1),
            timedelta(days=3),
            timedelta(days=3, seconds=1),
            timedelta(days=7),
            timedelta(days=7, seconds=1),
        ]
        jobs = [
            replace(BASE_JOB, url=f"https://example.test/{n}", published_at=NOW - age)
            for n, age in enumerate(ages)
        ]
        self.assertEqual([len(bucket) for bucket in self.search(jobs).buckets.values()], [1, 2, 2, 1, 0])
        for age, expected in (("24h", 1), ("3d", 3), ("7d", 5), ("all", 6)):
            with self.subTest(age=age):
                self.assertEqual(self.search(jobs, age=age).total, expected)

    def test_missing_and_future_dates_never_appear_as_fresh(self):
        jobs = [
            replace(BASE_JOB, published_at=None, updated_at=NOW),
            replace(BASE_JOB, url="https://example.test/2", published_at=NOW + timedelta(hours=1)),
        ]
        self.assertEqual(len(self.search(jobs).buckets["unknown"]), 2)
        self.assertEqual(self.search(jobs, age="7d").jobs, [])

    def test_filter_combination(self):
        request = {"keywords": ("python",), "english": "required", "belarus": "yes", "work_mode": "remote"}
        false_match = replace(BASE_JOB, description="English is not required.", url="https://example.test/2")
        self.assertEqual(self.search([false_match, BASE_JOB], **request).jobs, [BASE_JOB])

    def test_location_is_optional_and_generic(self):
        europe = replace(BASE_JOB, url="https://example.test/europe", location="Europe")
        missing = replace(BASE_JOB, url="https://example.test/missing", location="")
        self.assertEqual(self.search([europe, missing]).total, 2)
        self.assertEqual(self.search([europe, missing], location_terms=("Europe",)).jobs, [europe])
        self.assertEqual(self.search([europe, missing], location_status="unknown").jobs, [missing])

    def test_remote_location_does_not_count_as_geography(self):
        remote_label = replace(BASE_JOB, url="https://example.test/remote", location="Remote")
        self.assertEqual(self.search([remote_label], location_status="unknown").jobs, [remote_label])

    def test_short_language_names_match_words(self):
        jobs = [
            replace(BASE_JOB, title="Golang Developer"),
            replace(BASE_JOB, title="Developer (Go)", url="https://example.test/2"),
        ]
        self.assertEqual([job.title for job in self.search(jobs, keywords=("Go",)).jobs], ["Developer (Go)"])

    def test_optional_english_and_missing_information(self):
        self.assertEqual(english_status("Work with an international team."), "unknown")
        self.assertEqual(english_status("Английский B2 будет плюсом."), "not-required")
        self.assertEqual(english_status("English is not required."), "not-required")
        self.assertEqual(english_status("Optional certification. Fluent English."), "required")

    def test_location_rules_respect_exclusions(self):
        self.assertEqual(belarus_status(replace(BASE_JOB, location="", description="A global product.")), "unknown")
        self.assertEqual(belarus_status(replace(BASE_JOB, description="Worldwide except Belarus.")), "no")
        self.assertEqual(belarus_status(replace(BASE_JOB, location="EU", description="EU only.")), "no")
        self.assertEqual(belarus_status(replace(BASE_JOB, location="Минск", description="")), "yes")

    def test_hybrid_takes_precedence_over_a_remote_mention(self):
        self.assertEqual(detect_work_mode("Hybrid, three days remote"), "hybrid")

    def test_russian_vacancies_allow_only_remote_and_unspecified_format(self):
        unknown = replace(BASE_JOB, location="Москва", work_mode="unknown")
        remote = replace(BASE_JOB, location="Казань", url="https://example.test/remote")
        office = replace(BASE_JOB, location="Курган", country_code="RU", work_mode="office", url="https://example.test/office")
        mixed = replace(BASE_JOB, location="Россия", work_modes=("remote", "hybrid"), url="https://example.test/mixed")
        belarus = replace(BASE_JOB, location="Минск", work_mode="office", url="https://example.test/belarus")
        jobs = [unknown, remote, office, mixed, belarus]
        self.assertEqual(self.search(jobs).jobs, [unknown, remote, belarus])
        self.assertEqual(self.search(jobs, work_mode="remote").jobs, [remote])

    def test_hh_russia_search_excludes_office_even_if_listing_has_foreign_location(self):
        office = replace(BASE_JOB, source="hh", location="Индия", work_mode="office")
        self.assertEqual(self.search([office], hh_areas=("113",)).jobs, [])
        self.assertEqual(self.search([office], hh_areas=("113", "16")).jobs, [office])

    def test_canonical_url_deduplication_preserves_listing_id(self):
        jobs = [
            replace(BASE_JOB, url="https://example.test/job?gh_jid=1&utm_source=feed"),
            replace(BASE_JOB, url="https://EXAMPLE.test/job/?gh_jid=1#apply"),
            replace(BASE_JOB, url="https://example.test/job?gh_jid=2"),
            replace(BASE_JOB, url="https://[invalid"),
            replace(BASE_JOB, url="file:///not-a-vacancy"),
        ]
        self.assertEqual(self.search(jobs).total, 2)

    def test_cross_source_repost_counts_once_before_limit_but_matches_each_source(self):
        original = replace(BASE_JOB, location="Berlin, Germany")
        repost = replace(
            original, source="mirror", title="PYTHON–Developer", company=" example ",
            location="Germany (Berlin)", url="https://mirror.test/python", published_at=NOW - timedelta(hours=2),
        )
        another = replace(original, title="Data Engineer", url="https://example.test/2")
        result = self.search([original, repost, another], limit=2)
        self.assertEqual(result.total, 2)
        self.assertEqual(result.jobs, [repost, another])
        self.assertTrue(result.is_listed_in(repost, {original.key}))
        result = self.search([original, repost], source_filter="example")
        self.assertEqual(result.jobs, [original])
        self.assertTrue(result.is_listed_in(original, {repost.key}))

    def test_similar_titles_keep_separate_companies_locations_and_formats(self):
        original = replace(BASE_JOB, location="Berlin")
        variations = (
            {"company": "Another"}, {"location": "Paris"}, {"work_mode": "hybrid"},
            {"location": ""}, {"work_mode": "unknown"}, {"company": ""},
        )
        jobs = [replace(original, source="mirror", url=f"https://mirror.test/{n}", **attrs)
                for n, attrs in enumerate(variations)]
        self.assertEqual(self.search([original, *jobs]).total, len(jobs) + 1)

    def test_repeated_title_with_multiple_openings_in_one_source_is_ambiguous(self):
        original = replace(BASE_JOB, location="Berlin")
        separate_opening = replace(original, url="https://example.test/2")
        repost = replace(original, source="mirror", url="https://mirror.test/3")
        self.assertEqual(self.search([original, separate_opening, repost]).total, 3)

    def test_repost_links_to_original_despite_different_metadata(self):
        for original_url, apply_url in (
            ("https://example.test/job/42", "https://example.test/job/42?utm_source=feed"),
            ("https://www.workingnomads.com/job/go/42/", "https://workingnomads.com/jobs/python-company-42"),
            ("https://job-boards.greenhouse.io/acme/jobs/42", "https://boards.greenhouse.io/acme/jobs/42"),
        ):
            with self.subTest(original_url=original_url):
                original = replace(BASE_JOB, url=original_url)
                repost = replace(BASE_JOB, source="telegram:example", title="Senior Engineer", company="", location="",
                                 url="https://t.me/example/1", apply_url=apply_url)
                result = self.search([original, repost])
                self.assertEqual(result.jobs, [original])
                self.assertTrue(result.is_listed_in(original, {repost.key}))

    def test_failure_does_not_hide_other_sources(self):
        result = SearchService([BrokenSource(), FakeSource([BASE_JOB])]).search(SearchRequest(), NOW)
        self.assertEqual(result.jobs, [BASE_JOB])
        self.assertEqual(result.sources_succeeded, ("example",))
        self.assertIn("broken", result.source_errors)

    def test_markdown_sections_links_and_preview(self):
        job = replace(BASE_JOB, title="[Python] Developer", description="Python " + "extended text " * 70)
        request = SearchRequest(keywords=("Python",), age="3d", limit=1)
        result = SearchService([FakeSource([job])]).search(request, NOW)
        report = render_markdown(request, result)
        self.assertIn("## Последние 24 часа (1)", report)
        self.assertIn("## От 24 часов до 3 дней (0)", report)
        self.assertNotIn("## От 3 до 7 дней", report)
        self.assertIn("Developer](https://example.test/1)", report)
        self.assertIn("…", report)
        self.assertNotIn(job.description.strip(), report)
