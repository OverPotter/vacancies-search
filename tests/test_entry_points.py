import json
from pathlib import Path
import subprocess
import sys
import threading
from unittest import TestCase
from urllib.error import HTTPError
from urllib.request import urlopen

from vacancies_search.application.search import SearchService
from vacancies_search.presentation.http_api import make_server
from test_domain_and_reporting import BASE_JOB, BrokenSource, FakeSource


ROOT = Path(__file__).resolve().parents[1]


class EntryPointTests(TestCase):
    def test_checkout_cli_exposes_source_catalog(self):
        completed = subprocess.run(
            [sys.executable, "vacancies_search.py", "sources"],
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
        self.assertIn("habr", completed.stdout)
        self.assertIn("greenhouse:BOARD", completed.stdout)

    def setUp(self):
        def factory(sources):
            if sources[0].name == "hh":
                return SearchService([BrokenSource()])
            return SearchService([FakeSource([BASE_JOB])])

        self.server = make_server(0, service_factory=factory)
        thread = threading.Thread(target=self.server.serve_forever)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def test_json_and_markdown(self):
        with urlopen(self.url + "/search?q=Python&source=habr") as response:
            payload = json.load(response)
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["jobs"][0]["title"], "Python Developer")
        with urlopen(self.url + "/report.md?keyword=Python&source=habr") as response:
            self.assertEqual(response.headers.get_content_type(), "text/markdown")
            self.assertIn(BASE_JOB.url, response.read().decode())

    def test_api_accepts_public_telegram_source(self):
        with urlopen(self.url + "/search?keyword=Python&source=telegram:job_python") as response:
            payload = json.load(response)
        self.assertEqual(payload["sources_succeeded"], ["example"])

    def test_invalid_queries_and_total_failure(self):
        for query in ("age=year", "limit=-1", "source=nonexistent", "rss=https://example.test", "age=7d&age=3d"):
            with self.subTest(query=query), self.assertRaises(HTTPError) as error:
                urlopen(self.url + "/search?" + query)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url + "/search?source=hh")
        with error.exception as response:
            self.assertEqual(response.code, 502)
            self.assertIn("broken", json.load(response)["source_errors"])
