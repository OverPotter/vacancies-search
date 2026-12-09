import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from vacancies_search.infrastructure.telegram_delivery import TelegramSettings
from vacancies_search.presentation.http_api import create_app


class TelegramAuthTests(TestCase):
    def test_browser_login_two_factor_and_restart_reuses_session(self):
        try:
            from telethon import errors, types
        except ModuleNotFoundError:
            self.skipTest("Установите extra telegram")

        phone = "+12025550123"
        api_hash = "a" * 32
        code = "654321"
        password = "test-two-factor-password"
        sent = []

        def fake_client(settings, session):
            class Client:
                async def connect(self):
                    session.set_dc(1, "192.0.2.1", 443)
                    session.auth_key = SimpleNamespace(key=b"a" * 256)

                async def disconnect(self):
                    pass

                async def send_code_request(self, number):
                    sent.append(number)
                    return SimpleNamespace(phone_code_hash="temporary-challenge")

                async def sign_in(self, *args, **kwargs):
                    if "password" not in kwargs:
                        if args != (phone, code) or kwargs["phone_code_hash"] != "temporary-challenge":
                            raise errors.PhoneCodeInvalidError(None)
                        raise errors.SessionPasswordNeededError(None)
                    if kwargs["password"] != password:
                        raise errors.PasswordHashInvalidError(None)

                async def get_me(self):
                    return types.User(id=123, first_name="Тест", last_name="Тестовый",
                                      username="fixture_test", phone=phone[1:])

            return Client()

        env = dict.fromkeys(("VACANCIES_TELEGRAM_API_ID", "VACANCIES_TELEGRAM_API_HASH",
                             "VACANCIES_TELEGRAM_PHONE", "VACANCIES_SMTP_HOST"), "")
        with TemporaryDirectory() as temp, patch.dict(os.environ, env), patch.object(
            TelegramSettings, "_client", fake_client,
        ):
            directory = Path(temp)
            db = directory / "cache.sqlite3"
            client = TestClient(create_app(db), base_url="http://localhost")
            base = "/api/telegram/auth"
            credentials = {"api_id": "1", "api_hash": api_hash, "phone": phone}
            denied = client.post(base + "/request-code", json=credentials, headers={"Origin": "https://example.test"})
            self.assertEqual(denied.status_code, 403)
            invalid = client.post(base + "/request-code", json={**credentials, "api_hash": password})
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn(password, invalid.text)
            start = client.post(base + "/request-code", json=credentials)
            self.assertEqual(start.status_code, 200, start.text)
            self.assertEqual(start.json()["stage"], "code")
            self.assertEqual(sent, [phone])
            self.assertIsNone(TelegramSettings.load(directory))
            ticket = start.json()["ticket"]
            denied = client.post(base + "/verify-code", json={"ticket": "a" * 32, "code": code})
            self.assertEqual(denied.status_code, 422)
            rejected = client.post(base + "/verify-code", json={"ticket": ticket, "code": "111111"})
            self.assertEqual(rejected.status_code, 422)
            two_factor = client.post(base + "/verify-code", json={"ticket": ticket, "code": code})
            self.assertEqual(two_factor.json(), {"stage": "password", "ticket": ticket})
            self.assertIsNone(TelegramSettings.load(directory))
            result = client.post(base + "/verify-password", json={"ticket": ticket, "password": password})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json(), {"stage": "connected"})

            settings = TelegramSettings.load(directory)
            session = settings.session.with_suffix(".session")
            config = session.parent / "config.json"
            for file in (session, config, settings.authorized_file):
                self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
                contents = file.read_bytes()
                self.assertNotIn(password.encode(), contents)
                self.assertNotIn(code.encode(), contents)
            with closing(sqlite3.connect(session)) as saved:
                self.assertEqual(saved.execute("SELECT auth_key FROM sessions").fetchone()[0], b"a" * 256)

            restarted = TestClient(create_app(db), base_url="http://localhost")
            restored = restarted.get(base)
            self.assertEqual(restored.headers.get("cache-control"), "no-store")
            self.assertEqual(restored.json()["profile"]["username"], "fixture_test")
            self.assertEqual(restored.json()["profile"]["phone_tail"], phone[-4:])
            self.assertNotIn(phone, restored.text)
            self.assertNotIn(api_hash, restored.text)
            self.assertTrue(restored.json()["ready"])
            self.assertTrue(restarted.get("/api/telegram").json()["ready"])
            refused = restarted.post(base + "/request-code", json=credentials)
            self.assertEqual(refused.status_code, 422)
            self.assertEqual(sent, [phone])
