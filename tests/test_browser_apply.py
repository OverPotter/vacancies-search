from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from vacancies_search.infrastructure.browser_apply import Candidate, fill_form, form_url, submit_form


class BrowserApplyTests(TestCase):
    def test_hh_dashboard_keeps_the_browser_session_between_actions(self):
        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError:
            self.skipTest("Установите зависимости '.[browser]'")

        from vacancies_search.presentation.hh_browser import HhVerificationRequired, connect_account, dashboard_pages, submit_application

        with sync_playwright() as runtime:
            if not Path(runtime.chromium.executable_path).exists():
                self.skipTest("Установите Chromium")

        def launch_in_test(runtime, site, *, headless):
            self.assertFalse(headless)
            return runtime.chromium.launch_persistent_context(Path(directory) / site, headless=True)

        sent_letters = []

        def respond(route):
            path = urlsplit(route.request.url).path
            if path == "/account/login":
                route.fulfill(
                    content_type="text/html; charset=utf-8",
                    headers={"Set-Cookie": "test_login=ok; Secure; HttpOnly; Path=/"},
                    body="<script>location.assign('/applicant/resumes')</script>",
                )
            elif "test_login=ok" not in route.request.all_headers().get("cookie", ""):
                route.fulfill(status=403)
            elif path == "/applicant/resumes":
                route.fulfill(content_type="text/html; charset=utf-8", body="<h1>Мои резюме</h1>")
            elif path == "/applicant/vacancy_response/popup":
                data = parse_qs(route.request.post_data or "")
                sent_letters.append(data.get("letter"))
                route.fulfill(status=503 if data.get("vacancyId") == ["457"] else 200, body="OK")
            elif path == "/vacancy/456":
                route.fulfill(content_type="text/html; charset=utf-8", body="""
                    <button data-qa="vacancy-response-link-top" onclick="
                        fetch('/applicant/vacancy_response/popup', {method:'POST', body:'vacancyId=456'})
                            .then(() => document.getElementById('sent').hidden = false)
                    ">Откликнуться</button>
                    <p hidden id="sent">Резюме доставлено</p>
                """)
            elif path == "/vacancy/457":
                route.fulfill(content_type="text/html; charset=utf-8", body="""
                    <button data-qa="vacancy-response-link-top" onclick="
                        fetch('/applicant/vacancy_response/popup', {method:'POST', body:'vacancyId=457'})
                            .then(() => document.getElementById('error').hidden = false)
                    ">Откликнуться</button>
                    <p hidden id="error" data-qa="vacancy-response-error-notification">Ошибка</p>
                """)
            elif path == "/vacancy/458":
                route.fulfill(content_type="text/html; charset=utf-8", body="""
                    <button data-qa="vacancy-response-link-top" onclick="document.getElementById('confirm').hidden = false">
                        Откликнуться
                    </button>
                    <button hidden id="confirm" data-qa="vacancy-response-submit-popup" onclick="
                        fetch('/applicant/vacancy_response/popup', {method:'POST', body:'vacancyId=458'})
                            .then(() => document.getElementById('sent').hidden = false)
                    ">Отправить</button>
                    <p hidden id="sent">Отклик отправлен</p>
                """)
            elif path == "/vacancy/789":
                route.fulfill(content_type="text/html; charset=utf-8", body="<h1>Подтвердите, что вы не робот</h1>")
            else:
                route.fulfill(content_type="text/html; charset=utf-8", body="""
                    <h1 data-qa="vacancy-title">Тестовая вакансия</h1>
                    <button data-qa="vacancy-response-link-top" onclick="document.querySelector('form').hidden = false">
                        Откликнуться
                    </button>
                    <button data-qa="vacancy-response-link-top">Откликнуться</button>
                    <form hidden onsubmit="event.preventDefault(); document.getElementById('check').hidden = false">
                        <textarea name="letter" data-qa="vacancy-response-popup-form-letter-input"></textarea>
                        <button data-qa="vacancy-response-submit-popup">Отправить</button>
                    </form>
                    <div hidden id="check" data-qa="captcha-fixture">
                        <button onclick="
                            fetch('/applicant/vacancy_response/popup', {
                                method: 'POST', body: new URLSearchParams(new FormData(document.querySelector('form')))
                            }).then(() => {
                                document.getElementById('sent').hidden = false;
                                document.getElementById('check').hidden = true;
                            })
                        ">Завершить тестовую проверку</button>
                    </div>
                    <p hidden id="sent">Вы откликнулись</p>
                """)

        with TemporaryDirectory() as directory, patch(
            "vacancies_search.presentation.hh_browser.launch_context", side_effect=launch_in_test,
        ) as launch:
            with dashboard_pages() as page_for:
                with page_for("hh.ru") as login_page:
                    login_page.context.route("https://hh.ru/**", respond)
                    connect_account(login_page, "hh.ru")
                with page_for("hh.ru") as vacancy_page:
                    verification = []

                    def complete_fixture(waiting):
                        verification.append(waiting)
                        if waiting:
                            vacancy_page.get_by_role("button", name="Завершить тестовую проверку").click()

                    job, sent = submit_application(vacancy_page, "https://hh.ru/vacancy/123",
                                                   letter="Отклик на «{vacancy}»", on_verification=complete_fixture)
                    self.assertIs(vacancy_page, login_page)
                    self.assertEqual(job.title, "Тестовая вакансия")
                    self.assertTrue(sent)
                    self.assertEqual(verification, [True, False])
                    self.assertTrue(submit_application(vacancy_page, "https://hh.ru/vacancy/456")[1])
                    with self.assertRaisesRegex(OSError, "не подтвердил отклик"):
                        submit_application(vacancy_page, "https://hh.ru/vacancy/457")
                    self.assertTrue(submit_application(vacancy_page, "https://hh.ru/vacancy/458")[1])
                    with self.assertRaisesRegex(HhVerificationRequired, "CAPTCHA"):
                        submit_application(vacancy_page, "https://hh.ru/vacancy/789")
                self.assertEqual(sent_letters, [["Отклик на «Тестовая вакансия»"], None, None, None])
                launch.assert_called_once()
                login_page.context.close()
                with page_for("hh.ru") as reopened:
                    self.assertIsNot(reopened, login_page)
            self.assertEqual(launch.call_count, 2)

    def test_supported_forms_autofill_and_fixture_submission(self):
        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError:
            self.skipTest("Установите зависимости '.[browser]'")
        forms = (
            ("greenhouse", "https://job-boards.greenhouse.io/acme/jobs/123",
             '<input id="first_name" name="first"><input id="last_name" name="last">'
             '<input id="email" name="email"><textarea id="cover_letter-text" name="letter"></textarea>'
             '<input id="resume" name="resume" type="file">',
             {"first_name", "last_name", "email", "letter", "resume"}, b"artur@example.test"),
            ("lever", "https://jobs.lever.co/acme/a7434f24-4a92-4771-9a5e-82d3f73da02f",
             '<input name="name"><input name="email"><input name="phone">'
             '<textarea name="comments"></textarea><input type="file" name="resume">',
             {"full_name", "email", "phone", "letter", "resume"}, b"artur@example.test"),
            ("habr", "https://career.habr.com/vacancies/123",
             '<input id="contact_phone" name="phone"><input id="telegram" name="telegram">'
             '<input type="file" id="response_dropzone" name="response[resumeFile]">',
             {"phone", "telegram", "resume"}, b"@candidate_test"),
        )
        with TemporaryDirectory() as directory, sync_playwright() as runtime:
            if not Path(runtime.chromium.executable_path).exists():
                self.skipTest("Установите Chromium")
            pdf = Path(directory) / "resume.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF")
            candidate = Candidate("Артур", "Тропарев", "artur@example.test", "+1 555 0100",
                                  "@candidate_test", "Fixture letter", pdf)
            with runtime.chromium.launch(headless=True) as browser:
                for provider, url, fields, expected, marker in forms:
                    with self.subTest(provider=provider):
                        page = browser.new_page()
                        posted = []
                        html = f"""
                            <form id="guest-response" method="post" action="/fixture-submit"
                                  enctype="multipart/form-data">
                              {fields}<button type="submit">Apply</button>
                            </form>
                        """

                        def intercept(route):
                            if route.request.method == "POST":
                                posted.append(route.request.post_data_buffer)
                                route.fulfill(body="Receipt")
                            else:
                                route.fulfill(content_type="text/html; charset=utf-8", body=html)

                        page.route("**/*", intercept)
                        target = form_url(url, provider)
                        page.goto(target)
                        filled = fill_form(page, target, provider, candidate)
                        self.assertEqual(set(filled), expected)
                        self.assertEqual(
                            page.locator("input[type=file]").evaluate("field => field.files[0].text()"),
                            pdf.read_text(),
                        )
                        self.assertEqual(posted, [])
                        submit_form(page, page.url, provider)
                        self.assertEqual(len(posted), 1)
                        self.assertIn(b'filename="resume.pdf"', posted[0])
                        self.assertIn(marker, posted[0])
                        page.close()
