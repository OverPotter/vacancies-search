from __future__ import annotations

import re
import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from typing import Iterable, Optional
from urllib.parse import urlsplit

from vacancies_search.domain.apply import https_url
from vacancies_search.domain.models import AGE_WINDOWS, Job, SearchRequest
from vacancies_search.domain.policies import detect_work_mode, detect_work_modes
from vacancies_search.domain.telegram import published_telegram_url, telegram_contact_url, telegram_username
from .http import open_url
from .telegram_delivery import TelegramSettings
from .normalization import clean_text, mailto_address, parse_datetime


MAX_PAGES = 3
JOB_SIGNALS = re.compile(
    r"#вакансия\b|(?:^|\n)(?:📑\s*)?вакансия\s|формат(?: работы)?:|"
    r"чем предстоит заниматься|откликнуться|(?:^|\n)(?:требуется|hiring)\s|"
    r"(?:^|\n)(?:job description:|📌\s*apply for position)",
    re.IGNORECASE,
)
NON_VACANCY = re.compile(
    r"\bpinned\b|\bпромокод\w*\b|\bоткрытый урок\b|\bбесплатный вебинар\b|"
    r"отобранные удаленные вакансии по ссылке",
    re.IGNORECASE,
)
FORMAT_LINE = re.compile(r"^(?:формат(?: работы)?|локация|гео)\s*:", re.IGNORECASE)
LOCATION_LINE = re.compile(r"^(?:локация|гео|местоположение|город|location)\s*:\s*(.+)", re.IGNORECASE)
COMPANY_LINE = re.compile(r"^(?:(?:компания|company name)\s*:\s*|🏢\s*)(.+)", re.IGNORECASE)
TAG_LINE = re.compile(r"^(?:\d+\s+)?#")
TITLE_PREFIX = re.compile(r"^(?:📑\s*)?(?:вакансия\s*[:—-]?|требуется)\s+", re.IGNORECASE)
APPLY_LINK = re.compile(r"(?:откликнуться\s+(?:тут|здесь|по ссылке)|job description & apply|apply for position)", re.IGNORECASE)
PART_TIME = re.compile(r"\b(?:part[ -]time|подработк\w*|(?:частичн\w*|неполн\w*)\s+занятость|"
                       r"неповн\w*\s+зайнятість|\d+\s*(?:h(?:ours?|rs?)?|час\w*|год\w*)\s*(?:per week|/week|в неделю|на тиждень))\b", re.I)
HOURLY = re.compile(r"\b(?:hourly rate|hourly pay|почасов\w*|погодинн\w*|per hour)\b", re.I)
FIXED = re.compile(r"\b(?:fixed[ -](?:price|budget)|фиксированн\w*\s+(?:оплат\w*|бюджет\w*)|за проект)\b", re.I)
PROJECT = re.compile(r"\b(?:paid projects?|project (?:overview|details)|разов\w*\s+(?:заказ|работ|задач|проект)\w*|"
                     r"проектн\w*\s+(?:работ\w*|занятость)|одноразов\w*\s+(?:проєкт|завдан)\w*)\b", re.I)
OFFERS_SERVICES = re.compile(r"(?im)^(?:\W*#(?:резюме|ищуработу)\b|\W*(?:предлагаю свои услуги|шукаю роботу|"
                            r"ищу (?:работу|заказы|подработку)|available for work)\b)")
FULL_TIME = re.compile(r"\b(?:full[ -]time|полн\w*\s+занятость|повн\w*\s+зайнятість)\b", re.I)
CONTACT = re.compile(r"\b(?:contact|send (?:me )?(?:a )?dm|контакт\w*|отклик\w*|\w*відгук\w*|"
                     r"личн\w* сообщения|особисті повідомлення)\b", re.I)
BUDGET_LINE = re.compile(r"(?im)^\W*(?:бюджет|оплата|payment|budget|hourly rate)\s*[:—-]\s*(.+)")
DURATION_LINE = re.compile(r"(?im)^[^\w\n]*(?:срок(?: выполнения)?|термін виконання|estimated completion time|"
                           r"delivery time|project duration)\s*[:—-]\s*(.+)")


@dataclass
class _Post:
    identifier: str
    parts: list[str] = field(default_factory=list)
    published_at: Optional[datetime] = None
    apply_links: set[str] = field(default_factory=set)


class _PreviewParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.posts: list[_Post] = []
        self.before = ""
        self._current: Optional[_Post] = None
        self._depth = 0
        self._text_depth = 0
        self._contact_link = ""
        self._link_href = ""
        self._link_start = 0

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        classes = (values.get("class") or "").split()

        if tag == "a" and "js-messages_more" in classes:
            self.before = values.get("data-before") or ""

        if tag == "div":
            self._depth += 1
            if "tgme_widget_message" in classes and values.get("data-post"):
                self._finish()
                self._current = _Post(values["data-post"])
            elif self._current and "tgme_widget_message_text" in classes:
                self._text_depth = self._depth

        if self._current is not None:
            href = values.get("href") or ""
            if tag == "a" and self._text_depth:
                self._link_href = unescape(href)
                self._contact_link = mailto_address(href)
                if href.startswith(("https://t.me/", "https://telegram.me/")):
                    self._contact_link = telegram_contact_url(unescape(href)) or self._contact_link
                self._link_start = len(self._current.parts)
            if tag in {"br", "p", "li"} and self._text_depth:
                self._current.parts.append("\n")
            if tag == "time" and "time" in classes:
                self._current.published_at = parse_datetime(values.get("datetime"))

    def handle_endtag(self, tag):
        if tag == "a" and self._current and self._link_href:
            label = "".join(self._current.parts[self._link_start:])
            prefix = "".join(self._current.parts[:self._link_start]).rsplit("\n", 1)[-1]
            if any(APPLY_LINK.fullmatch(re.sub(r"^\W+|\W+$", "", clean_text(value)))
                   for value in (label, prefix + label)):
                if target := https_url(self._link_href):
                    self._current.apply_links.add(target)
            if self._contact_link and self._contact_link.casefold() not in label.casefold():
                self._current.parts.append(f" ({self._contact_link})")
            self._contact_link = ""
            self._link_href = ""
        if tag == "div":
            if self._text_depth == self._depth:
                self._text_depth = 0
            self._depth -= 1

    def handle_data(self, data):
        if self._current and self._text_depth:
            self._current.parts.append(data)

    def close(self):
        super().close()
        self._finish()

    def _finish(self):
        if self._current is not None:
            self.posts.append(self._current)
        self._current = None
        self._text_depth = 0
        self._contact_link = ""
        self._link_href = ""


class TelegramSource:
    def __init__(self, channel: str):
        value = channel.strip()
        if value.startswith("https://"):
            url = urlsplit(value)
            if url.netloc != "t.me" or url.query or url.fragment:
                raise ValueError(f"ожидалась ссылка https://t.me/CHANNEL: {channel!r}")
            value = url.path.removeprefix("/s/").strip("/")
        value = value.removeprefix("@").lower()
        if not re.fullmatch(r"[a-z0-9_]{3,32}", value):
            raise ValueError(f"некорректный публичный Telegram-канал: {channel!r}")
        self.channel = value
        self.name = f"telegram:{value}"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        url = f"https://t.me/s/{self.channel}"
        before = ""
        seen = set()
        now = datetime.now(timezone.utc)
        oldest = now - timedelta(hours=AGE_WINDOWS.get(request.age, 168))
        for _ in range(MAX_PAGES):
            with open_url(url + (f"?before={before}" if before else "")) as response:
                parser = _PreviewParser()
                parser.feed(response.read().decode("utf-8", "replace"))
                parser.close()

            if not parser.posts and not before:
                raise ValueError("публичная страница не содержит сообщений")
            for post in parser.posts:
                channel, _, number = post.identifier.partition("/")
                if channel.lower() != self.channel or not number.isdecimal() or number in seen:
                    continue
                seen.add(number)
                if job := self._job(post, number, request):
                    yield job
            if not parser.before.isdecimal() or parser.before == before:
                return
            if request.age != "all" and any(post.published_at and post.published_at <= oldest for post in parser.posts):
                return
            before = parser.before

    def _job(self, post: _Post, number: str, request: SearchRequest = SearchRequest()) -> Optional[Job]:
        lines = [text for raw in "".join(post.parts).splitlines() if (text := clean_text(raw))]
        text = "\n".join(lines)
        if not lines or NON_VACANCY.search(text):
            return None
        if request.keywords and not any(keyword.casefold() in text.casefold() for keyword in request.keywords):
            return None
        if not request.keywords and not JOB_SIGNALS.search(text):
            return None

        content = [line for line in lines if not TAG_LINE.match(line)]
        if not content:
            return None
        company = ""
        title = content[0]
        if self.channel == "job_python" and TAG_LINE.match(lines[0]) and len(content) >= 2:
            company, title = content[:2]
        if self.channel == "jobs404" and " в " in title:
            title, _, company = title.rpartition(" в ")
        if self.channel == "remote_python_jobs":
            title = next((line[len("Title:"):].strip() for line in content if line.startswith("Title:")), "")
            if not title:
                return None
        if self.channel == "dev_jobs_remote":
            if not title.startswith("💼"):
                return None
            title = title.removeprefix("💼").strip()
        if match := next((match for line in lines if (match := COMPANY_LINE.match(line))), None):
            company = match[1]
        title = TITLE_PREFIX.sub("", title)
        location = next((match[1] for line in lines if (match := LOCATION_LINE.match(line))), "")
        format_lines = [line for line in lines if FORMAT_LINE.match(line)]
        if not location and format_lines:
            location = format_lines[0].partition(":")[2].strip()
        if not location and len(content) > 1:
            conditions = content[1]
            if self.channel == "python_vakansii_jobs":
                location = conditions
            elif self.channel in {"pythonrabota", "jobs404"} and detect_work_modes(conditions.split(",", 1)[0]):
                location = conditions.split(". ", 1)[0]
        details = " ".join((title, location, *format_lines))
        modes = detect_work_modes(details)
        if not modes and (self.channel == "dev_jobs_remote" or "Remote: Yes" in lines):
            modes = ("remote",)
        headline = next((line.lstrip("💎 ▫️").strip() for line in content if line.startswith("💎")), "")
        return Job(
            source=self.name,
            title=title[:180],
            company=company,
            url=f"https://t.me/{self.channel}/{number}",
            description=text,
            location=location,
            work_mode=modes[0] if modes else detect_work_mode(text),
            work_modes=modes,
            published_at=post.published_at,
            summary=headline,
            apply_url=next(iter(post.apply_links)) if len(post.apply_links) == 1 else "",
            tags=tuple(dict.fromkeys(re.findall(r"(?<!\w)#([\w+]+)", text))),
        )


class PrivateTelegramSource:
    def __init__(self, directory, invite: str, name: str):
        value = invite.removeprefix("https://t.me/+").removeprefix("t.me/+").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise ValueError(f"некорректная Telegram invite-ссылка: {invite!r}")
        self.invite = value
        self.directory = directory
        self.name = f"telegram:{name}"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        try:
            settings = TelegramSettings.load(self.directory)
        except ValueError:
            settings = None
        if not settings or not settings.status()[0]:
            raise ValueError("личный аккаунт Telegram не подключён")
        return asyncio.run(self._fetch(settings, request))

    async def _fetch(self, settings: TelegramSettings, request: SearchRequest) -> list[Job]:
        from telethon.tl.functions.messages import ImportChatInviteRequest
        from telethon import errors

        client = settings._client()
        try:
            await client.connect()
            dialogs = await client.get_dialogs()
            entity = next((dialog.entity for dialog in dialogs
                           if getattr(dialog.entity, "title", "") ==
                           "Python Jobs | Работа | Вакансии | Удалёнка | [IT MATCH]"), None)
            if entity is None:
                try:
                    updates = await client(ImportChatInviteRequest(self.invite))
                    entity = updates.chats[0]
                except errors.UserAlreadyParticipantError:
                    raise ValueError("приватный Telegram-канал не найден в диалогах аккаунта") from None
            now = datetime.now(timezone.utc)
            oldest = now - timedelta(hours=AGE_WINDOWS.get(request.age, 168))
            jobs = []
            async for message in client.iter_messages(entity, limit=300):
                lines = [clean_text(line) for line in (message.message or "").splitlines()]
                text = "\n".join(line for line in lines if line)
                if not text or NON_VACANCY.search(text):
                    continue
                if request.keywords and not any(keyword.casefold() in text.casefold() for keyword in request.keywords):
                    continue
                if not request.keywords and not JOB_SIGNALS.search(text):
                    continue
                published = message.date
                if published and published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
                if request.age != "all" and published and published < oldest:
                    break
                title = next((line for line in text.splitlines() if clean_text(line)), "Вакансия")
                title = TITLE_PREFIX.sub("", title)[:180]
                emails = re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", text, re.I)
                contact = published_telegram_url(text)
                if not contact:
                    links = []
                    for message_entity in message.entities or ():
                        target = getattr(message_entity, "url", "")
                        if target and (telegram := telegram_contact_url(target)):
                            if not telegram_username(telegram).endswith("bot"):
                                links.append(telegram)
                    if len(set(links)) == 1:
                        contact = links[0]
                private_id = str(entity.id).removeprefix("-100")
                jobs.append(Job(
                    source=self.name, title=title, company="",
                    url=f"https://t.me/c/{private_id}/{message.id}", description=text,
                    published_at=published, application_email=emails[0] if len(set(emails)) == 1 else "",
                    apply_url=contact, tags=tuple(dict.fromkeys(re.findall(r"(?<!\w)#([\w+]+)", text))),
                ))
            return jobs
        finally:
            with suppress(Exception):
                await client.disconnect()


class FreelanceTelegramSource(TelegramSource):
    def _job(self, post: _Post, number: str, request: SearchRequest = SearchRequest()) -> Optional[Job]:
        lines = [text for raw in "".join(post.parts).splitlines()
                 if (text := clean_text(raw).strip(" ‼️🆕🚀📌"))]
        text = "\n".join(lines)
        if not lines or NON_VACANCY.search(text) or OFFERS_SERVICES.search(text):
            return None
        if request.keywords and not any(keyword.casefold() in text.casefold() for keyword in request.keywords):
            return None
        part_time = bool(PART_TIME.search(text))
        hourly = bool(HOURLY.search(text))
        project = bool(PROJECT.search(text))
        fixed = bool(FIXED.search(text))
        contact = published_telegram_url(text)
        if (FULL_TIME.search(text) and not part_time) or not (part_time or hourly or project or fixed):
            return None
        if not (contact or post.apply_links or CONTACT.search(text)):
            return None
        title = next((line for line in lines if not TAG_LINE.match(line)), "")
        budget = BUDGET_LINE.search(text)
        duration = DURATION_LINE.search(text)
        location = next((match[1] for line in lines if (match := LOCATION_LINE.match(line))), "")
        company = next((match[1] for line in lines if (match := COMPANY_LINE.match(line))), "")
        return Job(
            source=self.name,
            title=title[:180],
            company=company,
            url=f"https://t.me/{self.channel}/{number}",
            description=text,
            location=location,
            work_mode=detect_work_mode(f"{title} {location} {text}"),
            published_at=post.published_at,
            apply_url=next(iter(post.apply_links)) if len(post.apply_links) == 1 else contact,
            tags=tuple(dict.fromkeys(re.findall(r"(?<!\w)#([\w+]+)", text))),
            engagement="part-time" if part_time else "project" if project or fixed else "unknown",
            payment="hourly" if hourly else "fixed" if fixed else "unknown",
            budget=budget[1][:120] if budget and any(char.isdigit() for char in budget[1]) else "",
            duration=duration[1][:100] if duration else "",
        )
