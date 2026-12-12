from datetime import datetime, timezone
from os import getenv
from secrets import compare_digest
from time import monotonic
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from vacancies_search.domain.mail import DEFAULT_HH_BODY
from vacancies_search.presentation.hh_browser import vacancy_site
from vacancies_search.presentation.mail_routes import local_mail_request


def vacancy_id(url: str) -> str:
    try:
        vacancy_site(url)
    except ValueError:
        return ""
    return urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]


class WorkerResult(BaseModel):
    state: Literal["running", "verification", "done", "failed"]
    sent: int = Field(ge=0)
    skipped: int = Field(ge=0)
    processed: int = Field(ge=0)
    error: str = Field(default="", max_length=500)


class HhSend(BaseModel):
    letter: str = Field(max_length=1800)


def hh_batch_routes(applications, outgoing, search, queue) -> APIRouter:
    router = APIRouter(prefix="/api/hh/batch", tags=["Отклики HH"], dependencies=[Depends(local_mail_request)])
    worker_token = getenv("HH_WORKER_TOKEN", "")
    last_seen = float("-inf")

    def worker_auth(authorization: str = Header(default="")):
        if not worker_token or not compare_digest(authorization.encode(), f"Bearer {worker_token}".encode()):
            raise HTTPException(403, "Обработчик HH не авторизован.")

    def start(kind, payload, identifier=None):
        current = queue.status()
        if monotonic() - last_seen > 15 and not (current and current["state"] in {"running", "verification"}):
            raise HTTPException(503, "Локальный обработчик HH отключён.")
        try:
            return {"id": queue.start(kind, payload, identifier)}
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    def blocked_hh_ids() -> set[str]:
        return {identifier for url in outgoing.blocked_keys() if (identifier := vacancy_id(url))}

    @router.post("/preview")
    def preview(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        result = search(request.url.query)
        if "hh" in result.source_errors and not any(job.source == "hh" for job in result.jobs):
            raise HTTPException(503, result.source_errors["hh"])
        blocked_keys = outgoing.blocked_keys()
        blocked = {identifier for url in blocked_keys if (identifier := vacancy_id(url))}
        items = []
        counted = set()
        skipped = 0
        for job in result.jobs:
            identifier = vacancy_id(job.url) if job.source == "hh" else ""
            if not identifier or identifier in counted:
                continue
            counted.add(identifier)
            if identifier in blocked or result.is_listed_in(job, blocked_keys):
                skipped += 1
                continue
            items.append({"title": job.title, "company": job.company, "url": job.url})
        plan = applications.save_hh_preview([item["url"] for item in items], datetime.now(timezone.utc)) if items else None
        return {"id": plan, "items": items, "skipped": skipped, "source_error": result.source_errors.get("hh", ""),
                "letter": DEFAULT_HH_BODY}

    def remaining_plan(identifier: str):
        urls = applications.hh_preview(identifier, datetime.now(timezone.utc))
        if urls is None:
            raise HTTPException(404, "Предпросмотр устарел. Сформируйте список HH заново.")
        blocked = blocked_hh_ids()
        remaining = [url for url in urls if vacancy_id(url) not in blocked]
        return {"urls": remaining, "skipped": len(urls) - len(remaining)}

    @router.post("/{identifier}/send", status_code=202)
    def send(identifier: str, data: Optional[HhSend] = None):
        letter = data.letter.strip() if data is not None else DEFAULT_HH_BODY
        if not letter:
            raise HTTPException(422, "Добавьте сопроводительное письмо для откликов HH.")
        current = queue.status(identifier)
        if current:
            return {"id": identifier}
        plan = remaining_plan(identifier)
        if not plan["urls"]:
            raise HTTPException(409, "Все вакансии из списка уже обработаны.")
        return start("send", {**plan, "letter": letter}, identifier)

    @router.post("/connect/{site}", status_code=202)
    def connect(site: Literal["hh.ru", "rabota.by"]):
        return start("connect", {"site": site})

    @router.get("/status")
    def status(response: Response, id: str = ""):
        response.headers["Cache-Control"] = "no-store"
        latest = queue.status()
        return {"online": monotonic() - last_seen <= 15 or bool(latest and latest["state"] in {"running", "verification"}),
                "task": queue.status(id) if id else latest}

    @router.post("/worker/claim", dependencies=[Depends(worker_auth)])
    def claim():
        nonlocal last_seen
        last_seen = monotonic()
        task = queue.claim()
        if task and task["kind"] == "send":
            blocked = blocked_hh_ids()
            urls = [url for url in task["urls"] if vacancy_id(url) not in blocked]
            task["skipped"] += len(task["urls"]) - len(urls)
            task["urls"] = urls
        return task

    @router.put("/worker/{identifier}", dependencies=[Depends(worker_auth)])
    def progress(identifier: str, result: WorkerResult):
        nonlocal last_seen
        last_seen = monotonic()
        if not queue.update(identifier, **result.model_dump()):
            raise HTTPException(409, "Задача HH уже завершена.")
        return {"ok": True}

    @router.get("/{identifier}")
    def load(identifier: str, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return remaining_plan(identifier)

    return router
