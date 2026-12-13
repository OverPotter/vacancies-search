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
from vacancies_search.infrastructure.telegram import FreelanceTelegramSource
from vacancies_search.presentation.http_api import create_app


class FreelanceTests(TestCase):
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

    def test_catalog_lists_all_freelance_sources(self):
        self.assertEqual([source.name for source in select_sources([], kind="freelance")], list(DEFAULT_FREELANCE_SOURCES))
