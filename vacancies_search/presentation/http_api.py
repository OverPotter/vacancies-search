from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from vacancies_search.application.cache import CachedSearch, CachedSnapshot
from vacancies_search.application.mail_worker import deliver_next
from vacancies_search.application.search import SearchService, VacancySource
from pydantic import BaseModel, Field

from vacancies_search.domain.apply import https_url
from vacancies_search.domain.mail import application_language
from vacancies_search.domain.models import AGE_WINDOWS, BUCKETS, Job, SearchRequest, SearchResult
from vacancies_search.domain.policies import geographic_location
from vacancies_search.infrastructure.catalog import DEFAULT_SOURCES, custom_feeds, select_sources
from vacancies_search.infrastructure.job_boards import hh_default_areas
from vacancies_search.infrastructure.sqlite_applications import SqliteApplications
from vacancies_search.infrastructure.sqlite_hh_queue import HhQueue
from vacancies_search.infrastructure.sqlite_cache import SqliteSnapshotCache
from vacancies_search.infrastructure.sqlite_mail import SqliteMail
from vacancies_search.infrastructure.smtp_delivery import SmtpSettings
from vacancies_search.infrastructure.telegram_account import TelegramAccount
from vacancies_search.infrastructure.apply_pages import direct_options
from vacancies_search.infrastructure.sqlite_apply import PublicApplications
from vacancies_search.presentation.application_routes import application_routes
from vacancies_search.presentation.hh_batch_routes import hh_batch_routes
from vacancies_search.presentation.mail_routes import local_mail_request, mail_routes
from vacancies_search.presentation.telegram_auth_routes import telegram_auth_routes
from vacancies_search.reporting.markdown import render_markdown, short_description
from vacancies_search.reporting.structured import render_json


FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "dist"
logger = logging.getLogger(__name__)
SEARCH_STREAM = "application/x-ndjson"
SEARCH_PARAMETERS = [
    {"name": name, "in": "query", "schema": schema}
    for name, schema in (
        ("keyword", {"type": "array", "items": {"type": "string"}}),
        ("company", {"type": "string"}),
        ("location", {"type": "array", "items": {"type": "string"}}),
        ("area", {"type": "array", "items": {"type": "string"}, "description": "ID региона HH.ru"}),
        ("location_status", {"enum": ["any", "known", "unknown"]}),
        ("tag", {"type": "array", "items": {"type": "string"}}),
        ("age", {"enum": ["all", "24h", "3d", "7d"]}),
        ("work_mode", {"enum": ["any", "remote", "hybrid", "office", "unknown"]}),
        ("english", {"enum": ["any", "required", "not-required", "unknown"]}),
        ("source", {"type": "array", "items": {"type": "string"}}),
        ("source_filter", {"type": "string"}),
    )
]
DASHBOARD_PARAMETERS = SEARCH_PARAMETERS + [
    {"name": name, "in": "query", "schema": {"type": "integer", "minimum": 1}}
    for name in ("page", "limit")
]


class ApplyInspection(BaseModel):
    url: str = Field(max_length=8192)
    apply_url: str = Field(default="", max_length=8192)
    application_email: str = Field(default="", max_length=254)
    source: str = Field(default="", max_length=255)
    title: str = Field(default="", max_length=500)
    company: str = Field(default="", max_length=500)


def _parse_request(query: str) -> tuple[SearchRequest, list[str], int]:
    values = parse_qs(query, keep_blank_values=True, max_num_fields=50)
    allowed = {
        "keyword", "q", "source", "english", "belarus", "location", "location_status",
        "work_mode", "age", "limit", "telegram", "company", "tag", "page", "source_filter", "area",
    }
    if unexpected := sorted(values.keys() - allowed):
        raise ValueError(f"неизвестные параметры: {', '.join(unexpected)}")

    def scalar(name: str, default: str) -> str:
        items = values.get(name, [default])
        if len(items) != 1:
            raise ValueError(f"{name} допускает одно значение")
        return items[0]

    limit = scalar("limit", "")
    page = int(scalar("page", "1"))
    if page < 1:
        raise ValueError("page должен быть положительным числом")
    names = list(values.get("source", DEFAULT_SOURCES))
    names.extend(f"telegram:{channel}" for channel in values.get("telegram", []))
    return SearchRequest(
        keywords=tuple(word.strip() for word in values.get("keyword", values.get("q", [])) if word.strip()),
        company=scalar("company", "").strip(),
        tags=tuple(tag.strip() for tag in values.get("tag", []) if tag.strip()),
        english=scalar("english", "any"),
        belarus=scalar("belarus", "any"),
        work_mode=scalar("work_mode", "any"),
        age=scalar("age", "all"),
        limit=int(limit) if limit else None,
        location_terms=tuple(values.get("location", [])),
        location_status=scalar("location_status", "any"),
        source_filter=scalar("source_filter", ""),
        hh_areas=tuple(values.get("area", hh_default_areas() if "hh" in names else ())),
    ), names, page


def create_app(
    cache_path: Path,
    feeds: Sequence[str] = (),
    service_factory: Callable[[list[VacancySource]], SearchService] = SearchService,
    frontend: Path = FRONTEND,
) -> FastAPI:
    configured_feeds = custom_feeds(feeds)
    search = CachedSearch(SqliteSnapshotCache(cache_path), service_factory, scope=tuple(feeds))
    applications = SqliteApplications(cache_path)
    outgoing = SqliteMail(cache_path)
    telegram_outgoing = SqliteMail(cache_path, "telegram")
    contacts = PublicApplications(cache_path)
    config_error = ""
    try:
        smtp = SmtpSettings.from_env()
    except ValueError:
        smtp = None
        config_error = "Проверьте SMTP-сервер, порт, TLS, логин и адрес отправителя."
    telegram = TelegramAccount(cache_path.parent)

    def telegram_status() -> tuple[bool, str]:
        return telegram.status()

    @asynccontextmanager
    async def lifespan(app):
        stop = asyncio.Event()

        async def send_queue(store, deliver, interval, ready=lambda: True):
            while not stop.is_set():
                try:
                    if ready():
                        await asyncio.to_thread(deliver_next, store, deliver)
                except sqlite3.Error:
                    logger.exception("Ошибка SQLite при обработке очереди")
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    pass

        workers = []
        if smtp:
            workers.append(asyncio.create_task(send_queue(outgoing, smtp.send, 3)))
        workers.append(asyncio.create_task(send_queue(
            telegram_outgoing,
            lambda mail: telegram.send(mail, telegram_outgoing.bind_telegram_recipient),
            15, ready=lambda: telegram_status()[0],
        )))
        try:
            yield
        finally:
            stop.set()
            await asyncio.gather(*workers)

    app = FastAPI(title="Поиск вакансий", version="0.3.0", lifespan=lifespan)
    app.include_router(application_routes(applications))
    def batch_search(query: str, *, hh: bool = False) -> SearchResult:
        try:
            request, names, _ = _parse_request(query)
            if not hh and request.age not in AGE_WINDOWS:
                raise ValueError("Выберите период: 24 часа, 3 дня или 7 дней.")
            sources = [*select_sources(names), *configured_feeds]
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        snapshot = search.load(sources, request).snapshot
        if not snapshot.sources_succeeded:
            raise HTTPException(503, "Источники не ответили. Повторите поиск позже.")
        if hh and not request.source_filter:
            request = replace(request, source_filter="hh")
        return snapshot.select(replace(request, limit=None), datetime.now(timezone.utc))

    app.include_router(mail_routes(
        outgoing, smtp.sender if smtp else None, config_error, batch_search, contacts,
        telegram_status, alternate=telegram_outgoing,
    ))
    app.include_router(mail_routes(telegram_outgoing, None, "", batch_search, contacts, telegram_status))
    app.include_router(hh_batch_routes(applications, outgoing, lambda query: batch_search(query, hh=True), HhQueue(cache_path)))

    app.include_router(telegram_auth_routes(telegram))

    @app.post("/api/apply/inspect", dependencies=[Depends(local_mail_request)])
    def inspect_apply(data: ApplyInspection):
        url = https_url(data.url.strip())
        if not url:
            raise HTTPException(422, "Ожидается публичная HTTPS-ссылка вакансии.")
        job = Job(
            data.source, data.title, data.company, url,
            application_email=data.application_email,
            apply_url=https_url(data.apply_url.strip()) if data.apply_url.strip() != url else "",
        )
        options = contacts.resolve([job], max_pages=1)[job.key]
        return {**asdict(options), "provider": options.provider}

    def search_inputs(query: str) -> tuple[SearchRequest, list[VacancySource], int]:
        request, names, page = _parse_request(query)
        return request, [*select_sources(names), *configured_feeds], page

    def run(http_request: Request, *, dashboard: bool = False, refresh: bool = False, markdown: bool = False):
        try:
            request, sources, page = search_inputs(http_request.url.query)
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=400)

        cached = search.load(sources, request, refresh)
        snapshot = cached.snapshot
        now = datetime.now(timezone.utc)
        status = 200 if snapshot.sources_succeeded else 502
        headers = {"Cache-Control": "no-store", "X-Search-Cache": cached.status}
        if dashboard:
            payload = _dashboard_payload(cached, request, now, page, applications.vacancy_keys())
            return JSONResponse(payload, status_code=status, headers=headers)

        result = snapshot.select(request, now)
        if markdown:
            return Response(
                render_markdown(request, result, now), status, headers, media_type="text/markdown",
            )
        return Response(render_json(result), status, headers, media_type="application/json")

    @app.get("/health")
    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/search")
    def legacy_search(request: Request):
        return run(request)

    @app.get("/report.md")
    @app.get("/api/report.md", openapi_extra={"parameters": SEARCH_PARAMETERS})
    def report(request: Request):
        return run(request, markdown=True)

    @app.get("/api/search", openapi_extra={"parameters": DASHBOARD_PARAMETERS})
    def dashboard_search(request: Request):
        return run(request, dashboard=True)

    @app.post("/api/refresh", openapi_extra={"parameters": DASHBOARD_PARAMETERS})
    def refresh_search(request: Request):
        if SEARCH_STREAM not in request.headers.get("accept", ""):
            return run(request, dashboard=True, refresh=True)

        try:
            query, sources, page = search_inputs(request.url.query)
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=400)

        async def frames():
            loop = asyncio.get_running_loop()
            events: asyncio.Queue = asyncio.Queue()
            closed = False

            def publish(event: dict) -> None:
                if not closed:
                    loop.call_soon_threadsafe(events.put_nowait, event)

            def progress(completed: int, total: int) -> None:
                publish({"type": "progress", "completed": completed, "total": total})

            def collect() -> None:
                try:
                    cached = search.load(sources, query, refresh=True, progress=progress)
                    result = _dashboard_payload(cached, query, datetime.now(timezone.utc), page,
                                                applications.vacancy_keys())
                    publish({"type": "result", "payload": result})
                except Exception:
                    logger.exception("Ошибка обновления вакансий")
                    publish({"type": "error", "error": "Не удалось обновить вакансии. Попробуйте ещё раз."})

            worker = asyncio.create_task(asyncio.to_thread(collect))
            try:
                while True:
                    event = await events.get()
                    yield json.dumps(event, ensure_ascii=False) + "\n"
                    if event["type"] != "progress":
                        break
            finally:
                closed = True
                worker.cancel()

        return StreamingResponse(
            frames(), media_type=SEARCH_STREAM,
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "Vary": "Accept"},
        )

    if (frontend / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def dashboard_index():
        index = frontend / "index.html"
        if index.is_file():
            return FileResponse(index)
        return Response("Соберите дашборд: npm --prefix frontend ci && npm --prefix frontend run build",
                        status_code=503, media_type="text/plain")

    return app


def _dashboard_payload(
    cached: CachedSnapshot, request: SearchRequest, now: datetime, page: int, applied_keys: set[str],
) -> dict:
    snapshot = cached.snapshot
    available = list(snapshot.matching_jobs(SearchRequest(keywords=request.keywords, hh_areas=request.hh_areas), now))
    filtered = snapshot.select(replace(request, age="all", limit=None), now)
    counts = {key: len(rows) for key, rows in filtered.buckets.items()}
    active = {
        "24h": BUCKETS[:1], "3d": BUCKETS[:2], "7d": BUCKETS[:3], "all": BUCKETS,
    }[request.age]
    jobs = [job for bucket in active for job in filtered.buckets[bucket]]
    limit = min(request.limit or 12, 100)
    start = (page - 1) * limit
    page_jobs = []
    for job in jobs[start:start + limit]:
        row = asdict(job)
        del row["description"]
        options = direct_options(job)
        row["application_email"] = options.email
        row["apply_url"] = options.site_url
        row["telegram_url"] = options.telegram_url
        row["apply_provider"] = options.provider
        row["application_language"] = application_language(job)
        row["key"] = job.key
        row["aliases"] = filtered.aliases.get(job.key, ())
        row["summary"] = short_description(job, request.keywords)
        row["geography"] = geographic_location(job)
        row["published_at"] = job.published_at.isoformat() if job.published_at and job.published_at <= now else None
        row["updated_at"] = job.updated_at.isoformat() if job.updated_at else None
        page_jobs.append(row)

    tags = Counter(tag for job in available for tag in job.tags if tag)
    locations = {part for job in available for part in geographic_location(job).split(", ") if part}
    return {
        "jobs": page_jobs,
        "total": len(jobs),
        "applied_total": sum(filtered.is_listed_in(job, applied_keys) for job in jobs),
        "page": page,
        "page_size": limit,
        "counts": counts,
        "facets": {
            "locations": sorted(locations, key=str.casefold),
            "tags": [tag for tag, _ in tags.most_common()],
            "sources": sorted({job.source for job in available}),
        },
        "sources_succeeded": snapshot.sources_succeeded,
        "source_errors": snapshot.source_errors,
        "fetched_at": snapshot.fetched_at.isoformat(),
        "expires_at": cached.expires_at.isoformat(),
        "cache_status": cached.status,
    }
