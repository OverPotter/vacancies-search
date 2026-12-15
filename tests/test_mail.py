import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from vacancies_search.application.mail_worker import deliver_next
from vacancies_search.application.search import VacancySnapshot
from vacancies_search.domain.apply import ApplyOptions
from vacancies_search.domain.mail import DeliveryError, application_language, published_recipient
from vacancies_search.domain.models import Job
from vacancies_search.infrastructure.normalization import clean_text
from vacancies_search.infrastructure.sqlite_applications import SqliteApplications
from vacancies_search.infrastructure.sqlite_mail import SqliteMail
from vacancies_search.infrastructure.smtp_delivery import SmtpSettings
from vacancies_search.infrastructure.sqlite_apply import PublicApplications
from vacancies_search.infrastructure.telegram_account import TelegramAccount
from vacancies_search.presentation.http_api import create_app


JOB = Job("example", "Python Developer", "Example", "https://example.test/1")
PDF = b"%PDF-1.4\n%%EOF\n"
SETTINGS = SmtpSettings("localhost", 587, "starttls", "sender", "test-only", "sender@example.test")
UPLOAD = {"headers": {"Content-Type": "application/pdf"}, "content": PDF}


class MailTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "mail.sqlite3"
        self.applications = SqliteApplications(self.db)
        self.store = SqliteMail(self.db)
        self.now = datetime.now(timezone.utc)

    def test_schedule_deduplicate_cancel_and_record_success(self):
        self.store.save_resume("original.pdf", PDF)
        future = self.now + timedelta(hours=1)
        identifier = self.store.enqueue(JOB, "dev@example.test", "Subject", "Body", future)
        self.assertIsNotNone(identifier)
        self.assertIsNone(self.store.enqueue(JOB, "DEV@example.test", "Second", "Body", future))
        accepted = []
        self.assertFalse(deliver_next(self.store, accepted.append, self.now))
        self.store.save_resume("replacement.pdf", PDF + b"\n")
        self.assertTrue(deliver_next(SqliteMail(self.db), accepted.append, future))
        self.assertFalse(deliver_next(self.store, accepted.append, future))
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0].resume.name, "original.pdf")
        self.assertEqual(accepted[0].resume.content, PDF)
        self.assertFalse(self.store.cancel(identifier))
        self.assertEqual(self.store.list()[0]["status"], "sent")
        self.assertEqual(self.applications.list()[0].channel, "email")
        self.assertTrue(self.applications.list()[0].automatic)

        cancelled = self.store.enqueue(JOB, "other@example.test", "Subject", "Body", future)
        self.assertTrue(self.store.cancel(cancelled))
        self.assertFalse(deliver_next(self.store, accepted.append, future))

    def test_uncertain_delivery_does_not_count_as_application_or_retry(self):
        self.store.save_resume("resume.pdf", PDF)
        self.store.enqueue(JOB, "dev@example.test", "Subject", "Body", self.now)

        def disconnect(_):
            raise DeliveryError("uncertain", "Connection lost")

        self.assertTrue(deliver_next(self.store, disconnect, self.now))
        self.assertEqual(self.store.list()[0]["status"], "uncertain")
        self.assertEqual(self.applications.list(), [])
        self.assertFalse(deliver_next(self.store, self.fail, self.now))
        self.assertIsNone(self.store.enqueue(JOB, "dev@example.test", "Retry", "Body", self.now))
        other = replace(JOB, url="https://example.test/2")
        self.assertIsNone(self.store.enqueue(other, "DEV@example.test", "Retry", "Body", self.now))

    def test_recipient_deduplication_is_atomic_and_persists_after_delivery(self):
        self.store.save_resume("resume.pdf", PDF)
        other = replace(JOB, url="https://example.test/2")
        with ThreadPoolExecutor(2) as workers:
            first = workers.submit(self.store.enqueue, JOB, "dev@example.test", "One", "Body", self.now)
            second = workers.submit(self.store.enqueue, other, "DEV@example.test", "Two", "Body", self.now)
        self.assertEqual(sum(f.result() is not None for f in (first, second)), 1)
        self.assertTrue(deliver_next(self.store, lambda _: None, self.now))
        reopened = SqliteMail(self.db)
        self.assertEqual(reopened.blocked_recipients(), {"dev@example.test"})
        self.assertIsNone(reopened.enqueue(other, "Dev@example.test", "Retry", "Body", self.now))

    def test_legacy_queued_duplicate_is_cancelled_before_delivery(self):
        self.store.save_resume("resume.pdf", PDF)
        self.store.enqueue(JOB, "dev@example.test", "One", "Body", self.now)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""
                INSERT INTO outgoing_mail (
                    id, vacancy_key, url, title, company, source, recipient,
                    subject, body, send_at, status, updated_at, error, channel, recipient_id
                )
                SELECT 'legacy-duplicate', 'https://example.test/2', 'https://example.test/2',
                       title, company, source, 'DEV@example.test', subject, body, ?,
                       status, updated_at, error, 'email', NULL
                FROM outgoing_mail
            """, ((self.now + timedelta(seconds=1)).isoformat(),))
        sent = []
        self.assertTrue(deliver_next(self.store, sent.append, self.now + timedelta(seconds=2)))
        self.assertFalse(deliver_next(self.store, sent.append, self.now + timedelta(seconds=2)))
        self.assertEqual(len(sent), 1)
        self.assertEqual({row["status"] for row in self.store.list()}, {"sent", "cancelled"})

    def test_starttls_before_login_and_one_recipient(self):
        self.store.save_resume("Резюме Артура.pdf", PDF)
        self.store.enqueue(JOB, "dev@example.test", "Отклик", "Тестовое письмо", self.now)
        mail = self.store.claim(self.now)
        with patch("vacancies_search.infrastructure.smtp_delivery.smtplib.SMTP") as client:
            SETTINGS.send(mail)
        self.assertEqual([call[0] for call in client.return_value.method_calls],
                         ["starttls", "login", "send_message", "close"])
        transmission = client.return_value.send_message.call_args
        self.assertEqual(transmission.kwargs["to_addrs"], ["dev@example.test"])
        self.assertEqual(transmission.args[0]["Subject"], "Отклик")
        self.assertEqual(transmission.args[0].get_body().get_content().strip(), "Тестовое письмо")
        attachment, = transmission.args[0].iter_attachments()
        self.assertEqual(attachment.get_content_type(), "application/pdf")
        self.assertEqual(attachment.get_filename(), "Резюме Артура.pdf")
        self.assertEqual(attachment.get_payload(decode=True), PDF)

    def test_smtp_fallback_only_on_connection_error(self):
        self.store.save_resume("resume.pdf", PDF)
        self.store.enqueue(JOB, "dev@example.test", "Отклик", "Тестовое письмо", self.now)
        mail = self.store.claim(self.now)
        settings = replace(SETTINGS, fallback_tls_port=465)
        smtp = "vacancies_search.infrastructure.smtp_delivery.smtplib."
        with patch(smtp + "SMTP", side_effect=TimeoutError), patch(smtp + "SMTP_SSL") as fallback:
            settings.send(mail)
        self.assertEqual(fallback.call_args.args, ("localhost", 465))
        self.assertEqual([call[0] for call in fallback.return_value.method_calls], ["login", "send_message", "close"])
        with patch(smtp + "SMTP") as primary, patch(smtp + "SMTP_SSL") as fallback:
            primary.return_value.starttls.side_effect = TimeoutError
            with self.assertRaises(DeliveryError):
                settings.send(mail)
            fallback.assert_not_called()

    def test_http_template_and_queue(self):
        template = {"subject": "{vacancy}", "body": "Hello {company}"}
        body = {**template, "url": JOB.url, "title": JOB.title, "recipient": "dev@example.test",
                "send_at": (self.now + timedelta(hours=1)).isoformat()}
        with patch.dict(os.environ, {"VACANCIES_SMTP_HOST": ""}), TestClient(
            create_app(self.db), base_url="http://localhost",
        ) as client:
            self.assertEqual(client.put("/api/mail/template", json=template).status_code, 204)
            self.assertTrue(client.get("/api/telegram/template").json()["body"].startswith("Добрый день!"))
            custom_telegram = {"subject": "{vacancy}", "body": "Отклик в Telegram"}
            self.assertEqual(client.put("/api/telegram/template", json=custom_telegram).status_code, 204)
            self.assertEqual(client.get("/api/telegram/template").json(), custom_telegram)
            self.assertEqual(client.get("/api/mail/template").json(), template)
            self.assertEqual(client.post("/api/mail", json=body).status_code, 503)

        with patch.object(SmtpSettings, "from_env", return_value=SETTINGS), TestClient(
            create_app(self.db), base_url="http://localhost",
        ) as client:
            self.assertEqual(client.post("/api/mail", json=body, headers={"Origin": "https://other.test"}).status_code, 403)
            self.assertEqual(client.post("/api/mail", json=body).status_code, 409)
            self.assertEqual(client.put("/api/mail/resume?filename=test.pdf", **UPLOAD).status_code, 200)
            created = client.post("/api/mail", json=body)
            self.assertEqual(created.status_code, 201)
            self.assertEqual(client.post("/api/mail", json=body).status_code, 409)
            queued = client.get("/api/mail").json()["items"][0]
            self.assertEqual(queued["status"], "queued")
            self.assertEqual(queued["url"], JOB.url)
            self.assertEqual(client.delete("/api/mail/" + created.json()["id"]).status_code, 204)
            self.assertEqual(client.get("/api/mail").json()["items"][0]["status"], "cancelled")

    def test_published_contacts(self):
        self.assertEqual(published_recipient(replace(JOB, application_email=" hr@example.test ")), "hr@example.test")
        job = replace(JOB, description="Куда отправить резюме:\nhr@example.test")
        self.assertEqual(published_recipient(job), "hr@example.test")
        html = '<p><a href="mailto:hr%40example.test?subject=Job">Send your CV</a></p>'
        self.assertEqual(published_recipient(replace(job, description=clean_text(html, keep_mailto=True))),
                         "hr@example.test")
        self.assertEqual(published_recipient(replace(job, description="Privacy email: privacy@example.test")), "")
        self.assertEqual(published_recipient(replace(job, description="Ответы: hr@example.test")), "")
        self.assertEqual(published_recipient(replace(
            job, description="Send your CV: hr@example.test\nApply: dev@example.test",
        )), "")

    def test_auto_batch_prefers_email_falls_back_to_telegram_and_journals_both(self):
        emailed = replace(JOB, published_at=self.now, description="Ищем разработчика для команды, которая делает веб-сервисы.")
        telegram = replace(emailed, url="https://example.test/telegram", description="You will build and maintain public APIs.")
        prior = replace(emailed, url="https://example.test/already")
        snapshot = VacancySnapshot([emailed, telegram, prior], {}, ("habr",), self.now)
        contacts = {
            emailed.key: ApplyOptions(email="one@example.test", telegram_url="https://t.me/recruiter1"),
            telegram.key: ApplyOptions(email="one@example.test", telegram_url="https://t.me/recruiter2"),
        }
        self.applications.record(prior, "hh")
        self.store.save_resume("resume-ru.pdf", PDF)
        with patch.object(SmtpSettings, "from_env", return_value=SETTINGS), patch.object(
            TelegramAccount, "status", return_value=(True, ""),
        ), patch.object(PublicApplications, "resolve", return_value=contacts), patch(
            "vacancies_search.application.search.SearchService.collect", return_value=snapshot,
        ):
            client = TestClient(create_app(self.db), base_url="http://localhost")
            self.addCleanup(client.close)
            path = "/api/mail/batch/auto/preview?source=habr&age=24h"
            preview = client.post(path).raise_for_status().json()
            self.assertEqual(preview["skipped"]["missing_resume_en"], 1)
            self.assertEqual([item["language"] for item in preview["items"]], ["ru"])
            self.store.save_resume("resume-en.pdf", PDF, "en")
            preview = client.post(path).raise_for_status().json()
            self.assertEqual([(item["url"], item["channel"]) for item in preview["items"]],
                             [(emailed.url, "email"), (telegram.url, "telegram")])
            self.assertEqual([(item["language"], item["resume_filename"]) for item in preview["items"]],
                             [("ru", "resume-ru.pdf"), ("en", "resume-en.pdf")])
            self.assertTrue(preview["items"][1]["body"].startswith("Hello!"))
            self.store.save_resume("updated-en.pdf", PDF, "en")
            self.assertEqual(client.post(f"/api/mail/batch/auto/{preview['id']}/confirm").status_code, 409)
            preview = client.post(path).raise_for_status().json()
            self.assertEqual(preview["skipped"]["already_applied"], 1)
            self.assertEqual(self.store.list(), [])
            confirm = f"/api/mail/batch/auto/{preview['id']}/confirm"
            with patch.object(TelegramAccount, "status", return_value=(False, "")):
                self.assertEqual(client.post(confirm).status_code, 409)
            self.assertEqual(client.post(confirm).raise_for_status().json(), {"queued": 2, "skipped": 0})
            self.assertEqual(client.post(confirm).status_code, 409)
            accepted = []
            self.assertTrue(deliver_next(self.store, accepted.append))
            self.assertTrue(deliver_next(SqliteMail(self.db, "telegram"), accepted.append))
            self.assertEqual([mail.resume.name for mail in accepted], ["resume-ru.pdf", "updated-en.pdf"])
            journal = client.get("/api/applications").raise_for_status().json()
        self.assertEqual([(item["channel"], item["automatic"]) for item in journal],
                         [("telegram", True), ("email", True), ("hh", False)])

    def test_freelance_delivery_uses_its_search_and_keeps_delivery_history_scoped(self):
        project = replace(
            JOB, source="guru", url="https://www.guru.com/jobs/python-api/42", published_at=self.now,
            title="Python API integration", description="Build a Python integration for the customer API.",
        )
        recorded = replace(project, url="https://www.guru.com/jobs/python-api/43", company="Another customer")
        self.applications.record(recorded, "site")
        self.store.save_resume("resume-en.pdf", PDF, "en")
        self.store.save_resume("resume-ru.pdf", PDF, "ru")
        self.store.enqueue(JOB, "vacancy@example.test", "Existing vacancy", "Body", self.now + timedelta(hours=1))
        snapshot = VacancySnapshot([project, recorded], {}, ("guru",), self.now)
        with patch.object(SmtpSettings, "from_env", return_value=SETTINGS), patch.object(
            TelegramAccount, "status", return_value=(True, ""),
        ), patch.object(
            PublicApplications, "resolve",
            return_value={project.key: ApplyOptions(email="order@example.test", telegram_url="https://t.me/project_contact")},
        ), patch(
            "vacancies_search.application.search.SearchService.collect", return_value=snapshot,
        ) as collect:
            client = TestClient(create_app(self.db), base_url="http://localhost")
            self.addCleanup(client.close)
            root = "?kind=freelance&source=guru&age=7d"
            for channel in ("telegram", "mail"):
                preview = client.post(f"/api/{channel}/batch/preview" + root).raise_for_status().json()
                self.assertEqual([(item["url"], item["language"]) for item in preview["items"]], [(project.url, "en")])
                self.assertEqual(preview["skipped"]["already_applied"], 1)
                self.assertEqual(preview["items"][0]["resume_filename"], "resume-en.pdf")
            self.assertEqual(collect.call_args.args[0].kind, "freelance")
            self.assertEqual(client.post("/api/hh/batch/preview" + root).status_code, 422)
            self.assertEqual(client.get("/api/mail?kind=freelance").raise_for_status().json()["items"], [])
            confirmed = client.post(f"/api/mail/batch/{preview['id']}/confirm").raise_for_status().json()
            self.assertEqual(confirmed, {"queued": 1, "skipped": 0})

            accepted = []
            self.assertTrue(deliver_next(self.store, accepted.append, self.now + timedelta(seconds=1)))
            self.assertEqual([(mail.url, mail.recipient, mail.resume.name) for mail in accepted],
                             [(project.url, "order@example.test", "resume-en.pdf")])
            items = client.get("/api/mail?kind=freelance").raise_for_status().json()["items"]
            self.assertEqual([(item["url"], item["status"]) for item in items], [(project.url, "sent")])
            items = client.get("/api/mail?kind=vacancies").raise_for_status().json()["items"]
            self.assertEqual([item["url"] for item in items], [JOB.url])
            newest = client.get("/api/applications").raise_for_status().json()[0]
            self.assertEqual((newest["kind"], newest["channel"], newest["automatic"]), ("freelance", "email", True))

    def test_resume_upload_rejects_invalid_files(self):
        with TestClient(create_app(self.db), base_url="http://localhost") as client:
            path = "/api/mail/resume?filename=resume.pdf"
            self.assertEqual(client.put(path, content=PDF).status_code, 415)
            self.assertEqual(client.put(path, **{**UPLOAD, "content": b"%PDF-1.4"}).status_code, 422)
            self.assertEqual(client.put(path, **{**UPLOAD, "content": b" " * (5 * 1024 * 1024 + 1)}).status_code, 413)
            self.assertEqual(client.put("/api/mail/resume?filename=../resume.pdf", **UPLOAD).status_code, 422)
            self.assertIsNone(client.get("/api/mail").json()["resume"])

    def test_application_language_uses_description_before_title(self):
        cases = (
            ("Python Developer", "Опыт работы с Python, будем разрабатывать новые компоненты сервиса.", "ru"),
            ("Senior Python-разработчик", "", "ru"),
            ("Python-разработчик", "You will maintain public APIs and build new services.", "en"),
            ("Backend-Entwickler", "Du entwickelst zusammen mit dem Team neue Schnittstellen.", "en"),
            ("Python Developer", "Вимоги: досвід роботи та вміння підтримувати сервіси.", "en"),
            ("Python Developer", "", "en"),
        )
        for title, description, expected in cases:
            with self.subTest(title=title, description=description):
                self.assertEqual(application_language(replace(JOB, title=title, description=description)), expected)

    def test_http_single_application_pins_the_selected_resume(self):
        with patch.object(SmtpSettings, "from_env", return_value=SETTINGS):
            client = TestClient(create_app(self.db), base_url="http://localhost")
        self.addCleanup(client.close)
        client.put("/api/mail/resume?filename=ru.pdf&language=ru", **UPLOAD).raise_for_status()
        payload = {"url": JOB.url, "title": JOB.title, "recipient": "dev@example.test",
                   "subject": "Application for Python Developer", "body": "Dear Hiring Team,",
                   "language": "en", "send_at": (self.now + timedelta(hours=1)).isoformat()}
        self.assertEqual(client.post("/api/mail", json=payload).status_code, 409)
        en = client.put("/api/mail/resume?filename=en.pdf&language=en", **UPLOAD).raise_for_status().json()
        template = {"subject": "Application for {vacancy}", "body": "Hello {company}"}
        client.put("/api/mail/template?language=en", json=template).raise_for_status()
        self.assertEqual(client.get("/api/mail/template?language=en").json(), template)
        self.assertTrue(client.get("/api/mail/template?language=ru").json()["subject"].startswith("Отклик"))
        client.post("/api/mail", json={**payload, "resume_id": en["id"]}).raise_for_status()
        client.put("/api/mail/resume?filename=en-new.pdf&language=en", **UPLOAD).raise_for_status()
        second = {**payload, "url": "https://example.test/2", "recipient": "two@example.test", "resume_id": en["id"]}
        self.assertEqual(client.post("/api/mail", json=second).status_code, 409)
        self.assertEqual(self.store.claim(self.now + timedelta(hours=2)).resume.name, "en.pdf")
        resumes = client.get("/api/telegram").raise_for_status().json()["resumes"]
        self.assertEqual({key: value["filename"] for key, value in resumes.items()}, {"ru": "ru.pdf", "en": "en-new.pdf"})

    def test_legacy_pdf_and_template_are_migrated_to_russian(self):
        legacy = self.db.with_name("legacy.sqlite3")
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("CREATE TABLE mail_resumes (id INTEGER PRIMARY KEY, filename TEXT NOT NULL, content BLOB NOT NULL)")
            db.execute("INSERT INTO mail_resumes VALUES (1, 'legacy.pdf', ?)", (PDF,))
            db.execute("CREATE TABLE email_template (id INTEGER PRIMARY KEY, subject TEXT NOT NULL, body TEXT NOT NULL)")
            db.execute("INSERT INTO email_template VALUES (1, 'Старая тема', 'Старый шаблон')")
        store = SqliteMail(legacy)
        self.assertEqual(store.resumes()["ru"]["filename"], "legacy.pdf")
        self.assertNotIn("en", store.resumes())
        self.assertEqual(store.template("ru")["body"], "Старый шаблон")
        self.assertTrue(store.template("en")["body"].startswith("Dear"))

    def test_job_python_hybrid_and_office_with_published_contacts_appear_in_smtp_preview(self):
        jobs = [
            replace(
                JOB, source="telegram:job_python", url=f"https://t.me/job_python/{index}",
                location=f"{workplace} (Нижний Новгород)", work_mode=mode, published_at=self.now,
                description=f"Полная занятость\nФормат работы: {workplace}\nКонтакты: {address}",
            )
            for index, (workplace, mode, address) in enumerate((
                ("гибрид", "hybrid", "hybrid@example.test"),
                ("офис", "office", "office@example.test"),
            ), start=1)
        ]
        snapshot = VacancySnapshot(jobs, {}, ("telegram:job_python",), self.now)

        class Search:
            def collect(self, _):
                return snapshot

        self.store.save_resume("resume.pdf", PDF)
        with patch.object(SmtpSettings, "from_env", return_value=SETTINGS), TestClient(
            create_app(self.db, service_factory=lambda _: Search()), base_url="http://localhost",
        ) as client:
            query = "?source=telegram:job_python&keyword=Python&age=3d"
            search = client.get("/api/search" + query).raise_for_status().json()
            self.assertEqual({job["application_email"] for job in search["jobs"]},
                             {"hybrid@example.test", "office@example.test"})
            preview = client.post("/api/mail/batch/preview" + query).raise_for_status().json()
            self.assertEqual({item["recipient"] for item in preview["items"]},
                             {"hybrid@example.test", "office@example.test"})
            office = client.post("/api/mail/batch/preview" + query + "&work_mode=office").raise_for_status().json()
            self.assertEqual([item["recipient"] for item in office["items"]], ["office@example.test"])
            self.assertEqual(self.store.list(), [])

    def test_batch_uses_all_filtered_pages_and_requires_current_preview(self):
        def dated_job(number, hours, **fields):
            fields.setdefault("description", "Ищем разработчика веб-сервисов в продуктовую команду.")
            return replace(JOB, url=f"https://example.test/{number}",
                           published_at=self.now - timedelta(hours=hours), **fields)

        one = dated_job(1, 1, application_email="one@example.test")
        two = dated_job(2, 2, description="Откликайтесь на two@example.test")
        three = dated_job(3, 30, application_email="three@example.test")
        four = dated_job(4, 90, application_email="four@example.test")
        no_date = replace(one, url="https://example.test/undated", published_at=None)
        prior = dated_job(5, 1, application_email="prior@example.test")
        self.applications.record(prior, "telegram")
        jobs = [one, two, three, four, prior, dated_job(6, 1), no_date,
                dated_job(8, 3, application_email="ONE@example.test"),
                dated_job(7, 1, company="Other", application_email="other@example.test")]
        snapshot = VacancySnapshot(jobs, {}, ("habr",), self.now)

        def factory(_):
            class Search:
                def collect(self, _):
                    return snapshot

            return Search()

        with patch.object(SmtpSettings, "from_env", return_value=SETTINGS), TestClient(
            create_app(self.db, service_factory=factory), base_url="http://localhost",
        ) as client:
            path = "/api/mail/batch/preview?source=habr&keyword=Python&company=Example&limit=1&page=2&age="
            self.assertEqual(client.post(path + "24h").status_code, 409)
            client.put("/api/mail/resume?filename=first.pdf", **UPLOAD).raise_for_status()
            self.assertEqual(client.post(path + "all").status_code, 422)
            page = client.get("/api/search?source=habr&keyword=Python&limit=1").json()
            self.assertEqual(page["jobs"][0]["application_email"], "one@example.test")
            for age, expected in (("24h", 2), ("3d", 3), ("7d", 4)):
                response = client.post(path + age)
                self.assertEqual(response.status_code, 200)
                preview = response.json()
                self.assertEqual(len(preview["items"]), expected)
                self.assertEqual(preview["skipped"], {"no_email": 1, "already_applied": 1, "duplicate_recipient": 1})
                self.assertEqual(preview["items"][0]["subject"], "Отклик на вакансию «Python Developer»")
                self.assertIn("Здравствуйте, команда Example!", preview["items"][0]["body"])
                self.assertEqual(self.store.list(), [])

            def confirm(identifier):
                return client.post(f"/api/mail/batch/{identifier}/confirm")

            client.put("/api/mail/resume?filename=second.pdf", **UPLOAD).raise_for_status()
            self.assertEqual(confirm(preview["id"]).status_code, 409)
            fresh = client.post(path + "7d").json()
            old_preview = client.post(path + "24h").json()
            self.assertEqual(confirm(fresh["id"]).json(), {"queued": 4, "skipped": 0})
            self.assertEqual(confirm(old_preview["id"]).json(), {"queued": 0, "skipped": 2})
            self.assertEqual(confirm(fresh["id"]).status_code, 409)
            self.assertEqual(len(self.store.list()), 4)
            repeated = client.post(path + "24h").json()
            self.assertIsNone(repeated["id"])
            self.assertEqual(repeated["skipped"]["duplicate_recipient"], 1)

    def test_batch_stream_reports_each_page_and_only_final_preview_can_be_confirmed(self):
        jobs = [
            replace(JOB, url=f"https://career.habr.com/vacancies/{index}", published_at=self.now)
            for index in range(1, 26)
        ]
        snapshot = VacancySnapshot(jobs, {}, ("habr",), self.now)
        self.store.save_resume("resume-en.pdf", PDF, "en")

        def inspect(job):
            number = job.url.rsplit("/", 1)[-1]
            return ApplyOptions(email=f"dev{number}@example.test",
                                telegram_url=f"https://t.me/recruiter{number}", status="checked")

        with patch.object(SmtpSettings, "from_env", return_value=SETTINGS), patch(
            "vacancies_search.application.search.SearchService.collect", return_value=snapshot,
        ), patch("vacancies_search.infrastructure.sqlite_apply.inspect_page", side_effect=inspect) as fetch:
            client = TestClient(create_app(self.db), base_url="http://localhost")
            self.addCleanup(client.close)

            def preview(channel):
                path = f"/api/{channel}/batch/preview?source=habr&age=24h"
                with client.stream("POST", path, headers={"Accept": "application/x-ndjson"}) as response:
                    response.raise_for_status()
                    self.assertEqual(response.headers["X-Accel-Buffering"], "no")
                    frames = [json.loads(line) for line in response.iter_lines()]
                self.assertEqual(frames[-1]["type"], "result")
                self.assertTrue(all(frame["type"] == "progress" and frame["total"] == 25 for frame in frames[:-1]))
                return [frame["completed"] for frame in frames[:-1]], frames[-1]["payload"]

            counts, partial = preview("mail")
            self.assertEqual(counts, list(range(25)))
            self.assertIsNone(partial["id"])
            self.assertEqual(partial["scan"]["pending"], 1)
            counts, complete = preview("mail")
            self.assertEqual(counts, [24, 25])
            self.assertTrue(complete["id"])
            self.assertEqual(len(complete["items"]), 25)
            counts, telegram = preview("telegram")
            self.assertEqual(counts, [25])
            self.assertEqual(len(telegram["items"]), 25)
            self.assertEqual(fetch.call_count, 25)
            self.assertEqual(self.store.list(), [])
