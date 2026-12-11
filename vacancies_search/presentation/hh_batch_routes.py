from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from vacancies_search.presentation.hh_browser import vacancy_site
from vacancies_search.presentation.mail_routes import local_mail_request


def vacancy_id(url: str) -> str:
    try:
        vacancy_site(url)
    except ValueError:
        return ""
    return urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]


def hh_batch_routes(applications, outgoing, search) -> APIRouter:
    router = APIRouter(prefix="/api/hh/batch", tags=["Отклики HH"], dependencies=[Depends(local_mail_request)])

    def blocked_hh_ids() -> set[str]:
        return {identifier for url in outgoing.blocked_keys() if (identifier := vacancy_id(url))}

    @router.post("/preview")
    def preview(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        result = search(request.url.query)
        if "hh" in result.source_errors and not any(job.source == "hh" for job in result.jobs):
            raise HTTPException(503, result.source_errors["hh"])
        blocked = blocked_hh_ids()
        items = []
        counted = set()
        skipped = 0
        for job in result.jobs:
            identifier = vacancy_id(job.url) if job.source == "hh" else ""
            if not identifier or identifier in counted:
                continue
            counted.add(identifier)
            if identifier in blocked:
                skipped += 1
                continue
            items.append({"title": job.title, "company": job.company, "url": job.url})
        plan = applications.save_hh_preview([item["url"] for item in items], datetime.now(timezone.utc)) if items else None
        return {"id": plan, "items": items, "skipped": skipped, "source_error": result.source_errors.get("hh", "")}

    @router.get("/{identifier}")
    def load(identifier: str, response: Response):
        response.headers["Cache-Control"] = "no-store"
        urls = applications.hh_preview(identifier, datetime.now(timezone.utc))
        if urls is None:
            raise HTTPException(404, "Предпросмотр устарел. Сформируйте список HH заново.")
        blocked = blocked_hh_ids()
        remaining = [url for url in urls if vacancy_id(url) not in blocked]
        return {"urls": remaining, "skipped": len(urls) - len(remaining)}

    return router
