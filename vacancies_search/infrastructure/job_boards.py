from __future__ import annotations

from dataclasses import replace
from datetime import timedelta, timezone
from functools import lru_cache
from os import getenv
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

from vacancies_search.domain.models import Job, SearchRequest
from vacancies_search.domain.policies import detect_work_mode
from .normalization import clean_text as _text, parse_datetime
from .hh_auth import hh_headers
from .http import request_json


class RemotiveSource:
    name = "remotive"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        params = {"limit": "50"}
        if request.keywords:
            params["search"] = " ".join(request.keywords)
        payload = request_json("https://remotive.com/api/remote-jobs?" + urlencode(params))
        rows = payload["jobs"]
        for row in rows:
            description = _text(row.get("description"), keep_mailto=True)
            location = _text(row.get("candidate_required_location"))
            yield Job(
                source=self.name,
                title=_text(row.get("title")),
                company=_text(row.get("company_name")),
                url=row.get("url") or "",
                description=description,
                location=location,
                work_mode="remote",
                employment=_text(row.get("job_type")),
                published_at=parse_datetime(row.get("publication_date")),
                tags=tuple(_text(tag) for tag in (row.get("tags") or []) if _text(tag)),
            )


class ArbeitnowSource:
    name = "arbeitnow"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        payload = request_json("https://www.arbeitnow.com/api/job-board-api")
        rows = payload["data"]
        for row in rows:
            description = _text(row.get("description"), keep_mailto=True)
            location = _text(row.get("location"))
            text = " ".join((description, location, _text(row.get("title"))))
            types = row.get("job_types", [])
            yield Job(
                source=self.name,
                title=_text(row.get("title")),
                company=_text(row.get("company_name")),
                url=row.get("url") or "",
                description=description,
                location=location,
                work_mode=detect_work_mode(text, bool(row.get("remote"))),
                employment=_text(types),
                published_at=parse_datetime(row.get("created_at")),
                tags=tuple(row.get("tags") or ()),
            )


class RemoteOkSource:
    name = "remoteok"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        url = "https://remoteok.com/api"
        if request.keywords:
            url += "?" + urlencode({"tag": request.keywords[0]})
        payload = request_json(url)
        if not isinstance(payload, list):
            raise ValueError("ожидался список вакансий Remote OK")
        rows = [row for row in payload if row.get("position")]
        for row in rows:
            description = _text(row.get("description"), keep_mailto=True)
            location = _text(row.get("location"))
            yield Job(
                source=self.name,
                title=_text(row.get("position")),
                company=_text(row.get("company")),
                url=row.get("url") or "",
                description=description,
                location=location,
                work_mode="remote",
                published_at=parse_datetime(row.get("date") or row.get("epoch")),
                tags=tuple(_text(tag) for tag in (row.get("tags") or []) if _text(tag)),
                apply_url=row.get("apply_url") or "",
            )


class JobicySource:
    name = "jobicy"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        for row in self._rows(request):
            yield self._job(row)

    @staticmethod
    def _rows(request: SearchRequest) -> list[dict]:
        params = {"count": "100"}
        if request.keywords:
            params["tag"] = request.keywords[0]
        payload = request_json("https://jobicy.com/api/jobs?" + urlencode(params))
        return payload["jobs"]

    def _job(self, row: dict) -> Job:
        return Job(
            source=self.name,
            title=_text(row.get("jobTitle")),
            company=_text(row.get("companyName")),
            url=row.get("url") or "",
            description=_text(row.get("jobDescription"), keep_mailto=True),
            location=_text(row.get("jobGeo")),
            work_mode="remote",
            employment=_text(row.get("jobType")),
            published_at=parse_datetime(row.get("pubDate")),
            tags=tuple(row.get("jobIndustry") or ()),
            summary=_text(row.get("jobExcerpt")),
        )


class HimalayasSource:
    name = "himalayas"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        params = {}
        if request.keywords:
            params["q"] = " ".join(request.keywords)
        payload = request_json("https://himalayas.app/jobs/api/search?" + urlencode(params))
        rows = payload["jobs"]
        for row in rows:
            description = _text(row.get("description") or row.get("excerpt"), keep_mailto=True)
            location = _text(row.get("locationRestrictions"))
            yield Job(
                source=self.name,
                title=_text(row.get("title")),
                company=_text(row.get("companyName")),
                url=row.get("guid") or row.get("applicationLink") or "",
                description=description,
                location=location,
                work_mode="remote",
                employment=_text(row.get("employmentType")),
                updated_at=parse_datetime(row.get("pubDate")),
                tags=tuple(row.get("categories") or ()),
                summary=_text(row.get("excerpt")),
                apply_url=row.get("applicationLink") or "",
            )


class TrudVsemSource:
    name = "trudvsem"

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        params = {"limit": "50"}
        if request.keywords:
            params["text"] = " ".join(request.keywords)
        payload = request_json("https://opendata.trudvsem.ru/api/v1/vacancies?" + urlencode(params))
        vacancies = payload["results"]["vacancies"]
        for item in vacancies:
            row = item.get("vacancy", item)
            description = ". ".join(filter(None, (_text(row.get("requirements")), _text(row.get("duty")))))
            published = row.get("creation-date")
            yield Job(
                source=self.name,
                title=_text(row.get("job-name")),
                company=_text((row.get("company") or {}).get("name")),
                url=row.get("vac_url") or "",
                description=description,
                location=_text((row.get("region") or {}).get("name")),
                work_mode=detect_work_mode(description),
                employment=_text(row.get("schedule")),
                published_at=parse_datetime(published, timezone(timedelta(hours=3))),
                updated_at=parse_datetime(row.get("date_modify")),
                publication_day_only=isinstance(published, str) and len(published) == 10,
                country_code="RU",
            )


def hh_default_areas() -> tuple[str, ...]:
    return tuple(area.strip() for area in getenv("HH_AREAS", "").split(",") if area.strip())


@lru_cache(maxsize=1)
def _hh_russian_areas(agent: str) -> frozenset[str]:
    pending = [request_json("https://api.hh.ru/areas/113", headers={"HH-User-Agent": agent})]
    areas = set()
    while pending:
        region = pending.pop()
        areas.add(region["id"])
        pending.extend(region["areas"])
    return frozenset(areas)


class HhSource:
    name = "hh"
    work_formats = {"HYBRID": "hybrid", "ON_SITE": "office", "REMOTE": "remote"}

    def fetch(self, request: SearchRequest) -> Iterable[Job]:
        headers = hh_headers()
        areas = request.hh_areas or hh_default_areas()
        params = [("per_page", "100"), ("text", " ".join(request.keywords))]
        params.extend(("area", area) for area in dict.fromkeys(areas))
        max_pages = 20
        russian_areas = None
        for page in range(max_pages):
            payload = self._fetch_page(params + [("page", str(page))], headers)
            for row in payload["items"]:
                job = self._job(row)
                area_id = (row.get("area") or {}).get("id")
                if area_id:
                    if russian_areas is None:
                        try:
                            russian_areas = _hh_russian_areas(headers["HH-User-Agent"])
                        except (URLError, ValueError, KeyError, TypeError):
                            russian_areas = frozenset()
                    if area_id == "113" or area_id in russian_areas:
                        job = replace(job, country_code="RU")
                yield job
            if page + 1 >= payload.get("pages", 1) or not payload["items"]:
                break

    def _fetch_page(self, params, headers):
        try:
            return request_json("https://api.hh.ru/vacancies?" + urlencode(params), headers=headers)
        except HTTPError as error:
            if error.code not in (401, 403):
                raise
            error.close()
            hint = (
                "Проверьте HH_ACCESS_TOKEN и доступ приложения к поиску вакансий."
                if "Authorization" in headers else
                "Укажите OAuth-токен приложения в HH_ACCESS_TOKEN или пару HH_CLIENT_ID и HH_CLIENT_SECRET."
            )
            raise RuntimeError(f"HH.ru отклонил запрос (HTTP {error.code}). {hint}") from error

    def _job(self, row) -> Job:
        snippet = row.get("snippet") or {}
        description = ". ".join(filter(None, (_text(snippet.get("requirement")), _text(snippet.get("responsibility")))))
        area = row.get("area") or {}
        schedule = row.get("schedule") or {}
        formats = row.get("work_format") or []
        modes = tuple(dict.fromkeys(
            self.work_formats[item["id"]] for item in formats if item.get("id") in self.work_formats
        ))
        return Job(
            source=self.name,
            title=_text(row.get("name")),
            company=_text((row.get("employer") or {}).get("name")),
            url=row.get("alternate_url") or "",
            description=description,
            location=_text(area.get("name")),
            work_mode=next(iter(modes), detect_work_mode(_text([item.get("name") for item in formats]) or _text(schedule.get("name")))),
            work_modes=modes,
            employment=_text((row.get("employment") or {}).get("name")),
            published_at=parse_datetime(row.get("published_at")),
            application_email=_text((row.get("contacts") or {}).get("email")),
            apply_url=row.get("apply_alternate_url") or "",
        )


