from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from vacancies_search.application.mail_worker import deliver_next
from vacancies_search.application.search import VacancySnapshot
from vacancies_search.domain.models import Job
from vacancies_search.domain.telegram import (
    published_telegram_url, published_telegram_username, telegram_contact_url, telegram_username,
    valid_telegram_caption,
)
from vacancies_search.infrastructure.apply_pages import direct_options
from vacancies_search.infrastructure.smtp_delivery import SmtpSettings
from vacancies_search.infrastructure.sqlite_applications import SqliteApplications
from vacancies_search.infrastructure.sqlite_mail import SqliteMail
from vacancies_search.infrastructure.telegram_delivery import TelegramSettings
from vacancies_search.presentation.http_api import create_app


PDF = b"%PDF-1.4\n%%EOF\n"
JOB = Job("telegram:job_python", "Python Developer", "Example", "https://t.me/job_python/10",
          "Контакты:\n@Hiring_Name (https://t.me/Hiring_Name)\n"
          "По вопросам размещения вакансий пишите @Channel_Admin")
COLLEAGUE = replace(JOB, url="https://t.me/job_python/11",
                    description="Резюме: https://telegram.me/Other_Recruiter")
PYTHON_CHANNEL_JOB = replace(
    JOB, source="telegram:python_vakansii_jobs", url="https://t.me/python_vakansii_jobs/12",
    description="💬 Резюме отправлять @recruiter_name\n"
                "⚠️ Если просят прислать код, обязательно пишите в поддержку. (https://t.me/channel_support)",
)


class TelegramApplicationsTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.db = self.directory / "cache.sqlite3"
        self.journal = SqliteApplications(self.db)
        self.email = SqliteMail(self.db)
        self.telegram = SqliteMail(self.db, "telegram")
        self.email.save_resume("resume.pdf", PDF)
        self.now = datetime.now(timezone.utc)

    def test_extracts_only_explicit_contacts_and_keeps_email(self):
        self.assertEqual(published_telegram_username(JOB.description), "hiring_name")
        self.assertEqual(direct_options(COLLEAGUE).telegram_url, "https://t.me/other_recruiter")
        fallback = replace(JOB, description="Контакты: person@example.test")
        self.assertEqual(direct_options(fallback).email, "person@example.test")
        self.assertEqual(direct_options(fallback).telegram_url, "")
        for text in ("Резюме: @first_name и @other_name", "Новости канала @job_python",
                     "Контакт: https://t.me/job_python/10", "Пишите @example.org"):
            self.assertEqual(published_telegram_username(text), "")
        self.assertEqual(direct_options(PYTHON_CHANNEL_JOB).telegram_url, "https://t.me/recruiter_name")
        for value in ("https://t.me/+invite", "https://t.me.evil.test/Recruiter", "https://t.me/share"):
            self.assertEqual(telegram_username(value), "")
        self.assertFalse(valid_telegram_caption("😀" * 513))

    def test_preserves_bot_deep_link_and_ignores_social_handles(self):
        description = "Откликнуться сюда: https://t.me/topselection_hr_bot?start=v86_r1527968164"
        self.assertEqual(published_telegram_url(description),
                         "https://t.me/topselection_hr_bot?start=v86_r1527968164")
        self.assertEqual(published_telegram_username(description), "topselection_hr_bot")
        self.assertEqual(telegram_contact_url("https://t.me/topselection_hr_bot?start=v86_r1527968164"),
                         "https://t.me/topselection_hr_bot?start=v86_r1527968164")
        self.assertEqual(published_telegram_url("Instagram @lifeatholidu. Apply online on our career page!"), "")
        self.assertEqual(published_telegram_url(
            "All recruiting email communications come from the @cresta.ai domain."), "")

    def test_preview_offline_and_confirm_only_with_personal_session(self):
        one = replace(JOB, published_at=self.now - timedelta(hours=1))
        two = replace(COLLEAGUE, published_at=self.now - timedelta(hours=2))
        duplicate = replace(JOB, url="https://t.me/job_python/12", published_at=self.now - timedelta(hours=3))
        email_only = replace(JOB, url="https://t.me/job_python/13", application_email="jobs@example.test",
                             description="", published_at=self.now - timedelta(hours=4))
        reported = replace(PYTHON_CHANNEL_JOB, published_at=self.now - timedelta(hours=5))
        snapshot = VacancySnapshot([one, two, duplicate, email_only, reported], {},
                                   ("telegram:job_python", "telegram:python_vakansii_jobs"), self.now)
        source = SimpleNamespace(collect=lambda _: snapshot)
        settings = SimpleNamespace(status=lambda: (False, "Authenticate first"))
        with patch.object(TelegramSettings, "from_env", return_value=settings), patch.object(
            SmtpSettings, "from_env", return_value=None,
        ):
            app = create_app(self.db, service_factory=lambda _: source)
            client = TestClient(app, base_url="http://localhost")
            path = "/api/telegram/batch/preview?keyword=Python&age=24h"
            search = client.post("/api/refresh?keyword=Python").json()
            preview = client.post(path).json()
            self.assertEqual(preview["fetched_at"], search["fetched_at"])
            self.assertEqual([item["recipient"] for item in preview["items"]],
                             ["@hiring_name", "@other_recruiter", "@recruiter_name"])
            body = preview["items"][0]["body"]
            self.assertTrue(body.startswith("Добрый день!\n\nПишу вам по поводу открытой вакансии «Python Developer»."))
            self.assertTrue(body.endswith("С уважением,\nАртур"))
            self.assertEqual(preview["skipped"]["duplicate_recipient"], 1)
            self.assertEqual(preview["skipped"]["no_telegram"], 1)
            confirm = f"/api/telegram/batch/{preview['id']}/confirm"
            self.assertEqual(client.post(confirm).status_code, 503)
            settings.status = lambda: (True, "")
            self.assertTrue(client.get("/api/telegram").json()["ready"])
            self.assertEqual(client.post(confirm).json(), {"queued": 3, "skipped": 0})
            self.assertEqual(client.post(confirm).status_code, 409)
            self.assertFalse(self.email.list())
            items = client.get("/api/telegram").json()["items"]
            self.assertCountEqual([item["url"] for item in items], [one.url, two.url, reported.url])
            payload = dict(url="https://t.me/job_python/77", title="Another vacancy",
                           recipient="https://t.me/HiRiNg_NaMe", subject="Subject", body="Text")
            self.assertEqual(client.post("/api/telegram", json=payload).status_code, 409)
            self.assertIsNone(self.email.claim(datetime.now(timezone.utc)))

    def test_second_channel_and_new_handle_do_not_duplicate_sent_contact(self):
        first = self.telegram.enqueue(JOB, "@hiring_name", "Subject", "Body", self.now)
        self.assertIsNotNone(first)
        self.assertIsNone(self.email.enqueue(JOB, "jobs@example.test", "Subject", "Body", self.now))
        mail = self.telegram.claim(self.now)
        self.assertTrue(self.telegram.bind_telegram_recipient(mail, 123))
        self.telegram.finish(mail, "sent")
        self.assertEqual(self.journal.list()[0].channel, "telegram")
        self.assertIsNotNone(self.telegram.enqueue(COLLEAGUE, "@different_alias", "Subject", "Body", self.now))
        alias = self.telegram.claim(self.now)
        self.assertFalse(self.telegram.bind_telegram_recipient(alias, 123))
        self.assertEqual(alias.resume.content, PDF)

    def test_send_pdf_caption_and_record_success_with_mocked_telegram(self):
        try:
            from telethon import errors, types
        except ModuleNotFoundError:
            self.skipTest("Установите extra telegram")
        session = self.directory / "applicant"
        session.with_suffix(".session").touch()
        settings = TelegramSettings(1, "a" * 32, "+12025550123", session)
        settings._mark_authorized(987)
        self.assertFalse(replace(settings, phone="+12025550124").status()[0])
        client = SimpleNamespace(
            connect=AsyncMock(), disconnect=AsyncMock(), is_user_authorized=AsyncMock(return_value=True),
            get_entity=AsyncMock(return_value=types.User(id=123)), send_file=AsyncMock(return_value=SimpleNamespace(id=5)),
            get_me=AsyncMock(return_value=types.User(id=987, phone="12025550123")),
        )
        self.telegram.enqueue(JOB, "@hiring_name", "Subject", "Текст отклика", self.now)
        deliver = lambda mail: settings.send(mail, self.telegram.bind_telegram_recipient)
        with patch.object(TelegramSettings, "_client", return_value=client):
            self.assertTrue(deliver_next(self.telegram, deliver, self.now))
            entity, attachment = client.send_file.call_args.args
            self.assertEqual(entity.id, 123)
            self.assertEqual(attachment.name, "resume.pdf")
            self.assertEqual(attachment.read(), PDF)
            self.assertEqual(client.send_file.call_args.kwargs["caption"], "Текст отклика")
            self.assertEqual(self.journal.list()[0].channel, "telegram")
            sent = self.telegram.list()[0]
            self.assertEqual(sent["status"], "sent")
            self.assertEqual(sent["url"], JOB.url)

            self.telegram.enqueue(COLLEAGUE, "@other_recruiter", "Subject", "Body", self.now)
            client.get_entity.return_value = types.User(id=124)
            client.send_file.side_effect = errors.FloodWaitError(request=None, capture=60)
            self.assertTrue(deliver_next(self.telegram, deliver, self.now))
            self.assertFalse(settings.status()[0])
            self.assertEqual(self.telegram.list()[0]["status"], "failed")

    def test_personal_account_does_not_send_pdf_to_a_bot(self):
        try:
            from telethon import types
        except ModuleNotFoundError:
            self.skipTest("Установите extra telegram")
        session = self.directory / "bot-recipient"
        session.with_suffix(".session").touch()
        settings = TelegramSettings(1, "a" * 32, "+12025550123", session)
        settings._mark_authorized(987)
        client = SimpleNamespace(
            connect=AsyncMock(), disconnect=AsyncMock(), is_user_authorized=AsyncMock(return_value=True),
            get_entity=AsyncMock(return_value=types.User(id=123, bot=True)),
            get_me=AsyncMock(return_value=types.User(id=987, phone="12025550123")),
            send_file=AsyncMock(),
        )
        self.telegram.enqueue(JOB, "@topselection_hr_bot", "Subject", "Body", self.now)
        deliver = lambda mail: settings.send(mail, self.telegram.bind_telegram_recipient)
        with patch.object(TelegramSettings, "_client", return_value=client):
            self.assertTrue(deliver_next(self.telegram, deliver, self.now))
        sent = self.telegram.list()[0]
        self.assertEqual(sent["status"], "failed")
        self.assertIn("нажмите Start", sent["error"])
        client.send_file.assert_not_called()
