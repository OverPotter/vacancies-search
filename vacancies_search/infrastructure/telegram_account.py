from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_urlsafe
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Any, Callable

from vacancies_search.domain.mail import DeliveryError, QueuedMail
from vacancies_search.infrastructure.telegram_delivery import TelegramSettings


@dataclass
class PendingLogin:
    settings: TelegramSettings
    session: Any = field(repr=False)
    ticket: str = field(default_factory=lambda: token_urlsafe(24))
    expires_at: float = field(default_factory=lambda: time.monotonic() + 300)
    code_hash: str = field(default="", repr=False)
    stage: str = "code"


class TelegramAccount:
    def __init__(self, directory: Path):
        self.directory = directory
        self._lock = Lock()
        self._pending: PendingLogin | None = None

    def profile(self) -> dict | None:
        try:
            settings = TelegramSettings.load(self.directory)
            return settings.profile() if settings else None
        except (OSError, ValueError):
            return None

    def status(self) -> tuple[bool, str]:
        try:
            settings = TelegramSettings.load(self.directory)
            if settings:
                ready, detail = settings.status()
                if not ready:
                    return False, detail
                try:
                    asyncio.run(self._check_session(settings))
                except Exception as error:
                    from telethon import errors
                    if isinstance(error, (errors.AuthKeyUnregisteredError, errors.SessionRevokedError)):
                        settings.authorized_file.unlink(missing_ok=True)
                        return False, "Сессия Telegram недействительна. Переподключите аккаунт."
                    return False, "Не удалось проверить Telegram-сессию. Переподключите аккаунт."
                return True, ""
        except (OSError, ValueError):
            return False, "Проверьте локальную конфигурацию Telegram."
        return False, "Подключите личный аккаунт Telegram."

    async def _check_session(self, settings: TelegramSettings) -> None:
        client = settings._client()
        try:
            await client.connect()
            if not await client.is_user_authorized():
                raise ValueError("unauthorized")
            await client.get_me()
        finally:
            with suppress(Exception):
                await client.disconnect()

    def send(self, mail: QueuedMail, bind_recipient: Callable[[QueuedMail, int], bool]) -> None:
        settings = TelegramSettings.load(self.directory)
        if not settings:
            raise DeliveryError("failed", "Сначала подключите Telegram.")
        settings.send(mail, bind_recipient)

    def delivery_ready(self) -> bool:
        try:
            settings = TelegramSettings.load(self.directory)
            return bool(settings and settings.status()[0])
        except (OSError, ValueError):
            return False

    def disconnect(self) -> None:
        self._pending = None
        telegram_dir = self.directory / "telegram"
        for path in (
            telegram_dir / "applicant.session",
            telegram_dir / "applicant.authorized",
            telegram_dir / "applicant.pause",
            telegram_dir / "applicant.lock",
        ):
            path.unlink(missing_ok=True)

    @asynccontextmanager
    async def _client(self, pending: PendingLogin):
        from telethon import errors

        client = pending.settings._client(pending.session)
        try:
            await asyncio.wait_for(client.connect(), timeout=20)
            yield client
        except errors.PhoneCodeInvalidError as error:
            raise ValueError("Код входа неверный. Проверьте его и повторите.") from error
        except errors.PhoneCodeExpiredError as error:
            self._pending = None
            raise ValueError("Срок действия кода истёк. Запросите новый.") from error
        except errors.PasswordHashInvalidError as error:
            raise ValueError("Пароль двухэтапной проверки неверный.") from error
        except errors.FloodWaitError as error:
            raise ValueError(f"Telegram попросил подождать {error.seconds} сек.") from error
        except (errors.RPCError, OSError, asyncio.TimeoutError) as error:
            raise ValueError("Telegram не подтвердил вход. Проверьте данные и соединение.") from error
        finally:
            with suppress(Exception):
                await client.disconnect()

    def request_code(self, api_id: str = "", api_hash: str = "", phone: str = "") -> dict:
        from telethon.sessions import MemorySession

        if not api_id and not api_hash:
            env_api_id = os.getenv("VACANCIES_TELEGRAM_API_ID", "").strip()
            env_api_hash = os.getenv("VACANCIES_TELEGRAM_API_HASH", "").strip()
            env_phone = os.getenv("VACANCIES_TELEGRAM_PHONE", "").strip()
            settings = TelegramSettings.from_values(self.directory, env_api_id, env_api_hash,
                                                    phone or env_phone)
        else:
            settings = TelegramSettings.from_values(self.directory, api_id, api_hash, phone)
        if settings is None:
            raise ValueError("Настройте VACANCIES_TELEGRAM_API_ID и VACANCIES_TELEGRAM_API_HASH в env и укажите номер телефона.")
        with self._lock:
            if self.profile():
                ready, _ = self.status()
                if ready:
                    raise ValueError("Личный аккаунт Telegram уже подключён.")
            pending = PendingLogin(settings, MemorySession())
            asyncio.run(self._request(pending))
            self._pending = pending
            return {"stage": pending.stage, "ticket": pending.ticket}

    async def _request(self, pending: PendingLogin) -> None:
        async with self._client(pending) as client:
            response = await asyncio.wait_for(client.send_code_request(pending.settings.phone), timeout=20)
            pending.code_hash = getattr(response, "phone_code_hash", "")
            if not pending.code_hash:
                raise ValueError("Telegram не выдал код для входа.")

    def verify(self, ticket: str, stage: str, secret: str) -> dict:
        with self._lock:
            pending = self._pending
            if pending is None or pending.ticket != ticket or pending.stage != stage:
                raise ValueError("Начните подключение заново.")
            if pending.expires_at <= time.monotonic():
                self._pending = None
                raise ValueError("Вход устарел. Запросите новый код.")
            me = asyncio.run(self._verify(pending, secret))
            if pending.stage == "password" and me is None:
                return {"stage": pending.stage, "ticket": ticket}
            with pending.settings.lock():
                self._activate(pending, me)
            self._pending = None
            return {"stage": "connected"}

    async def _verify(self, pending: PendingLogin, secret: str):
        from telethon import errors

        async with self._client(pending) as client:
            try:
                operation = (
                    client.sign_in(password=secret) if pending.stage == "password"
                    else client.sign_in(pending.settings.phone, secret, phone_code_hash=pending.code_hash)
                )
                await asyncio.wait_for(operation, timeout=20)
            except errors.SessionPasswordNeededError:
                pending.stage = "password"
                return None
            me = await asyncio.wait_for(client.get_me(), timeout=20)
            if me is None:
                raise ValueError("Telegram не подтвердил профиль после входа.")
            return me

    def _activate(self, pending: PendingLogin, me) -> None:
        from telethon.sessions import SQLiteSession

        settings = pending.settings
        session = pending.session
        if not me or me.bot or me.phone != settings.phone.removeprefix("+") or not session.auth_key:
            raise ValueError("Telegram не подтвердил сессию указанного личного аккаунта.")
        if self.profile():
            raise ValueError("Личный аккаунт Telegram уже подключён другим процессом.")
        with NamedTemporaryFile(dir=settings.session.parent, suffix=".session", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            stored = SQLiteSession(str(temporary))
            try:
                stored.set_dc(session.dc_id, session.server_address, session.port)
                stored.auth_key = session.auth_key
                stored.save()
            finally:
                stored.close()
            temporary.replace(settings.session.with_suffix(".session"))
            settings.save()
            settings.authorize(me)
        finally:
            temporary.unlink(missing_ok=True)
