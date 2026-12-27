from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from getpass import getpass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from vacancies_search.domain.mail import DeliveryError, QueuedMail
from vacancies_search.domain.telegram import TELEGRAM_BOT_APPLICATION


TELEGRAM_USERNAME_ALIASES = {"oksana_sourcer": "oksana_sunn"}


def write_private(path: Path, text: str) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(text)
        temporary.replace(path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class TelegramSettings:
    api_id: int
    api_hash: str = field(repr=False)
    phone: str = field(repr=False)
    session: Path

    @classmethod
    def from_env(cls, directory: Path):
        raw_id = os.getenv("VACANCIES_TELEGRAM_API_ID", "").strip()
        api_hash = os.getenv("VACANCIES_TELEGRAM_API_HASH", "").strip()
        phone = os.getenv("VACANCIES_TELEGRAM_PHONE", "").strip()
        if not (raw_id or api_hash or phone):
            return None
        return cls.from_values(directory, raw_id, api_hash, phone)

    @classmethod
    def from_values(cls, directory: Path, api_id: str, api_hash: str, phone: str):
        api_id, api_hash, phone = api_id.strip(), api_hash.strip(), phone.strip()
        if not (re.fullmatch(r"[0-9]{1,10}", api_id) and 0 < int(api_id) < 2**31
                and re.fullmatch(r"[a-fA-F0-9]{32}", api_hash) and re.fullmatch(r"\+[1-9][0-9]{6,14}", phone)):
            raise ValueError("Укажите Telegram API ID, API Hash и номер с кодом страны.")
        return cls(int(api_id), api_hash, phone, directory / "telegram" / "applicant")

    @classmethod
    def load(cls, directory: Path):
        try:
            config = json.loads((directory / "telegram" / "config.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls.from_env(directory)
        if not isinstance(config, dict):
            raise ValueError("Локальная конфигурация Telegram повреждена.")
        return cls.from_values(directory, str(config.get("api_id", "")),
                               str(config.get("api_hash", "")), str(config.get("phone", "")))

    def save(self) -> None:
        write_private(self.session.parent / "config.json", json.dumps({
            "api_id": self.api_id, "api_hash": self.api_hash, "phone": self.phone,
        }))

    @property
    def authorized_file(self) -> Path:
        return self.session.with_suffix(".authorized")

    @property
    def pause_file(self) -> Path:
        return self.session.with_suffix(".pause")

    def account_id(self) -> int | None:
        account = self.profile()
        return account["id"] if account else None

    def profile(self) -> dict | None:
        fingerprint = hashlib.sha256(self.phone.encode("ascii")).hexdigest()
        try:
            lines = self.authorized_file.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return None
        if not self.session.with_suffix(".session").is_file() or len(lines) < 2:
            return None
        account, saved = lines[:2]
        if not account.isdecimal() or saved != fingerprint:
            return None
        extra = json.loads(lines[2]) if len(lines) == 3 else {}
        return {"id": int(account), "name": extra.get("name", ""), "username": extra.get("username", ""),
                "phone_tail": self.phone[-4:]}

    def _mark_authorized(self, account_id: int, name: str = "", username: str = "") -> None:
        fingerprint = hashlib.sha256(self.phone.encode("ascii")).hexdigest()
        profile = json.dumps({"name": name, "username": username}, ensure_ascii=False)
        write_private(self.authorized_file, f"{account_id}\n{fingerprint}\n{profile}")

    def authorize(self, me) -> None:
        if not me or me.bot or me.phone != self.phone.removeprefix("+"):
            raise ValueError("Сессия должна принадлежать указанному личному аккаунту Telegram.")
        name = " ".join(filter(None, (me.first_name, me.last_name)))
        self._mark_authorized(me.id, name, me.username or "")

    def status(self) -> tuple[bool, str]:
        if self.account_id() is None:
            return False, "Подключите личный аккаунт Telegram."
        try:
            paused_until = self.pause_file.read_text().strip()
        except FileNotFoundError:
            return True, ""
        if paused_until == "restricted":
            return False, "Telegram ограничил отправку. Проверьте аккаунт и повторите вход."
        if paused_until.isdecimal() and int(paused_until) > time.time():
            remaining = int(paused_until) - int(time.time())
            return False, f"Telegram попросил подождать ещё {remaining} сек."
        return True, ""

    @contextmanager
    def lock(self):
        import fcntl

        self.session.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.session.parent.chmod(0o700)
        with self.session.with_suffix(".lock").open("a") as handle:
            deadline = time.monotonic() + 30
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as error:
                    if time.monotonic() >= deadline:
                        raise ValueError("Сессия Telegram занята отправкой. Повторите переподключение через несколько секунд.") from error
                    time.sleep(0.25)
            yield

    def _client(self, session=None):
        from telethon import TelegramClient

        return TelegramClient(
            str(self.session) if session is None else session, self.api_id, self.api_hash,
            request_retries=0, connection_retries=1, flood_sleep_threshold=0, receive_updates=False,
        )

    def send(self, mail: QueuedMail, bind_recipient: Callable[[QueuedMail, int], bool]) -> None:
        try:
            with self.lock():
                asyncio.run(self._send(mail, bind_recipient))
        except (ValueError, ModuleNotFoundError) as error:
            raise DeliveryError("failed", str(error)) from error

    async def _send(self, mail: QueuedMail, bind_recipient: Callable[[QueuedMail, int], bool]) -> None:
        from telethon import errors, types

        client = self._client()
        submitting = False
        try:
            ready, reason = self.status()
            if not ready:
                raise DeliveryError("failed", reason)
            await asyncio.wait_for(client.connect(), timeout=20)
            if not await asyncio.wait_for(client.is_user_authorized(), timeout=20):
                self.authorized_file.unlink(missing_ok=True)
                raise DeliveryError("failed", "Сессия истекла. Подключите аккаунт Telegram заново.")
            try:
                recipient = mail.recipient.removeprefix("@").casefold()
                try:
                    entity = await asyncio.wait_for(client.get_entity(mail.recipient), timeout=20)
                except (errors.UsernameNotOccupiedError, errors.UsernameInvalidError):
                    alias = TELEGRAM_USERNAME_ALIASES.get(recipient)
                    if not alias:
                        raise
                    entity = await asyncio.wait_for(client.get_entity(alias), timeout=20)
            except ValueError as error:
                raise DeliveryError("failed", "Telegram не нашёл этот контакт. Проверьте адрес в вакансии.") from error
            account_id = self.account_id()
            me = await asyncio.wait_for(client.get_me(), timeout=20)
            if not me or me.id != account_id or me.bot or me.phone != self.phone.removeprefix("+"):
                self.authorized_file.unlink(missing_ok=True)
                raise DeliveryError("failed", "Сессия принадлежит другому аккаунту. Проверьте подключение.")
            if not isinstance(entity, types.User) or entity.id == account_id:
                raise DeliveryError("failed", "Для отклика укажите личный Telegram рекрутера.")
            if entity.bot:
                raise DeliveryError("failed", TELEGRAM_BOT_APPLICATION)
            if not mail.resume:
                raise DeliveryError("failed", "Для Telegram не загружено резюме PDF.")
            if not bind_recipient(mail, entity.id):
                raise DeliveryError("cancelled", "Для этого пользователя уже есть отклик Telegram.")
            stream = io.BytesIO(mail.resume.content)
            stream.name = mail.resume.name
            submitting = True
            message = await asyncio.wait_for(
                client.send_file(entity, stream, caption=mail.body, force_document=True,
                                 mime_type="application/pdf", parse_mode=None),
                timeout=60,
            )
            if not getattr(message, "id", None):
                raise DeliveryError("uncertain", "Telegram не подтвердил отправку. Проверьте историю чата.")
        except errors.FloodWaitError as error:
            self.pause_file.write_text(str(int(time.time()) + error.seconds), encoding="utf-8")
            raise DeliveryError("failed", f"Telegram ограничил отправку на {error.seconds} сек.") from error
        except errors.PeerFloodError as error:
            self.pause_file.write_text("restricted", encoding="utf-8")
            raise DeliveryError("failed", "Telegram ограничил отправку новых сообщений.") from error
        except (errors.AuthKeyUnregisteredError, errors.SessionRevokedError) as error:
            self.authorized_file.unlink(missing_ok=True)
            raise DeliveryError("failed", "Сессия истекла. Подключите аккаунт Telegram заново.") from error
        except (errors.UsernameNotOccupiedError, errors.UsernameInvalidError) as error:
            raise DeliveryError("failed", "Telegram не нашёл этот контакт. Проверьте адрес в вакансии.") from error
        except (errors.UserPrivacyRestrictedError, errors.ChatWriteForbiddenError) as error:
            raise DeliveryError("failed", "Telegram не разрешил написать этому получателю.") from error
        except DeliveryError:
            raise
        except Exception as error:
            if submitting:
                raise DeliveryError("uncertain", "Отправка не подтверждена. Проверьте историю чата.") from error
            raise DeliveryError("failed", "Не удалось подключиться к Telegram или найти получателя.") from error
        finally:
            with suppress(Exception):
                await client.disconnect()

    def login(self) -> None:
        try:
            with self.lock():
                session_file = self.session.with_suffix(".session")
                session_file.touch(mode=0o600, exist_ok=True)
                session_file.chmod(0o600)
                asyncio.run(self._login())
        except ModuleNotFoundError as error:
            raise ValueError("Установите зависимости: pip install '.[telegram]'") from error

    async def _login(self) -> None:
        from telethon import errors

        client = self._client()
        try:
            await client.connect()
            if not await client.is_user_authorized():
                code = await client.send_code_request(self.phone)
                try:
                    await client.sign_in(self.phone, getpass("Код входа Telegram: "), phone_code_hash=code.phone_code_hash)
                except errors.SessionPasswordNeededError:
                    await client.sign_in(password=getpass("Пароль двухэтапной проверки Telegram: "))
            self.authorize(await client.get_me())
            if self.pause_file.is_file() and self.pause_file.read_text().strip() == "restricted":
                self.pause_file.unlink()
            print("Личный аккаунт Telegram подключён.")
        except (errors.RPCError, OSError) as error:
            raise ValueError("Telegram не подтвердил вход. Проверьте данные и повторите попытку.") from error
        finally:
            with suppress(Exception):
                await client.disconnect()
