from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from vacancies_search.application.search import SearchService
from vacancies_search.presentation.http_api import create_app
from test_domain_and_reporting import BASE_JOB, BrokenSource, FakeSource


ROOT = Path(__file__).resolve().parents[1]
DEMO = replace(BASE_JOB, company="Acme", location="Warsaw (Poland)", tags=("Django",))


class EntryPointTests(TestCase):
    def setUp(self):
        def factory(sources):
            if sources[0].name == "hh":
                return SearchService([BrokenSource()])
            self.fetches += 1
            return SearchService([FakeSource([DEMO, replace(BASE_JOB, url="https://example.test/2", location="Remote")])])

        self.fetches = 0
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "cache.sqlite3"
        self.factory = factory
        self.client = TestClient(create_app(self.path, service_factory=factory))
        self.addCleanup(self.client.close)

    def test_checkout_cli_exposes_source_catalog(self):
        completed = subprocess.run(
            [sys.executable, "vacancies_search.py", "sources"],
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
        self.assertIn("habr", completed.stdout)
        self.assertIn("greenhouse:BOARD", completed.stdout)

    def test_legacy_json_and_markdown(self):
        payload = self.client.get("/search?q=Python&source=habr").json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["jobs"][0]["title"], "Python Developer")
        report = self.client.get("/report.md?keyword=Python&source=habr")
        self.assertTrue(report.headers["content-type"].startswith("text/markdown"))
        self.assertIn(BASE_JOB.url, report.text)
        self.assertEqual(self.fetches, 1)

    def test_api_accepts_public_telegram_source(self):
        response = self.client.get("/api/search?keyword=Python&source=telegram:job_python")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["sources_succeeded"], ["example"])

    def test_dashboard_filters_pages_and_shares_cache_with_report(self):
        base = "/api/search?keyword=Python&source=habr"
        self.assertEqual(self.client.get(base).json()["total"], 2)
        filtered = self.client.get(base + "&location=Poland&location=Germany&company=acme&tag=django").json()
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["jobs"][0]["company"], "Acme")
        self.assertEqual(filtered["jobs"][0]["geography"], "Warsaw, Poland")
        unknown = self.client.get(base + "&location=unknown&work_mode=remote").json()
        self.assertEqual(unknown["total"], 1)
        self.assertEqual(unknown["jobs"][0]["geography"], "")
        self.assertEqual(self.client.get(base + "&limit=1&page=2").json()["jobs"][0]["url"], "https://example.test/2")
        report = self.client.get("/api/report.md?keyword=Python&source=habr&company=acme&tag=Django")
        self.assertIn(DEMO.url, report.text)
        self.assertNotIn("https://example.test/2", report.text)
        self.assertEqual(self.fetches, 1)

    def test_cache_survives_app_restart_and_force_refreshes(self):
        base = "?keyword=Python&source=habr"
        self.assertEqual(self.client.get("/api/search" + base).json()["cache_status"], "refreshed")
        with TestClient(create_app(self.path, service_factory=self.factory)) as second:
            self.assertEqual(second.get("/api/search" + base).json()["cache_status"], "hit")
            self.assertEqual(second.post("/api/refresh" + base).json()["cache_status"], "refreshed")
            self.assertEqual(second.get("/api/search" + base).json()["cache_status"], "hit")
        self.assertEqual(self.fetches, 2)

    def test_dashboard_parameters_are_documented(self):
        parameters = self.client.get("/openapi.json").json()["paths"]["/api/search"]["get"]["parameters"]
        self.assertIn("location", [parameter["name"] for parameter in parameters])

    def test_application_journal_counts_one_vacancy_across_channels_and_pages(self):
        body = {
            "url": DEMO.url + "?utm_source=feed",
            "title": DEMO.title,
            "company": DEMO.company,
            "source": DEMO.source,
            "channel": "email",
        }
        email = self.client.put("/api/applications", json=body)
        self.assertEqual(email.status_code, 200)
        duplicate = self.client.put("/api/applications", json={**body, "url": DEMO.url})
        self.assertEqual(duplicate.json(), email.json())
        telegram = self.client.put("/api/applications", json={**body, "channel": "telegram"})
        self.assertEqual(telegram.status_code, 200)
        self.assertNotEqual(email.json()["id"], telegram.json()["id"])

        with TestClient(create_app(self.path, service_factory=self.factory)) as second:
            self.assertEqual(len(second.get("/api/applications").json()), 2)
            url = "/api/search?keyword=Python&source=habr&limit=1&page=2"
            payload = second.get(url).json()
            self.assertEqual(payload["total"], 2)
            self.assertEqual(payload["applied_total"], 1)
            self.assertNotEqual(payload["jobs"][0]["key"], email.json()["vacancy_key"])
            self.assertEqual(second.delete(f"/api/applications/{email.json()['id']}").status_code, 204)
            self.assertEqual(second.get(url).json()["applied_total"], 1)
            self.assertEqual(second.delete(f"/api/applications/{telegram.json()['id']}").status_code, 204)
            self.assertEqual(second.get(url).json()["applied_total"], 0)

    def test_application_journal_rejects_invalid_channel_and_url(self):
        body = {"url": DEMO.url, "title": DEMO.title, "channel": "email"}
        self.assertEqual(self.client.put("/api/applications", json={**body, "channel": "fax"}).status_code, 422)
        self.assertEqual(
            self.client.put("/api/applications", json={**body, "url": "javascript:alert(1)"}).status_code,
            422,
        )
        self.assertEqual(self.client.get("/api/applications").json(), [])

    def test_confirmed_hh_cli_preserves_dashboard_vacancy_key(self):
        from vacancies_search.presentation.cli import main

        url = "https://hh.ru/vacancy/123?tech_source=api"
        vacancy = replace(BASE_JOB, source="hh", url=url)
        with patch("vacancies_search.presentation.hh_browser.send_application", return_value=(vacancy, True)), patch(
            "vacancies_search.presentation.cli.urlopen",
        ) as send:
            send.return_value.__enter__.return_value.status = 200
            self.assertEqual(main(["apply", url, "--send", "--dashboard", "http://127.0.0.1:32780"]), 0)
        request = send.call_args.args[0]
        self.assertEqual(request.method, "PUT")
        self.assertEqual(request.full_url, "http://127.0.0.1:32780/api/applications")
        response = self.client.put("/api/applications", json=json.loads(request.data)).raise_for_status().json()
        self.assertEqual(response["vacancy_key"], vacancy.key)
        self.assertEqual((response["channel"], response["automatic"]), ("hh", True))
        manual = self.client.put("/api/applications", json={**json.loads(request.data), "automatic": False})
        self.assertEqual(manual.json(), response)

    def test_invalid_queries_and_total_failure(self):
        for query in ("age=year", "limit=-1", "source=nonexistent", "rss=https://example.test", "age=7d&age=3d", "page=0"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get("/search?" + query).status_code, 400)
        response = self.client.get("/search?source=hh")
        self.assertEqual(response.status_code, 502)
        self.assertIn("broken", response.json()["source_errors"])
