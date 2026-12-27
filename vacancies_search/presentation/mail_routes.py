import asyncio
from datetime import datetime, timezone
from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from vacancies_search.application.search import SearchProgress
from vacancies_search.domain.mail import ApplicationLanguage, MailDraft, application_language, is_email_address, render_template
from vacancies_search.domain.models import Job, SearchKind, SearchResult
from vacancies_search.domain.telegram import (
    TELEGRAM_BOT_APPLICATION, telegram_manual_contact, telegram_username, valid_telegram_caption,
)
from vacancies_search.infrastructure.catalog import source_search_kind
from vacancies_search.infrastructure.sqlite_apply import PublicApplications
from vacancies_search.infrastructure.sqlite_mail import MissingResumeError, SqliteMail
from vacancies_search.presentation.progress import PROGRESS_STREAM, stream_progress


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
    language: ApplicationLanguage = "ru"
    resume_id: Optional[int] = Field(default=None, ge=1)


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
    def mailbox(response: Response, kind: Optional[SearchKind] = None):
        response.headers["Cache-Control"] = "no-store"
        ready, detail = channel_status()
        resumes = store.resumes()
        items = [item for item in store.list() if kind is None or source_search_kind(item["source"]) == kind]
        return {"sender": sender, "config_error": detail, "ready": ready, "items": items,
                "resume": resumes.get("ru"), "resumes": resumes}

    @router.put("/resume")
    async def upload_resume(request: Request, filename: str, language: ApplicationLanguage = "ru"):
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
        return await asyncio.to_thread(store.save_resume, filename, bytes(content), language)

    @router.get("/template")
    def template(response: Response, language: ApplicationLanguage = "ru"):
        response.headers["Cache-Control"] = "no-store"
        return store.template(language)

    @router.put("/template", status_code=204)
    def save_template(data: MailTemplate, language: ApplicationLanguage = "ru") -> Response:
        subject = data.subject.strip()
        if not subject or not data.body.strip() or "\r" in subject or "\n" in subject:
            raise HTTPException(422, "Проверьте тему и текст шаблона.")
        store.save_template(subject, data.body, language)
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
            if telegram_manual_contact(recipient):
                raise HTTPException(422, TELEGRAM_BOT_APPLICATION)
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
            identifier = store.enqueue(
                job, recipient, subject, data.body, when.astimezone(timezone.utc) if when else now,
                language=data.language, resume_id=data.resume_id,
            )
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
        return preview_response(request, response, [store])

    def available_stores() -> list[SqliteMail]:
        candidates = [store] if sender else []
        if alternate is not None and telegram_status and telegram_status()[0]:
            candidates.append(alternate)
        if not candidates:
            raise HTTPException(503, "Подключите SMTP или Telegram.")
        return candidates

    def preview_response(request: Request, response: Response, stores: list[SqliteMail], *, auto=False):
        query = request.url.query
        if PROGRESS_STREAM in request.headers.get("accept", ""):
            return stream_progress(
                lambda progress: preview(query, stores, auto=auto, progress=progress),
                "Не удалось подготовить список получателей. Попробуйте ещё раз.",
            )
        response.headers["Cache-Control"] = "no-store"
        return preview(query, stores, auto=auto)

    def preview(
        query: str, stores: list[SqliteMail], *, auto=False, progress: Optional[SearchProgress] = None,
    ):
        resumes = store.resumes()
        if not resumes:
            raise HTTPException(409, "Сначала загрузите резюме в PDF.")
        result = batch_search(query)
        blocked = store.blocked_keys()
        drafts = []
        items = []
        telegram_forms = []
        missing_contact = "no_contact" if auto else "no_telegram" if telegram else "no_email"
        skipped = {missing_contact: 0, "already_applied": 0, "duplicate_recipient": 0}
        if any(candidate.channel == "telegram" for candidate in stores):
            skipped["caption_too_long"] = 0
        channels = [(candidate.channel, {lang: candidate.template(lang) for lang in ("ru", "en")},
                     candidate.blocked_recipients()) for candidate in stores]
        candidates = [job for job in result.jobs if not result.is_listed_in(job, blocked)]
        inspected = contacts.resolve(candidates, max_pages=len(candidates), progress=progress)
        scan = {key: sum(item.status == key for item in inspected.values())
                for key in ("checked", "pending", "unavailable")}
        scan["found"] = sum(
            item.status == "checked" and any(item.telegram_url if channel == "telegram" else item.email
                                              for channel, _, _ in channels)
            for item in inspected.values()
        )
        for job in result.jobs:
            if result.is_listed_in(job, blocked):
                skipped["already_applied"] += 1
                continue
            options = inspected[job.key]
            handle = telegram_username(options.telegram_url)
            language = application_language(job)
            resume = resumes.get(language)
            skip = missing_contact
            bot_link = ""
            for channel, templates, recipients in channels:
                is_telegram = channel == "telegram"
                recipient = (f"@{handle}" if handle else "") if is_telegram else options.email
                if not recipient:
                    continue
                if is_telegram and telegram_manual_contact(options.telegram_url):
                    bot_link = options.telegram_url
                    continue
                if resume is None:
                    skip = f"missing_resume_{language}"
                    continue
                if recipient.casefold() in recipients:
                    skip = "duplicate_recipient"
                    continue
                subject, body = render_template(templates[language], job, language)
                if is_telegram and not valid_telegram_caption(body):
                    skip = "caption_too_long"
                    continue
                recipients.add(recipient.casefold())
                vacancy = Job(job.source, job.title, job.company, job.url)
                drafts.append(MailDraft(vacancy, recipient, subject, body, channel, resume["id"]))
                items.append({"title": job.title, "company": job.company, "url": job.url,
                              "recipient": recipient, "subject": subject, "body": body, "channel": channel,
                              "language": language, "resume_filename": resume["filename"]})
                break
            else:
                if bot_link:
                    telegram_forms.append({"title": job.title, "url": job.url, "telegram_url": bot_link})
                else:
                    skipped[skip] = skipped.get(skip, 0) + 1
        identifier = None
        if drafts and (progress is None or not scan["pending"]):
            identifier = store.save_preview(drafts, datetime.now(timezone.utc), auto=auto)
        return {"id": identifier, "items": items, "resume": resumes.get("ru") or resumes.get("en"),
                "skipped": skipped, "scan": scan, "telegram_forms": telegram_forms,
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
            return preview_response(request, response, available_stores(), auto=True)

        @router.post("/batch/auto/{identifier}/confirm", status_code=201)
        def confirm_auto_batch(identifier: str):
            return confirm(identifier, {candidate.channel for candidate in available_stores()})

    @router.delete("/{identifier}", status_code=204)
    def cancel(identifier: str) -> Response:
        if not store.cancel(identifier):
            raise HTTPException(409, "Отмена доступна, пока отклик ожидает отправки.")
        return Response(status_code=204)

    return router
