from dataclasses import replace
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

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

    def test_refresh_stream_counts_completed_sources_and_keeps_partial_results(self):
        def factory(_):
            return SearchService([FakeSource([DEMO]), BrokenSource()])

        with TestClient(create_app(self.path, service_factory=factory)) as client:
            query = "?keyword=Python&source=habr"
            with client.stream("POST", "/api/refresh" + query,
                               headers={"Accept": "application/x-ndjson"}) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["x-accel-buffering"], "no")
                frames = [json.loads(line) for line in response.iter_lines()]

            self.assertEqual([(frame["completed"], frame["total"]) for frame in frames[:-1]], [(0, 2), (1, 2), (2, 2)])
            result = frames[-1]
            self.assertEqual(result["type"], "result")
            self.assertEqual(result["payload"]["total"], 1)
            self.assertIn(BrokenSource.name, result["payload"]["source_errors"])
            self.assertEqual(client.get("/api/search" + query).json()["fetched_at"], result["payload"]["fetched_at"])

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

    def test_dashboard_preserves_duplicate_source_facets_and_alias_application(self):
        mirror = replace(DEMO, source="mirror", url="https://mirror.test/4", tags=("FastAPI",))
        app = create_app(self.path, service_factory=lambda _: SearchService([FakeSource([DEMO, mirror])]))
        with TestClient(app) as client:
            client.put("/api/applications", json={"url": mirror.url, "title": mirror.title,
                                                  "channel": "email"}).raise_for_status()
            path = "/api/search?keyword=Python&source=habr"
            result = client.get(path).raise_for_status().json()
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["applied_total"], 1)
            self.assertEqual(result["facets"]["sources"], ["example", "mirror"])
            self.assertIn("FastAPI", result["facets"]["tags"])
            self.assertEqual(result["jobs"][0]["aliases"], [mirror.key])
            result = client.get(path + "&source_filter=mirror").raise_for_status().json()
            self.assertEqual(result["jobs"][0]["key"], mirror.key)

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

    def test_hh_batch_preview_excludes_other_sources_and_existing_applications(self):
        first = replace(BASE_JOB, source="hh", url="https://hh.ru/vacancy/123?tech_source=api")
        second = replace(first, url="https://rabota.by/vacancy/456")
        duplicate = replace(first, url="https://rabota.by/vacancy/123")
        other = replace(first, source="habr", url="https://hh.ru/vacancy/789")
        app = create_app(self.path, service_factory=lambda _: SearchService([FakeSource([first, second, duplicate, other])]))
        with TestClient(app, base_url="http://localhost") as client:
            path = "/api/hh/batch/preview?source=hh&age=all&limit=1"
            self.assertEqual(client.post(path, headers={"Origin": "https://external.test"}).status_code, 403)
            self.assertEqual(client.post(path + "&source_filter=habr").raise_for_status().json()["items"], [])
            preview = client.post(path).raise_for_status().json()
            self.assertEqual([item["url"] for item in preview["items"]], [first.url, second.url])
            client.put("/api/applications", json={"url": duplicate.url, "title": duplicate.title, "channel": "hh"}).raise_for_status()
            plan = client.get(f"/api/hh/batch/{preview['id']}").raise_for_status().json()
            self.assertEqual(plan, {"urls": [second.url], "skipped": 1})

    def test_hh_batch_cli_journals_confirmed_and_stops_on_uncertainty(self):
        from vacancies_search.presentation.cli import main
        urls = ["https://hh.ru/vacancy/1", "https://hh.ru/vacancy/2", "https://hh.ru/vacancy/3"]
        response = Mock(status=200)
        mocked_requests = [BytesIO(json.dumps({"urls": urls, "skipped": 0}).encode()), Mock()]
        mocked_requests[1].__enter__ = Mock(return_value=response)
        mocked_requests[1].__exit__ = Mock(return_value=False)
        page = object()

        @contextmanager
        def browser(site, *, headless):
            self.assertTrue(headless)
            self.assertEqual(site, "hh.ru")
            yield page

        vacancy = replace(BASE_JOB, source="hh", url=urls[0])
        with patch("vacancies_search.presentation.hh_browser.browser_page", browser), patch(
            "vacancies_search.presentation.hh_browser.submit_application", side_effect=[(vacancy, True), OSError("Uncertain")],
        ) as submit, patch("vacancies_search.presentation.cli.urlopen", side_effect=mocked_requests) as request:
            with self.assertRaises(SystemExit) as error:
                main(["hh-apply-batch", "c" * 32])
        self.assertEqual(error.exception.code, 2)
        self.assertEqual([call.args for call in submit.call_args_list], [(page, urls[0]), (page, urls[1])])
        self.assertEqual(json.loads(request.call_args.args[0].data)["url"], urls[0])

    def test_hh_dashboard_send_uses_only_the_confirmed_period_and_claims_once(self):
        from vacancies_search.presentation.hh_worker import process

        recent = replace(BASE_JOB, source="hh", url="https://hh.ru/vacancy/1",
                         published_at=datetime.now(timezone.utc) - timedelta(hours=2))
        older = replace(recent, url="https://hh.ru/vacancy/2", published_at=recent.published_at - timedelta(days=2))
        worker_headers = {"Authorization": "Bearer worker-test"}
        path = "/api/hh/batch"
        with patch.dict("os.environ", {"HH_WORKER_TOKEN": "worker-test"}):
            app = create_app(self.path, service_factory=lambda _: SearchService([FakeSource([recent, older])]))
        with TestClient(app, base_url="http://localhost") as client:
            short = client.post(path + "/preview?source=hh&age=24h").raise_for_status().json()
            long = client.post(path + "/preview?source=hh&age=7d").raise_for_status().json()
            self.assertEqual([item["url"] for item in short["items"]], [recent.url])
            self.assertEqual(len(long["items"]), 2)
            send = f"{path}/{short['id']}/send"
            self.assertEqual(client.post(send).status_code, 503)
            self.assertEqual(client.post(path + "/worker/claim").status_code, 403)
            self.assertIsNone(client.post(path + "/worker/claim", headers=worker_headers).json())
            self.assertEqual(client.post(send, headers={"Origin": "https://external.test"}).status_code, 403)
            self.assertEqual(client.post(send, json={"letter": "  "}).status_code, 422)
            letter = "Здравствуйте! Откликаюсь на вакансию «{vacancy}»."
            self.assertEqual(client.post(send, json={"letter": letter}).raise_for_status().json()["id"], short["id"])
            self.assertEqual(client.post(f"{path}/{long['id']}/send").status_code, 409)
            task = client.post(path + "/worker/claim", headers=worker_headers).raise_for_status().json()
            self.assertEqual(task["urls"], [recent.url])
            self.assertEqual(task["letter"], letter)
            self.assertIsNone(client.post(path + "/worker/claim", headers=worker_headers).json())

            def update(state, sent, skipped, processed, error=""):
                client.put(f"{path}/worker/{task['id']}", headers=worker_headers, json=dict(
                    state=state, sent=sent, skipped=skipped, processed=processed, error=error,
                )).raise_for_status()

            def record(_, job, automatic):
                client.put("/api/applications", json=dict(
                    url=job.url, title=job.title, source="hh", channel="hh", automatic=automatic,
                )).raise_for_status()

            def submit(_, url, *, letter, preloaded, on_verification):
                self.assertEqual(url, recent.url)
                on_verification(True)
                waiting = client.get(path + "/status").raise_for_status().json()["task"]
                self.assertEqual((waiting["id"], waiting["state"], waiting["processed"]), (short["id"], "verification", 0))
                self.assertEqual(client.post(f"{path}/{long['id']}/send").status_code, 409)
                on_verification(False)
                return recent, True

            page = Mock()
            with patch(
                "vacancies_search.presentation.hh_worker.submit_application", side_effect=submit,
            ) as apply, patch("vacancies_search.presentation.hh_worker.record_hh_application", side_effect=record), patch(
                "vacancies_search.presentation.hh_worker.load_group", return_value=[(page, recent.url, True)],
            ):
                process(task, "http://localhost", update, lambda _: nullcontext(page))
            self.assertEqual(apply.call_args.args, (page, recent.url))
            self.assertEqual(apply.call_args.kwargs["letter"], letter)
            status = client.get(path + "/status").raise_for_status().json()["task"]
            self.assertEqual((status["state"], status["sent"], status["processed"]), ("done", 1, 1))
            self.assertEqual(client.get("/api/applications").json()[0]["url"], recent.url)
            self.assertEqual(client.post(send).raise_for_status().json()["id"], short["id"])
            self.assertIsNone(client.post(path + "/worker/claim", headers=worker_headers).json())

    def test_invalid_queries_and_total_failure(self):
        for query in ("age=year", "limit=-1", "source=nonexistent", "rss=https://example.test", "age=7d&age=3d", "page=0"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get("/search?" + query).status_code, 400)
        response = self.client.get("/search?source=hh")
        self.assertEqual(response.status_code, 502)
        self.assertIn("broken", response.json()["source_errors"])
