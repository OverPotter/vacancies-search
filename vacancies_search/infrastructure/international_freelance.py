from __future__ import annotations

from dataclasses import replace
from typing import Iterable
from urllib.parse import urlsplit

from vacancies_search.domain.apply import https_url
from vacancies_search.domain.models import Job, SearchRequest
from .feeds import RssSource
from .job_boards import JobicySource
from .normalization import clean_text, format_budget


_FREELANCE_TYPES = {"contract": "project", "freelance": "project", "temporary": "project", "part-time": "part-time"}


class JobicyFreelanceSource(JobicySource):
    name = "jobicy_freelance"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        for row in self._rows(request):
            employment = clean_text(row.get("jobType")).casefold()
            kinds = {kind.strip().replace(" ", "-") for kind in employment.split(",")}
            if not kinds <= _FREELANCE_TYPES.keys():
                continue
            job = self._job(row)
            if not https_url(job.url) or urlsplit(job.url).hostname != "jobicy.com":
                continue
            hourly = clean_text(row.get("salaryPeriod")).casefold() == "hourly"
            currency = clean_text(row.get("salaryCurrency"))
            budget = ""
            if hourly:
                amounts = (format_budget(currency, row.get(field)) for field in ("salaryMin", "salaryMax"))
                budget = " – ".join(dict.fromkeys(filter(None, amounts)))
            part_time = "part-time" in kinds
            yield replace(
                job, employment="part-time" if part_time else "contract",
                engagement="part-time" if part_time else "project",
                payment="hourly" if hourly else "unknown", budget=budget,
                location="" if job.location.casefold() == "anywhere" else job.location,
            )


class WeWorkRemotelyFreelanceSource:
    name = "wwr_freelance"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        feed = RssSource("wwr", "https://weworkremotely.com/remote-jobs.rss", remote=True)
        for job in feed.fetch(request):
            kind = job.employment.casefold().replace(" ", "-")
            if kind in _FREELANCE_TYPES and https_url(job.url) and urlsplit(job.url).hostname == "weworkremotely.com":
                yield replace(
                    job, source=self.name, employment="part-time" if kind == "part-time" else "contract",
                    engagement=_FREELANCE_TYPES[kind],
                )
