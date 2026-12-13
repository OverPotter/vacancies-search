from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Iterable
from urllib.parse import parse_qs, urlencode, urlsplit

from vacancies_search.domain.apply import https_url
from vacancies_search.domain.models import Job, SearchRequest
from vacancies_search.domain.policies import detect_work_mode
from .http import open_url, request_json
from .normalization import clean_text, parse_datetime


def _budget(currency: str, amount: object) -> str:
    if not re.fullmatch(r"[A-Z]{3}", currency) or type(amount) not in {int, float} or not 0 < amount < 10**12:
        return ""
    number = f"{amount:,.2f}".rstrip("0").rstrip(".").replace(",", "\u202f")
    return f"{number} {currency}"


def _tags(rows: list[dict]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(clean_text(row.get("name")) for row in rows if row.get("name")))


class FreelancehuntSource:
    name = "freelancehunt"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        endpoint = "https://api.freelancehunt.com/v2/projects"
        now = datetime.now(timezone.utc)
        for page in range(1, 13):
            params = urlencode({"page[size]": 50, "page[number]": page})
            payload = request_json(f"{endpoint}?{params}")
            for row in payload["data"]:
                attrs = row["attributes"]
                if (attrs.get("status") or {}).get("id") != 11:
                    continue
                closes = parse_datetime(attrs.get("expired_at"))
                if closes is not None and closes <= now:
                    continue
                url = https_url((row.get("links", {}).get("self") or {}).get("web") or "")
                if not url or urlsplit(url).hostname != "freelancehunt.com":
                    continue
                budget = attrs.get("budget") or {}
                employer = attrs.get("employer") or {}
                description = clean_text(attrs.get("description") or attrs.get("description_html"))
                location = attrs.get("location")
                location = clean_text(location) if isinstance(location, str) else ""
                yield Job(
                    source=self.name,
                    title=clean_text(attrs.get("name")),
                    company=clean_text((employer.get("company") or {}).get("name") or employer.get("login")),
                    url=url,
                    description=description,
                    location=location,
                    work_mode=detect_work_mode(description, explicit_remote=attrs.get("is_remote_job") is True),
                    published_at=parse_datetime(attrs.get("published_at")),
                    tags=_tags([*(attrs.get("skills") or []), *(attrs.get("tags") or [])]),
                    engagement="project",
                    budget=_budget(budget.get("currency") or "", budget.get("amount")),
                )
            if not (payload.get("links") or {}).get("next"):
                break


_RU_FIELDS = {
    "task-card__title-link": "title", "task-card__desc": "description", "task-chip": "tag",
    "task-card__budget": "budget", "task-card__meta-rows": "duration",
}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _TaskCards(HTMLParser):
    def __init__(self, page: int):
        super().__init__()
        self.cards: list[dict] = []
        self.has_next = False
        self._next_page = str(page + 1)
        self._card: dict | None = None
        self._depth = 0
        self._field: tuple[str, int] | None = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if tag == "a" and values.get("data-page") and (href := values.get("href")):
            target = urlsplit(href)
            if target.path == "/task" and parse_qs(target.query).get("page") == [self._next_page]:
                self.has_next = True
        if tag in _VOID:
            if tag == "br" and self._field:
                self.handle_data(" ")
            return
        self._depth += 1
        if tag == "article" and "task-card" in classes:
            self._card = {"depth": self._depth, "tags": []}
            return
        if self._card is None or self._field:
            return
        for css_class in classes:
            if css_class in _RU_FIELDS:
                field = _RU_FIELDS[css_class]
                self._field = (field, self._depth)
                self._card[field] = ""
                if field == "title":
                    self._card["href"] = values.get("href") or ""
                break
        if "task-card__foot-item" in classes and values.get("title"):
            self._card["date"] = values["title"]

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        if self._card is not None:
            if self._field and self._field[1] == self._depth:
                if self._field[0] == "tag":
                    tag_text = clean_text(self._card.get("tag"))
                    if tag_text and not tag_text.startswith("+"):
                        self._card["tags"].append(tag_text)
                self._field = None
            if tag == "article" and self._depth == self._card["depth"]:
                self.cards.append(self._card)
                self._card = None
        self._depth -= 1

    def handle_data(self, data):
        if self._card is not None and self._field:
            self._card[self._field[0]] += data


class FreelanceRuSource:
    name = "freelance_ru"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        origin = "https://freelance.ru"
        for page in range(1, 4):
            params = urlencode({"q": " ".join(request.keywords), "page": page})
            with open_url(f"{origin}/task?{params}", headers={"Accept": "text/html"}) as response:
                html = response.read().decode("utf-8", "replace")
            parser = _TaskCards(page)
            parser.feed(html)
            parser.close()
            for card in parser.cards:
                href = card.get("href", "")
                if not re.fullmatch(r"/task/view/[0-9]+", href):
                    continue
                budget = clean_text(card.get("budget"))
                duration = clean_text(card.get("duration")).removeprefix("Срок:").strip()
                try:
                    date = datetime.strptime(card.get("date", ""), "%d.%m.%Y %H:%M")
                    published = date.replace(tzinfo=timezone(timedelta(hours=3)))
                except ValueError:
                    published = None
                description = clean_text(card.get("description"))
                yield Job(
                    source=self.name, title=clean_text(card.get("title")), company="", url=origin + href,
                    description=description, work_mode=detect_work_mode(description), published_at=published,
                    tags=tuple(card["tags"]), engagement="project",
                    payment="hourly" if re.search(r"/\s*час\b", budget) else "fixed" if "/ заказ" in budget else "unknown",
                    budget=budget, duration=duration,
                )
            if not parser.cards or not parser.has_next:
                return
