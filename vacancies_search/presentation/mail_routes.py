import asyncio
from datetime import datetime, timezone
from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from vacancies_search.domain.mail import MailDraft, is_email_address, render_template
from vacancies_search.domain.models import Job, SearchResult
from vacancies_search.domain.telegram import telegram_username, valid_telegram_caption
from vacancies_search.infrastructure.sqlite_apply import PublicApplications
from vacancies_search.infrastructure.sqlite_mail import MissingResumeError, SqliteMail


MAX_RESUME_SIZE = 5 * 1024 * 1024


class MailTemplate(BaseModel):
    subject: str = Field(max_length=500)
    body: str = Field(max_length=20000)


class MailInput(MailTemplate):
    url: str = Field(min_length=1, max_length=8192)
    title: str = Field(min_length=1, max_length=500)
    company: str = Field(default="", max_length=500)
    source: str = Field(default="", max_length=255)
    recipient: str = Field(max_length=254)
    send_at: Optional[datetime] = None


def local_mail_request(request: Request) -> None:
    origin = request.headers.get("origin")
    if request.url.hostname not in {"localhost", "127.0.0.1", "::1"} or (
        origin is not None and origin != str(request.base_url).rstrip("/")
    ):
        raise HTTPException(403, "Откройте дашборд по локальному адресу.")


def mail_routes(
    store: SqliteMail, sender: Optional[str], config_error: str,
    batch_search: Callable[[str], SearchResult], contacts: PublicApplications,
    telegram_status: Optional[Callable[[], tuple[bool, str]]] = None,
) -> APIRouter:
    telegram = store.channel == "telegram"
    router = APIRouter(prefix="/api/telegram" if telegram else "/api/mail",
                       tags=["Telegram" if telegram else "Почта"], dependencies=[Depends(local_mail_request)])

    def channel_status() -> tuple[bool, str]:
        if telegram and telegram_status:
            return telegram_status()
        return bool(sender), config_error

    def require_sender() -> None:
        ready, detail = channel_status()
        if not ready:
            raise HTTPException(503, detail or "Сначала настройте SMTP.")

    @router.get("")
    def mailbox(response: Response):
        response.headers["Cache-Control"] = "no-store"
        ready, detail = channel_status()
        return {"sender": sender, "config_error": detail, "ready": ready, "items": store.list(), "resume": store.resume_info()}

    @router.put("/resume")
    async def upload_resume(request: Request, filename: str):
        filename = filename.strip()
        if (len(filename) > 200 or not filename.lower().endswith(".pdf") or len(filename) <= 4
                or any(char in "/\\" or not char.isprintable() for char in filename)):
            raise HTTPException(422, "Выберите файл с расширением PDF.")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/pdf":
            raise HTTPException(415, "Резюме должно быть в формате PDF.")
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_RESUME_SIZE:
                raise HTTPException(413, "Максимальный размер PDF — 5 МБ.")
            content.extend(chunk)
        if not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF"):
            raise HTTPException(422, "Файл не похож на PDF.")
        return await asyncio.to_thread(store.save_resume, filename, bytes(content))

    @router.get("/template")
    def template(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return store.template()

    @router.put("/template", status_code=204)
    def save_template(data: MailTemplate) -> Response:
        subject = data.subject.strip()
        if not subject or not data.body.strip() or "\r" in subject or "\n" in subject:
            raise HTTPException(422, "Проверьте тему и текст шаблона.")
        store.save_template(subject, data.body)
        return Response(status_code=204)

    @router.post("", status_code=201)
    def enqueue(data: MailInput):
        require_sender()
        job = Job(data.source, data.title, data.company, data.url.strip())
        recipient = data.recipient.strip()
        if telegram:
            username = telegram_username(recipient)
            if not job.key or not username:
                raise HTTPException(422, "Проверьте ссылку вакансии и @username Telegram.")
            if not valid_telegram_caption(data.body):
                raise HTTPException(422, "Подпись к PDF в Telegram должна содержать от 1 до 1024 символов.")
            recipient = f"@{username}"
        elif not job.key or not is_email_address(recipient):
            raise HTTPException(422, "Проверьте ссылку вакансии и адрес получателя.")
        subject = data.subject.strip()
        if not subject or not data.body.strip() or "\r" in subject or "\n" in subject:
            raise HTTPException(422, "Проверьте тему и текст письма.")
        now = datetime.now(timezone.utc)
        when = data.send_at
        if when is not None and (when.tzinfo is None or when < now):
            raise HTTPException(422, "Выберите будущее время или отправку сейчас.")
        try:
            identifier = store.enqueue(job, recipient, subject, data.body, when.astimezone(timezone.utc) if when else now)
        except MissingResumeError as error:
            raise HTTPException(409, str(error)) from error
        if identifier is None:
            raise HTTPException(409, "На эту вакансию или этому получателю уже есть отклик." if telegram
                                else "На этот адрес или по этой вакансии уже есть отклик в очереди или истории.")
        return {"id": identifier}

    @router.post("/batch/preview")
    def preview_batch(request: Request, response: Response):
        if not telegram:
            require_sender()
        response.headers["Cache-Control"] = "no-store"
        resume = store.resume_info()
        if not resume:
            raise HTTPException(409, "Сначала загрузите резюме в PDF.")
        result = batch_search(request.url.query)
        blocked = store.blocked_keys()
        template = store.template()
        drafts = []
        items = []
        missing_contact = "no_telegram" if telegram else "no_email"
        skipped = {missing_contact: 0, "already_applied": 0, "duplicate_recipient": 0}
        if telegram:
            skipped["caption_too_long"] = 0
        blocked_recipients = store.blocked_recipients()
        inspected = contacts.resolve([job for job in result.jobs if job.key not in blocked])
        scan = {key: sum(item.status == key for item in inspected.values())
                for key in ("checked", "pending", "unavailable")}
        scan["found"] = sum(bool(item.telegram_url if telegram else item.email) and item.status == "checked"
                            for item in inspected.values())
        for job in result.jobs:
            if job.key in blocked:
                skipped["already_applied"] += 1
                continue
            options = inspected[job.key]
            handle = telegram_username(options.telegram_url) if telegram else ""
            recipient = f"@{handle}" if handle else "" if telegram else options.email
            if not recipient:
                skipped[missing_contact] += 1
                continue
            if recipient.casefold() in blocked_recipients:
                skipped["duplicate_recipient"] += 1
                continue
            subject, body = render_template(template, job)
            if telegram and not valid_telegram_caption(body):
                skipped["caption_too_long"] += 1
                continue
            blocked_recipients.add(recipient.casefold())
            vacancy = Job(job.source, job.title, job.company, job.url)
            drafts.append(MailDraft(vacancy, recipient, subject, body))
            items.append({"title": job.title, "company": job.company, "url": job.url,
                          "recipient": recipient, "subject": subject, "body": body})
        identifier = store.save_preview(drafts, resume["id"], datetime.now(timezone.utc)) if drafts else None
        return {"id": identifier, "items": items, "resume": resume, "skipped": skipped, "scan": scan,
                "fetched_at": result.fetched_at.isoformat(),
                "failed_sources": list(result.source_errors)}

    @router.post("/batch/{identifier}/confirm", status_code=201)
    def confirm_batch(identifier: str):
        require_sender()
        try:
            queued, skipped = store.enqueue_preview(identifier, datetime.now(timezone.utc))
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return {"queued": queued, "skipped": skipped}

    @router.delete("/{identifier}", status_code=204)
    def cancel(identifier: str) -> Response:
        if not store.cancel(identifier):
            raise HTTPException(409, "Отмена доступна, пока отклик ожидает отправки.")
        return Response(status_code=204)

    return router
