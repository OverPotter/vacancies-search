from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from vacancies_search.application.search import SearchService
from vacancies_search.domain.models import Job, SearchRequest
from vacancies_search.infrastructure.catalog import DEFAULT_FREELANCE_SOURCES, select_sources
from vacancies_search.infrastructure.freelance import FreelancehuntSource, FreelanceRuSource
from vacancies_search.infrastructure.guru import GuruSource
from vacancies_search.infrastructure.international_freelance import JobicyFreelanceSource, WeWorkRemotelyFreelanceSource
from vacancies_search.infrastructure.telegram import FreelanceTelegramSource
from vacancies_search.presentation.http_api import create_app


class FreelanceTests(TestCase):
    def test_guru_merges_skill_and_category_lists_and_skips_expired_projects(self):
        def card(id_, closes):
            return f"""<div class="record jobRecord" data-gid="{id_}">
              <input /><div class="jobRecord__meta">Posted <strong>on Dec 12, 2026</strong></div>
              <h2 class="jobRecord__title"><a href="/jobs/build-api/{id_}&amp;SearchUrl=search.aspx?">Build an API</a></h2>
              <div class="jobRecord__budget">Hourly | <strong>$55 - $70</strong> | 10 hrs/wk | 1-3 months</div>
              <div class="record__header__action--full"><p>Send before <strong>{closes}</strong></p></div>
              <p class="jobRecord__desc">Remote integration<br />with webhooks</p>
              <a class="skillsList__skill">Python</a>
            </div>"""

        pages = [
            card(101, "Jan 01, 2099") + card(102, "Jan 01, 2000"),
            '<link rel="next" href="/d/jobs/c/programming-development/pg/2/" />' + card(101, "Jan 01, 2099"),
            card(103, "Jan 01, 2099"),
        ]
        with patch("vacancies_search.infrastructure.guru.open_url", side_effect=[BytesIO(p.encode()) for p in pages]) as get:
            orders = list(GuruSource().fetch(SearchRequest(kind="freelance", keywords=("Python",))))
        self.assertEqual([job.url for job in orders], [
            "https://www.guru.com/jobs/build-api/101", "https://www.guru.com/jobs/build-api/103",
        ])
        self.assertEqual(get.call_args.args[0], "https://www.guru.com/d/jobs/c/programming-development/pg/2/")
        first = orders[0]
        self.assertEqual(first.published_at, datetime(2026, 12, 12, tzinfo=timezone.utc))
        self.assertTrue(first.publication_day_only)
        self.assertEqual((first.payment, first.budget, first.duration), ("hourly", "$55 - $70", "1-3 months"))
        self.assertEqual((first.work_mode, first.tags, first.description), ("remote", ("Python",), "Remote integration with webhooks"))

    def test_jobicy_freelance_uses_explicit_types_and_hourly_pay(self):
        row = {
            "jobTitle": "Python Engineer", "jobDescription": "<p>Use FastAPI</p>",
            "url": "https://jobicy.com/jobs/42-python-engineer", "jobGeo": "Europe",
            "pubDate": "2026-12-13T10:00:00Z",
        }
        payload = {"jobs": [
            {**row, "jobType": ["Contract"], "salaryPeriod": "hourly", "salaryCurrency": "USD",
             "salaryMin": 50, "salaryMax": 65},
            {**row, "jobType": ["Part-Time"], "jobGeo": "Anywhere", "salaryPeriod": "yearly", "salaryMin": 20000},
            {**row, "jobType": ["Full-Time", "Contract"]},
            {**row, "jobType": ["Internship"]},
            {**row, "jobType": ["Contract"], "url": "https://example.test/jobs/43"},
        ]}
        with patch("vacancies_search.infrastructure.job_boards.request_json", return_value=payload) as get:
            contract, part_time = JobicyFreelanceSource().fetch(SearchRequest(kind="freelance", keywords=("Python",)))
        self.assertEqual(parse_qs(urlsplit(get.call_args.args[0]).query)["tag"], ["Python"])
        self.assertEqual((contract.source, contract.engagement, contract.payment), ("jobicy_freelance", "project", "hourly"))
        self.assertEqual((contract.budget, contract.location, contract.description), ("50 USD – 65 USD", "Europe", "Use FastAPI"))
        self.assertEqual(contract.published_at, datetime(2026, 12, 13, 10, tzinfo=timezone.utc))
        self.assertEqual((part_time.engagement, part_time.payment, part_time.location, part_time.budget),
                         ("part-time", "unknown", "", ""))

    def test_wwr_freelance_reads_only_contracts_from_typed_rss(self):
        feed = BytesIO(b"""<rss><channel>
          <item><title>Studio: Implement the backend</title><type>Contract</type>
          <link>https://weworkremotely.com/remote-jobs/studio-backend</link>
          <region>Anywhere in the World</region><skills>Python, FastAPI, and REST APIs</skills>
          <pubDate>Sat, 12 Dec 2026 10:00:00 +0000</pubDate></item>
          <item><title>Studio: Python Staff Engineer</title><type>Full-Time</type>
          <link>https://weworkremotely.com/remote-jobs/studio-python</link></item>
          <item><title>Studio: Python</title><link>https://weworkremotely.com/remote-jobs/python</link></item>
        </channel></rss>""")
        request = SearchRequest(kind="freelance", keywords=("Python",), work_mode="remote", location_terms=("worldwide",), age="3d")
        with patch("vacancies_search.infrastructure.feeds.open_url", return_value=feed):
            result = SearchService([WeWorkRemotelyFreelanceSource()]).search(request, datetime(2026, 12, 13, tzinfo=timezone.utc))
        job, = result.jobs
        self.assertEqual((job.source, job.title, job.company), ("wwr_freelance", "Implement the backend", "Studio"))
        self.assertEqual((job.tags, job.engagement, job.budget), (("Python", "FastAPI", "REST APIs"), "project", ""))

    def test_freelancehunt_reads_budget_and_skips_closed_and_expired_orders(self):
        project = {
            "attributes": {
                "name": "Develop an API", "description": "Use Python and FastAPI",
                "status": {"id": 11}, "budget": {"amount": 400, "currency": "USD"},
                "published_at": "2026-12-10T10:00:00+02:00", "skills": [{"name": "Python"}],
                "is_remote_job": False, "location": None,
            },
            "links": {"self": {"web": "https://freelancehunt.com/project/api/42.html"}},
        }
        open_orders = {"data": [project], "links": {"next": "page two"}}
        closed_orders = {"data": [
            {**project, "attributes": {**project["attributes"], "status": {"id": 12}}},
            {**project, "attributes": {**project["attributes"], "expired_at": "2000-01-01T00:00:00Z"}},
        ]}
        with patch("vacancies_search.infrastructure.freelance.request_json", side_effect=[open_orders, closed_orders]) as get:
            order, = FreelancehuntSource().fetch(SearchRequest(kind="freelance"))
        self.assertEqual(order.budget, "400 USD")
        self.assertEqual(order.published_at, datetime(2026, 12, 10, 8, tzinfo=timezone.utc))
        self.assertEqual((order.engagement, order.payment, order.work_mode, order.duration), ("project", "unknown", "unknown", ""))
        self.assertEqual(parse_qs(urlsplit(get.call_args.args[0]).query)["page[number]"], ["2"])

    def test_freelance_ru_reads_card_budget_duration_and_continues_pages(self):
        card = b"""<article class="task-card">
          <a class="task-card__title-link" href="/task/view/42">Python tool</a>
          <p class="task-card__desc">Write <b>Python</b><br />code</p>
          <span class="task-chip">FastAPI</span><span class="task-chip">+2</span>
          <span class="task-card__foot-item" title="13.12.2026 10:30"><i></i>Today</span>
          <div class="task-card__budget"><span>35000 RUB</span> <span>/ &#1079;&#1072;&#1082;&#1072;&#1079;</span></div>
          <div class="task-card__meta-rows"><span>&#1057;&#1088;&#1086;&#1082;: 14 days</span></div>
        </article>"""
        first = card + b'<a href="/task?page=2&amp;q=Python" data-page="1">Next</a>'
        second = card.replace(b"/42", b"/43")
        with patch("vacancies_search.infrastructure.freelance.open_url", side_effect=[BytesIO(first), BytesIO(second)]):
            orders = list(FreelanceRuSource().fetch(SearchRequest(kind="freelance", keywords=("Python",))))
        self.assertEqual([item.url.rsplit("/", 1)[-1] for item in orders], ["42", "43"])
        self.assertEqual((orders[0].description, orders[0].tags), ("Write Python code", ("FastAPI",)))
        self.assertEqual((orders[0].payment, orders[0].budget, orders[0].duration), ("fixed", "35000 RUB / заказ", "14 days"))

    def test_telegram_deduplicates_reposts_and_ignores_full_time_and_service_offers(self):
        def post(id_, date, body):
            return (f'<div class="tgme_widget_message" data-post="itfreelancers/{id_}">'
                    f'<div class="tgme_widget_message_text">{body}</div>'
                    f'<time class="time" datetime="{date}"></time></div>')

        contract = ("Python automation<br>Part-time, 10–15 hours per week. We need Python implementation of "
                    "the customer reporting pipeline with automated regression tests and API integration."
                    "<br>Hourly rate: 30 USD<br>Contact: @hiring_name")
        html = "".join((
            post(1, "2026-12-12T10:00:00Z", contract),
            post(2, "2026-12-13T10:00:00Z", contract),
            post(3, "2026-12-13T10:00:00Z", "Python Developer<br>Full-time<br>Contact: @hiring_name"),
            post(4, "2026-12-13T10:00:00Z", "Ищу подработку Python<br>Почасовая оплата<br>Контакт: @worker_name"),
        ))
        source = FreelanceTelegramSource("itfreelancers")
        request = SearchRequest(kind="freelance", keywords=("Python",), engagement="part-time", payment="hourly")
        with patch("vacancies_search.infrastructure.telegram.open_url", return_value=BytesIO(html.encode())):
            result = SearchService([source]).search(request, datetime(2026, 12, 13, 12, tzinfo=timezone.utc))
        order, = result.jobs
        self.assertEqual(order.url, "https://t.me/itfreelancers/2")
        self.assertEqual(order.budget, "30 USD")
        self.assertEqual(result.aliases[order.key], ("https://t.me/itfreelancers/1",))

    def test_api_uses_separate_catalog_filter_cache_and_report(self):
        now = datetime.now(timezone.utc)
        source = replace(Job("demo", "Full-time Python role", "Example", "https://example.test/vacancy"),
                         published_at=now - timedelta(hours=1))
        project = Job("freelancehunt", "Implement an integration", "Customer", "https://example.test/project",
                      description="Use Python for the integration.", published_at=source.published_at,
                      engagement="project", payment="fixed", budget="400 USD", duration="14 days")
        names_seen = []

        class Fixture:
            name = "fixture"

            def fetch(self, request):
                return [project] if request.kind == "freelance" else [source]

        def factory(sources):
            names_seen.append(tuple(item.name for item in sources))
            return SearchService([Fixture()])

        with TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "cache.sqlite3", service_factory=factory)
            with TestClient(app) as client:
                root = "/api/search?keyword=Python"
                jobs = client.get(root).raise_for_status().json()["jobs"]
                self.assertEqual(jobs[0]["url"], source.url)
                query = "&kind=freelance&engagement=project&payment=fixed&age=3d"
                data = client.get(root + query).raise_for_status().json()
                self.assertEqual(data["total"], 1)
                self.assertEqual(data["jobs"][0]["budget"], "400 USD")
                self.assertEqual(names_seen[-1], DEFAULT_FREELANCE_SOURCES)
                self.assertNotIn("freelancehunt", names_seen[0])
                self.assertEqual(client.get(root + query.replace("fixed", "hourly")).json()["total"], 0)
                self.assertEqual(len(names_seen), 2)
                report = client.get("/api/report.md?keyword=Python" + query).raise_for_status().text
                self.assertIn("Отчёт по фрилансу", report)
                self.assertIn("400 USD", report)
                self.assertEqual(client.get(root + "&kind=freelance&source=hh").status_code, 400)
                self.assertEqual(client.get(root + "&source=freelancehunt").status_code, 400)

    def test_application_marks_survive_search_and_use_the_listing_source_kind(self):
        project = Job("guru", "Python integration", "Customer", "https://www.guru.com/jobs/python-integration/42")
        vacancy = Job("hh", "Python developer", "Company", "https://hh.ru/vacancy/42")

        class Fixture:
            name = "fixture"

            def fetch(self, request):
                return [project] if request.kind == "freelance" else [vacancy]

        with TemporaryDirectory() as directory:
            path = Path(directory) / "cache.sqlite3"
            factory = lambda _: SearchService([Fixture()])
            with TestClient(create_app(path, service_factory=factory)) as client:
                root = "/api/search?keyword=Python&kind=freelance"
                self.assertEqual(client.get(root).raise_for_status().json()["applied_total"], 0)
                journal = "/api/applications"
                order = {"url": project.url, "title": project.title, "source": project.source}
                self.assertEqual(client.put(journal, json={**order, "channel": "hh"}).status_code, 422)
                entry = client.put(journal, json={**order, "channel": "site"}).raise_for_status().json()
                duplicate = client.put(journal, json={
                    **order, "url": project.url + "?utm_source=feed", "channel": "site",
                }).raise_for_status().json()
                self.assertEqual(entry, duplicate)
                other = client.put(journal, json={
                    "url": vacancy.url, "title": vacancy.title, "source": vacancy.source, "channel": "hh",
                }).raise_for_status().json()
                self.assertEqual((entry["kind"], other["kind"]), ("freelance", "vacancies"))
                cached = client.get(root).raise_for_status().json()
                self.assertEqual((cached["cache_status"], cached["applied_total"]), ("hit", 1))
            with TestClient(create_app(path, service_factory=factory)) as client:
                self.assertEqual(client.get(journal).raise_for_status().json(), [other, entry])
                self.assertEqual(client.delete(f"{journal}/{entry['id']}").status_code, 204)
                self.assertEqual(client.get(root).raise_for_status().json()["applied_total"], 0)
                self.assertEqual(client.get(journal).raise_for_status().json(), [other])

    def test_catalog_lists_all_freelance_sources(self):
        self.assertEqual([source.name for source in select_sources([], kind="freelance")], list(DEFAULT_FREELANCE_SOURCES))
