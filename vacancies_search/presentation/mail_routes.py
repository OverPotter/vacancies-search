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
    *, alternate: Optional[SqliteMail] = None,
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
        return preview(request, response, [store])

    def available_stores() -> list[SqliteMail]:
        candidates = [store] if sender else []
        if alternate is not None and telegram_status and telegram_status()[0]:
            candidates.append(alternate)
        if not candidates:
            raise HTTPException(503, "Подключите SMTP или Telegram.")
        return candidates

    def preview(request: Request, response: Response, stores: list[SqliteMail], *, auto=False):
        response.headers["Cache-Control"] = "no-store"
        resume = store.resume_info()
        if not resume:
            raise HTTPException(409, "Сначала загрузите резюме в PDF.")
        result = batch_search(request.url.query)
        blocked = store.blocked_keys()
        drafts = []
        items = []
        missing_contact = "no_contact" if auto else "no_telegram" if telegram else "no_email"
        skipped = {missing_contact: 0, "already_applied": 0, "duplicate_recipient": 0}
        if any(candidate.channel == "telegram" for candidate in stores):
            skipped["caption_too_long"] = 0
        channels = [(candidate.channel, candidate.template(), candidate.blocked_recipients()) for candidate in stores]
        inspected = contacts.resolve([job for job in result.jobs if job.key not in blocked])
        scan = {key: sum(item.status == key for item in inspected.values())
                for key in ("checked", "pending", "unavailable")}
        scan["found"] = sum(
            item.status == "checked" and any(item.telegram_url if channel == "telegram" else item.email
                                              for channel, _, _ in channels)
            for item in inspected.values()
        )
        for job in result.jobs:
            if job.key in blocked:
                skipped["already_applied"] += 1
                continue
            options = inspected[job.key]
            handle = telegram_username(options.telegram_url)
            skip = missing_contact
            for channel, template, recipients in channels:
                is_telegram = channel == "telegram"
                recipient = (f"@{handle}" if handle else "") if is_telegram else options.email
                if not recipient:
                    continue
                if recipient.casefold() in recipients:
                    skip = "duplicate_recipient"
                    continue
                subject, body = render_template(template, job)
                if is_telegram and not valid_telegram_caption(body):
                    skip = "caption_too_long"
                    continue
                recipients.add(recipient.casefold())
                vacancy = Job(job.source, job.title, job.company, job.url)
                drafts.append(MailDraft(vacancy, recipient, subject, body, channel))
                items.append({"title": job.title, "company": job.company, "url": job.url,
                              "recipient": recipient, "subject": subject, "body": body, "channel": channel})
                break
            else:
                skipped[skip] += 1
        identifier = store.save_preview(drafts, resume["id"], datetime.now(timezone.utc), auto=auto) if drafts else None
        return {"id": identifier, "items": items, "resume": resume, "skipped": skipped, "scan": scan,
                "fetched_at": result.fetched_at.isoformat(),
                "failed_sources": list(result.source_errors)}

    @router.post("/batch/{identifier}/confirm", status_code=201)
    def confirm_batch(identifier: str):
        require_sender()
        return confirm(identifier)

    def confirm(identifier: str, available_channels: Optional[set[str]] = None):
        try:
            queued, skipped = store.enqueue_preview(identifier, datetime.now(timezone.utc), available_channels=available_channels)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return {"queued": queued, "skipped": skipped}

    if alternate is not None:
        @router.post("/batch/auto/preview")
        def preview_auto_batch(request: Request, response: Response):
            return preview(request, response, available_stores(), auto=True)

        @router.post("/batch/auto/{identifier}/confirm", status_code=201)
        def confirm_auto_batch(identifier: str):
            return confirm(identifier, {candidate.channel for candidate in available_stores()})

    @router.delete("/{identifier}", status_code=204)
    def cancel(identifier: str) -> Response:
        if not store.cancel(identifier):
            raise HTTPException(409, "Отмена доступна, пока отклик ожидает отправки.")
        return Response(status_code=204)

    return router
