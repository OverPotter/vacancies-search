from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from vacancies_search.domain.apply import ApplyOptions, application_provider
from vacancies_search.domain.models import Job
from vacancies_search.infrastructure.apply_pages import direct_options, inspect_page, supported_page
from vacancies_search.infrastructure.sqlite_apply import PublicApplications
from vacancies_search.presentation.http_api import create_app


PYTHON_ORG_JOB = Job("pythonorg", "Python Engineer", "Example", "https://www.python.org/jobs/1234/")


class ApplyTests(TestCase):
    def test_explicit_detail_contact_and_not_board_email(self):
        html = """
            <h2>Contact Info</h2><ul><li><b>E-mail contact</b>:
            <a href="mailto:cv%40example.test">Write to the employer</a></li></ul>
            <aside>Board e-mail: <a href="mailto:jobs@python.org">Python Job Board team</a></aside>
        """
        with patch("vacancies_search.infrastructure.apply_pages.read_public_page",
                   return_value=(PYTHON_ORG_JOB.url, "text/html", html)):
            self.assertEqual(inspect_page(PYTHON_ORG_JOB).email, "cv@example.test")

    def test_application_redirect_and_unrelated_apply_link(self):
        url = "https://www.arbeitnow.com/jobs/companies/acme/python-1"
        apply = url + "/apply"
        form = "https://jobs.lever.co/acme/a7434f24-4a92-4771-9a5e-82d3f73da02f/apply"
        html = f'<a href="{apply}">Apply</a><a href="/jobs/companies/acme/other-2">Apply</a>'
        with patch("vacancies_search.infrastructure.apply_pages.read_public_page",
                   side_effect=[(url, "text/html", html), (form, "", "")]) as read:
            options = inspect_page(Job("arbeitnow", "Python", "Acme", url))
            self.assertEqual(options.site_url, form)
            self.assertEqual(options.provider, "lever")
            self.assertEqual(read.call_count, 2)

    def test_only_supported_public_urls_are_requested(self):
        for url in (
            "https://localhost/jobs/1234/", "https://www.python.org.evil.test/jobs/1234/",
            "https://www.python.org:8443/jobs/1234/", "https://www.python.org@localhost/jobs/1234/",
        ):
            self.assertFalse(supported_page(url))
            self.assertFalse(application_provider(url))
            with patch("vacancies_search.infrastructure.apply_pages.read_public_page") as read:
                self.assertEqual(inspect_page(Job("test", "Python", "", url)).status, "unsupported")
                read.assert_not_called()

    def test_explicit_telegram_handle_without_guessing(self):
        job = Job("telegram:python", "Python", "", "https://t.me/python/5",
                  "Для отклика пишите сюда (https://t.me/Recruiter_name)\n#Python")
        self.assertEqual(direct_options(job).telegram_url, "https://t.me/recruiter_name")
        other = Job("telegram:python", "Python", "", job.url, "Обновления @channel_name")
        self.assertFalse(direct_options(other).telegram_url)

    def test_inspection_keeps_telegram_bot_start_link_for_manual_application(self):
        url = "https://career.habr.com/vacancies/1000168339"
        html = '<a href="https://t.me/topselection_hr_bot?start=v86_r1527968164">Откликнуться сюда</a>'
        with patch("vacancies_search.infrastructure.apply_pages.read_public_page",
                   return_value=(url, "text/html", html)):
            options = inspect_page(Job("habr", "AI исследователь", "Top Selection", url))
        self.assertEqual(options.telegram_url, "https://t.me/topselection_hr_bot?start=v86_r1527968164")

    def test_bounded_scan_reuses_pages_until_expiration(self):
        other = Job("pythonorg", "Python Developer", "Example", "https://www.python.org/jobs/5678/")
        with TemporaryDirectory() as temp:
            path = Path(temp) / "cache.sqlite3"
            store = PublicApplications(path)
            with patch("vacancies_search.infrastructure.sqlite_apply.inspect_page",
                       return_value=ApplyOptions(email="cv@example.test", status="checked")) as inspect:
                first = store.resolve([PYTHON_ORG_JOB, other], max_pages=1)
                self.assertEqual(first[other.key].status, "pending")
                second = PublicApplications(path).resolve([PYTHON_ORG_JOB, other], max_pages=1)
                self.assertEqual(second[other.key].status, "checked")
                self.assertEqual(second[PYTHON_ORG_JOB.key].email, "cv@example.test")
                self.assertEqual(inspect.call_count, 2)

    def test_inspection_api_returns_contact_and_verified_link(self):
        with TemporaryDirectory() as temp, patch(
            "vacancies_search.infrastructure.apply_pages.read_public_page",
            return_value=(PYTHON_ORG_JOB.url, "text/html", '<a href="mailto:cv@example.test">Apply</a>'),
        ), TestClient(create_app(Path(temp) / "cache.sqlite3"), base_url="http://localhost") as client:
            response = client.post("/api/apply/inspect", json={"url": PYTHON_ORG_JOB.url})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["email"], "cv@example.test")
            self.assertEqual(client.post("/api/apply/inspect", json={"url": "javascript:alert(1)"}).status_code, 422)
