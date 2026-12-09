from __future__ import annotations

import re
from dataclasses import replace
from html.parser import HTMLParser
from urllib.parse import urlsplit

from vacancies_search.domain.models import SearchRequest
from .feeds import RssSource
from .http import open_url
from .normalization import parse_datetime


class _PostingDates(HTMLParser):
    def __init__(self):
        super().__init__()
        self.dates = {}
        self._job_path = ""
        self._posted = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "a" and re.fullmatch(r"/jobs/[0-9]+/", values.get("href") or ""):
            self._job_path = values["href"]
        if tag == "span" and "listing-posted" in (values.get("class") or "").split():
            self._posted = True
        if tag == "time" and self._posted and self._job_path:
            published = parse_datetime(values.get("datetime"))
            if published:
                self.dates[self._job_path] = published

    def handle_endtag(self, tag):
        if tag == "span":
            self._posted = False
        if tag == "li":
            self._job_path = ""


class PythonOrgSource(RssSource):
    def fetch(self, request: SearchRequest):
        jobs = list(super().fetch(request))
        if not any(job.published_at is None for job in jobs):
            yield from jobs
            return
        dates = _PostingDates()
        try:
            with open_url("https://www.python.org/jobs/", timeout=5) as response:
                dates.feed(response.read(2_500_000).decode("utf-8", "replace"))
        except OSError:
            pass
        for job in jobs:
            published = job.published_at or dates.dates.get(urlsplit(job.url).path)
            yield replace(job, published_at=published)
