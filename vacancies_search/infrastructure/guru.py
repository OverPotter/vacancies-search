from __future__ import annotations

import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Iterable
from urllib.parse import urljoin, urlsplit

from vacancies_search.domain.models import Job, SearchRequest
from vacancies_search.domain.policies import detect_work_mode, matches_keywords
from .http import open_url
from .normalization import HTML_VOID_ELEMENTS, clean_text


_ORIGIN = "https://www.guru.com"
_CATEGORY = "/d/jobs/c/programming-development/"
_FIELDS = {
    "jobRecord__meta": "date",
    "jobRecord__title": "title",
    "jobRecord__budget": "budget",
    "jobRecord__desc": "description",
    "record__header__action--full": "deadline",
    "skillsList__skill": "skill",
}


class _GuruListings(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cards: list[dict] = []
        self.has_list = False
        self.next_page = ""
        self._card: dict | None = None
        self._depth = 0
        self._field: tuple[str, int, list[str]] | None = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if values.get("id") == "serviceList":
            self.has_list = True
        if tag == "link" and values.get("rel") == "next":
            self.next_page = values.get("href") or ""
        if tag in HTML_VOID_ELEMENTS:
            if tag == "br":
                self.handle_data(" ")
            return
        self._depth += 1
        if "jobRecord" in classes and values.get("data-gid"):
            self._card = {"depth": self._depth, "tags": []}
            return
        if self._card is None:
            return
        if self._field is None:
            for css_class in classes:
                if css_class in _FIELDS:
                    self._field = (_FIELDS[css_class], self._depth, [])
                    break
        if tag == "a" and self._field and self._field[0] == "title":
            self._card["href"] = (values.get("href") or "").partition("&")[0]

    def handle_endtag(self, tag):
        if tag in HTML_VOID_ELEMENTS:
            return
        if self._card is not None:
            if self._field and self._field[1] == self._depth:
                field, _, parts = self._field
                value = clean_text("".join(parts))
                if field == "skill":
                    if value:
                        self._card["tags"].append(value)
                else:
                    self._card[field] = value
                self._field = None
            if self._depth == self._card["depth"]:
                self.cards.append(self._card)
                self._card = None
        self._depth -= 1

    def handle_data(self, data):
        if self._field:
            self._field[2].append(data)


def _listed_date(text: str, prefix: str) -> datetime | None:
    match = re.search(prefix + r"\s+([A-Z][a-z]{2} \d{1,2}, \d{4})", text)
    if match:
        try:
            return datetime.strptime(match[1], "%b %d, %Y").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


class GuruSource:
    name = "guru"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        paths = [_CATEGORY]
        if request.keywords:
            skill = re.sub(r"\s+", "-", request.keywords[0].strip().lower())
            if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", skill):
                paths.insert(0, f"/d/jobs/skill/{skill}/")
        today = datetime.now(timezone.utc).date()
        seen = set()
        for path in paths:
            for page in range(1, 4):
                page_url = _ORIGIN + (path if page == 1 else f"{path}pg/{page}/")
                with open_url(page_url, headers={"Accept": "text/html"}) as response:
                    parser = _GuruListings()
                    parser.feed(response.read().decode("utf-8", "replace"))
                    parser.close()
                if not parser.has_list and not parser.cards:
                    raise ValueError("ожидался список проектов Guru")
                for card in parser.cards:
                    href = card.get("href", "").rstrip("/")
                    if not card.get("title") or not re.fullmatch(r"/jobs/[a-zA-Z0-9_-]+/[0-9]+", href) or href in seen:
                        continue
                    closes = _listed_date(card.get("deadline", ""), "Send before")
                    if closes and closes.date() < today:
                        continue
                    description = card.get("description", "")
                    published = _listed_date(card.get("date", ""), "Posted on")
                    payment, *terms = (value.strip() for value in card.get("budget", "").split("|"))
                    job = Job(
                        source=self.name, title=card["title"], company="", url=_ORIGIN + href,
                        description=description, work_mode=detect_work_mode(description),
                        published_at=published, publication_day_only=published is not None,
                        tags=tuple(dict.fromkeys(card["tags"])), engagement="project",
                        payment={"Fixed Price": "fixed", "Hourly": "hourly"}.get(payment, "unknown"),
                        budget=next((term for term in terms if "$" in term), ""),
                        duration=next((term for term in terms if re.fullmatch(
                            r"[\d–+\-\s]+(?:days?|weeks?|months?|years?)", term,
                        )), ""),
                    )
                    if matches_keywords(job, request.keywords):
                        seen.add(href)
                        yield job
                if urljoin(page_url, parser.next_page) != f"{_ORIGIN}{path}pg/{page + 1}/":
                    break
