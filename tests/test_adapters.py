from datetime import datetime, timezone
from io import BytesIO
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from vacancies_search.domain.models import SearchRequest
from vacancies_search.infrastructure.ats import GreenhouseSource
from vacancies_search.infrastructure.catalog import select_sources
from vacancies_search.infrastructure.feeds import RssSource
from vacancies_search.infrastructure.hh_auth import _request_token, hh_headers
from vacancies_search.infrastructure.international import DevITJobsSource, WorkingNomadsSource
from vacancies_search.infrastructure.job_boards import HhSource, HimalayasSource, TrudVsemSource
from vacancies_search.infrastructure.normalization import parse_datetime
from vacancies_search.infrastructure.telegram import TelegramSource


class AdapterTests(TestCase):
    def test_timestamp_formats(self):
        expected = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
        for value in ("2026-12-04T13:00:00+03:00", "Fri, 04 Dec 2026 10:00:00 GMT",
                      expected.timestamp(), str(int(expected.timestamp()) * 1000)):
            with self.subTest(value=value):
                self.assertEqual(parse_datetime(value), expected)
        self.assertIsNone(parse_datetime("unknown"))
        self.assertIsNone(parse_datetime(10**300))

    def test_atom_published_and_updated_have_different_meanings(self):
        payload = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <title>Python Engineer</title><link rel="self" href="/feed"/>
          <link rel="alternate" href="/jobs/123"/><summary>Python work</summary>
          <published>2026-12-01T10:00:00Z</published><updated>2026-12-04T12:00:00Z</updated>
          </entry></feed>"""
        with patch("vacancies_search.infrastructure.feeds.open_url", return_value=BytesIO(payload)):
            job, = RssSource("demo", "https://example.test/rss").fetch(SearchRequest())
        self.assertEqual(job.url, "https://example.test/jobs/123")
        self.assertLess(job.published_at, job.updated_at)

    def test_himalayas_pub_date_is_update_time(self):
        payload = {"jobs": [{"title": "Python Engineer", "guid": "https://example.test/job", "pubDate": 1796385600}]}
        with patch("vacancies_search.infrastructure.job_boards.request_json", return_value=payload):
            job, = HimalayasSource().fetch(SearchRequest(keywords=("Python",)))
        self.assertIsNone(job.published_at)
        self.assertIsNotNone(job.updated_at)

    def test_hh_passes_app_token_in_header_and_reads_vacancies(self):
        agent = "vacancies-search/0.2 (developer@example.com)"
        payload = b'{"items":[{"name":"Python Developer","alternate_url":"https://hh.ru/vacancy/123"}]}'
        with patch.dict(environ, {"HH_ACCESS_TOKEN": "test-token", "HH_USER_AGENT": agent}):
            with patch("vacancies_search.infrastructure.http.urllib.request.urlopen", return_value=BytesIO(payload)) as open_request:
                job, = HhSource().fetch(SearchRequest(keywords=("Python",)))
        http_request = open_request.call_args.args[0]
        self.assertEqual(http_request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(http_request.unredirected_hdrs["Authorization"], "Bearer test-token")
        self.assertEqual(http_request.get_header("Hh-user-agent"), agent)
        self.assertNotIn("test-token", http_request.full_url)
        self.assertEqual(job.url, "https://hh.ru/vacancy/123")

    def test_hh_explains_forbidden_response_without_token(self):
        error = HTTPError("https://api.hh.ru/vacancies", 403, "Forbidden", {}, BytesIO(b"{}"))
        with patch.dict(environ, {"HH_ACCESS_TOKEN": "", "HH_CLIENT_ID": "", "HH_CLIENT_SECRET": ""}):
            with patch("vacancies_search.infrastructure.http.urllib.request.urlopen", side_effect=error) as open_request:
                with self.assertRaisesRegex(RuntimeError, r"HTTP 403.*Укажите OAuth-токен приложения в HH_ACCESS_TOKEN"):
                    list(HhSource().fetch(SearchRequest(keywords=("Python",))))
        self.assertIsNone(open_request.call_args.args[0].get_header("Authorization"))

    def test_hh_oauth_client_credentials_and_paginated_areas(self):
        payloads = [
            BytesIO(b'{"access_token":"fake-access-token"}'),
            BytesIO(b'{"pages":2,"items":[{"name":"Python A","alternate_url":"https://hh.ru/vacancy/1"}]}'),
            BytesIO(b'{"pages":2,"items":[{"name":"Python B","alternate_url":"https://hh.ru/vacancy/2"}]}'),
        ]
        settings = {"HH_ACCESS_TOKEN": "", "HH_CLIENT_ID": "sample-client", "HH_CLIENT_SECRET": "fake-secret"}
        with patch.dict(environ, settings), patch(
            "vacancies_search.infrastructure.http.urllib.request.urlopen", side_effect=payloads,
        ) as request:
            jobs = list(HhSource().fetch(SearchRequest(keywords=("Python",), hh_areas=("113", "16"))))
        token, first, second = [call.args[0] for call in request.call_args_list]
        self.assertEqual(token.full_url, "https://api.hh.ru/token")
        self.assertEqual(parse_qs(token.data.decode())["grant_type"], ["client_credentials"])
        self.assertEqual(first.get_header("Authorization"), "Bearer fake-access-token")
        self.assertEqual(parse_qs(urlsplit(first.full_url).query)["area"], ["113", "16"])
        self.assertEqual(parse_qs(urlsplit(second.full_url).query)["page"], ["1"])
        self.assertEqual([job.title for job in jobs], ["Python A", "Python B"])

    def test_hh_reads_area_country_and_all_explicit_work_formats(self):
        vacancy = {
            "name": "Python Developer", "alternate_url": "https://hh.ru/vacancy/1",
            "area": {"id": "9001", "name": "Курган"},
            "work_format": [{"id": "REMOTE"}, {"id": "ON_SITE"}],
        }
        with patch.dict(environ, {"HH_ACCESS_TOKEN": "fake-token"}), patch(
            "vacancies_search.infrastructure.job_boards.request_json", return_value={"items": [vacancy]},
        ), patch("vacancies_search.infrastructure.job_boards._hh_russian_areas", return_value={"9001"}):
            job, = HhSource().fetch(SearchRequest())
        self.assertEqual(job.work_modes, ("remote", "office"))
        self.assertEqual(job.country_code, "RU")

    def test_hh_reuses_persisted_app_token_after_process_cache_is_cleared(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "hh-app-token.json"
            settings = {"HH_ACCESS_TOKEN": "", "HH_CLIENT_ID": "persistent-client",
                        "HH_CLIENT_SECRET": "fake-secret", "HH_TOKEN_FILE": str(path)}
            with patch.dict(environ, settings), patch(
                "vacancies_search.infrastructure.hh_auth.request_json", return_value={"access_token": "saved-token"},
            ) as request:
                self.assertEqual(hh_headers()["Authorization"], "Bearer saved-token")
                _request_token.cache_clear()
                self.assertEqual(hh_headers()["Authorization"], "Bearer saved-token")
                request.assert_called_once()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_russian_calendar_date_is_labelled_day_only(self):
        payload = {"results": {"vacancies": [{"vacancy": {
            "job-name": "Python-разработчик", "vac_url": "https://example.test/job",
            "creation-date": "2026-12-04", "date_modify": "2026-12-04T10:00:00+03:00",
            "requirements": None, "duty": "Поддержка API", "company": {"name": "Example"},
        }}]}}
        with patch("vacancies_search.infrastructure.job_boards.request_json", return_value=payload):
            job, = TrudVsemSource().fetch(SearchRequest(keywords=("Python",)))
        self.assertEqual(job.company, "Example")
        self.assertEqual(job.published_at, datetime(2026, 12, 3, 21, tzinfo=timezone.utc))
        self.assertTrue(job.publication_day_only)
        self.assertEqual(job.description, "Поддержка API")

    def test_greenhouse_missing_publication_stays_unknown(self):
        payload = {"jobs": [{"title": "Python Engineer", "absolute_url": "https://example.test/job",
                             "updated_at": "2026-12-04T12:00:00Z"}]}
        with patch("vacancies_search.infrastructure.ats.request_json", return_value=payload):
            job, = GreenhouseSource("example").fetch(SearchRequest())
        self.assertIsNone(job.published_at)
        self.assertIsNotNone(job.updated_at)

    def test_source_names_and_board_validation(self):
        self.assertEqual([source.name for source in select_sources(["habr", "ashby:linear"])], ["habr", "ashby:linear"])
        with self.assertRaises(ValueError):
            select_sources(["greenhouse:../other"])

    def test_working_nomads_keeps_publication_and_remote_restriction(self):
        rows = [{"title": "Backend Developer", "company_name": "Example",
                 "url": "https://www.workingnomads.com/job/go/42/", "location": "CET ± 3 hours",
                 "description": "<p>Build APIs</p>", "tags": "api, python",
                 "pub_date": "2026-12-04T05:00:00-05:00"}]
        with patch("vacancies_search.infrastructure.international.request_json", return_value=rows):
            job, = WorkingNomadsSource().fetch(SearchRequest(keywords=("Python",)))
        self.assertEqual((job.company, job.work_mode, job.location), ("Example", "remote", "CET ± 3 hours"))
        self.assertEqual(job.published_at, datetime(2026, 12, 4, 10, tzinfo=timezone.utc))

    def test_devitjobs_keeps_rss_description_and_falls_back_when_optional_metadata_fails(self):
        payload = b"""<rss><channel><item><title>Python Engineer @ Acme [100k]</title>
          <link>https://devitjobs.com/jobs/acme-python?utm_source=our_rss_feed</link>
          <pubDate>Fri, 04 Dec 2026 10:00:00 GMT</pubDate>
          <description><![CDATA[<p>English B2 required</p>]]></description></item></channel></rss>"""
        rows = [{"jobUrl": "acme-python", "actualCity": "Toronto", "stateCategory": "Canada",
                 "workplace": "hybrid", "technologies": ["Python", "Docker"],
                 "activeFrom": "2026-12-09T10:00:00Z"}]
        source = DevITJobsSource("devitjobs_na", "https://devitjobs.com")
        with patch("vacancies_search.infrastructure.feeds.open_url", side_effect=lambda _: BytesIO(payload)), patch(
            "vacancies_search.infrastructure.international.request_json", side_effect=[rows, TimeoutError()],
        ):
            job, = source.fetch(SearchRequest(keywords=("Python",)))
            fallback, = source.fetch(SearchRequest(keywords=("Python",)))
        self.assertEqual((job.title, job.company, job.location), ("Python Engineer", "Acme", "Toronto, Canada"))
        self.assertEqual((job.work_mode, job.description, job.tags), ("hybrid", "English B2 required", ("Python", "Docker")))
        self.assertEqual(job.published_at, datetime(2026, 12, 4, 10, tzinfo=timezone.utc))
        self.assertEqual((fallback.title, fallback.company, fallback.work_mode), ("Python Engineer", "Acme", "unknown"))

    def test_international_telegram_channels_keep_original_listing_links(self):
        cases = (
            ("remote_python_jobs", "Company name: Acme<br>Title: Python Developer<br>Job description: Build APIs<br>"
             "Location: Worldwide<br>Remote: Yes<br><a href='https://example.test/1'>👉 ( Job Description &amp; Apply ) 👈</a>",
             "Worldwide", "https://example.test/1"),
            ("dev_jobs_remote", "💼 Python Developer<br>🏢 Acme<br>🛠 Python<br>"
             "📌 <a href='https://example.test/1?utm_source=a&amp;amp;utm_medium=b'>Apply for Position</a>",
             "", "https://example.test/1?utm_source=a&utm_medium=b"),
        )
        for channel, formatted, location, apply in cases:
            with self.subTest(channel=channel):
                payload = f'<div class="tgme_widget_message" data-post="{channel}/1"><div class="tgme_widget_message_text">{formatted}</div></div>'
                source, = select_sources([f"telegram:{channel}"])
                with patch("vacancies_search.infrastructure.telegram.open_url", return_value=BytesIO(payload.encode())):
                    job, = source.fetch(SearchRequest())
                self.assertEqual((job.title, job.company, job.location), ("Python Developer", "Acme", location))
                self.assertEqual((job.work_mode, job.apply_url), ("remote", apply))

    def test_telegram_public_page_is_normalized(self):
        payload = '''<div class="tgme_widget_message_wrap"><div class="tgme_widget_message text_not_supported_wrap" data-post="python/123"><div class="tgme_widget_message_text js-message_text"><b>Python Developer</b><br>Формат работы: удалённо<br>Remote Python role</div><span class="tgme_widget_message_meta"><a class="tgme_widget_message_date" href="https://t.me/python/123"><time class="time" datetime="2026-12-04T10:00:00+00:00">10:00</time></a></span></div></div>'''.encode()
        with patch("vacancies_search.infrastructure.telegram.open_url", return_value=BytesIO(payload)):
            job, = TelegramSource("https://t.me/python").fetch(SearchRequest(keywords=("Python",)))
        self.assertEqual(job.source, "telegram:python")
        self.assertEqual(job.url, "https://t.me/python/123")
        self.assertEqual(job.published_at, datetime(2026, 12, 4, 10, tzinfo=timezone.utc))

    def test_jobs404_preserves_company_location_and_explicit_apply_link(self):
        payload = """<div class="tgme_widget_message" data-post="jobs404/200">
          <div class="tgme_widget_message_text">Python Developer в Example<br/>Удалённо, Европа<br/>
          Требования: Python<br/>Откликнуться <a href="https://example.test/jobs/200">тут</a><br/>
          <a href="https://t.me/jobs404">Новости канала</a></div>
          <time class="time" datetime="2026-12-09T10:00:00Z">10:00</time></div>""".encode()
        source = next(source for source in select_sources([]) if source.name == "telegram:jobs404")
        with patch("vacancies_search.infrastructure.telegram.open_url", return_value=BytesIO(payload)):
            job, = source.fetch(SearchRequest(keywords=("Python",)))
        self.assertEqual((job.title, job.company, job.location, job.work_mode),
                         ("Python Developer", "Example", "Удалённо, Европа", "remote"))
        self.assertEqual(job.url, "https://t.me/jobs404/200")
        self.assertEqual(job.apply_url, "https://example.test/jobs/200")
