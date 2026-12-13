from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from urllib.parse import quote

from vacancies_search.domain.models import Job, SearchRequest, SearchResult
from vacancies_search.domain.policies import belarus_status, english_status, geographic_location, publication_age


BUCKET_TITLES = {
    "last_24_hours": "Последние 24 часа",
    "last_3_days": "От 24 часов до 3 дней",
    "last_7_days": "От 3 до 7 дней",
    "older": "Старше 7 дней",
    "unknown": "Дата публикации не указана или некорректна",
}
PERIODS = {
    "24h": ("last_24_hours",),
    "3d": ("last_24_hours", "last_3_days"),
    "7d": ("last_24_hours", "last_3_days", "last_7_days"),
    "all": tuple(BUCKET_TITLES),
}
FORMATS = {"remote": "удалённо", "hybrid": "гибрид", "office": "офис", "unknown": "формат не указан"}
ENGAGEMENT_LABELS = {"project": "проект", "part-time": "частичная занятость", "unknown": "тип не указан"}
PAYMENT_LABELS = {"fixed": "за проект", "hourly": "почасовая", "unknown": "тип оплаты не указан"}


def _md(value: str) -> str:
    value = " ".join(value.split())
    value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_\[\]~!])", r"\\\1", value)


def _date(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def short_description(job: Job, keywords: tuple[str, ...]) -> str:
    text = " ".join((job.summary or job.description).split())
    if not job.summary and keywords:
        sentences = re.split(r"(?<=[.!?])\s+", text)
        text = next((
            sentence for sentence in sentences
            if len(sentence) >= 35 and any(word.casefold() in sentence.casefold() for word in keywords)
        ), text)
    if len(text) > 240:
        head = text[:237]
        end = head.rfind(" ")
        return (head[:end] if end > 180 else head) + "…"
    return text


def _job_block(job: Job, request: SearchRequest, now: datetime) -> list[str]:
    title = _md(job.title)
    company = f" — {_md(job.company)}" if job.company else ""
    link = quote(job.url, safe=":/?#[]@!$&'*+,;=%~")
    details = [_md(job.source)]
    if publication_age(job, now) is not None:
        if job.publication_day_only:
            day = job.published_at.astimezone(timezone(timedelta(hours=3))).date()
            details.append(f"{day} (известен день)")
        else:
            details.append(_date(job.published_at))
    elif job.updated_at:
        details.append(f"обновлено {_date(job.updated_at)}")
    details.append(_md(geographic_location(job)) or "география не указана")
    details.append(" / ".join(FORMATS.get(mode, FORMATS["unknown"]) for mode in (job.work_modes or (job.work_mode,))))
    if request.kind == "freelance":
        details.append(ENGAGEMENT_LABELS[job.engagement])
        if job.budget:
            details.append(f"бюджет {_md(job.budget)}")
        if job.payment != "unknown":
            details.append(PAYMENT_LABELS[job.payment])
        if job.duration:
            details.append(f"срок {_md(job.duration)}")
    if request.english != "any":
        details.append({
            "required": "английский требуется",
            "not-required": "английский необязателен",
            "unknown": "английский не указан",
        }[english_status(job.description)])
    if request.belarus != "any":
        details.append({
            "yes": "в объявлении указаны Беларусь или worldwide",
            "no": "обнаружено ограничение по стране",
            "unknown": "доступность из Беларуси не указана",
        }[belarus_status(job)])
    lines = [f"- [{title}]({link}){company}", f"  — {' · '.join(details)}"]
    if description := short_description(job, request.keywords):
        lines.append(f"  — {_md(description)}")
    return lines


def render_markdown(request: SearchRequest, result: SearchResult, now: datetime | None = None) -> str:
    keywords = ", ".join(request.keywords) or "без ключевых слов"
    location_filters = list(request.location_terms)
    if request.location_status != "any":
        location_filters.append({"known": "только с географией", "unknown": "география не указана"}[request.location_status])
    location_filter = ", ".join(location_filters) or "любая"
    filters = [request.company, ", ".join(request.tags), request.source_filter]
    if request.engagement != "any":
        filters.append(ENGAGEMENT_LABELS[request.engagement])
    if request.payment != "any":
        filters.append(PAYMENT_LABELS[request.payment])
    filters_line = " · ".join(_md(value) for value in filters if value)
    lines = [
        "# Отчёт по фрилансу" if request.kind == "freelance" else "# Отчёт по вакансиям", "",
        f"Сформирован {_date(now or result.fetched_at)}",
        f"Поиск: {_md(keywords)} · локация: {_md(location_filter)} · период: {request.age} · найдено: {result.total} · показано: {len(result.jobs)}",
        f"Ответили: {_md(', '.join(result.sources_succeeded)) or 'ни один источник'}",
        "",
    ]
    if filters_line:
        lines.extend([f"Дополнительные фильтры — {filters_line}", ""])
    for bucket in PERIODS[request.age]:
        jobs = result.buckets[bucket]
        lines.extend([f"## {BUCKET_TITLES[bucket]} ({len(jobs)})", ""])
        for job in jobs:
            lines.extend(_job_block(job, request, now or result.fetched_at))
        if not jobs:
            lines.append("В этом периоде совпадений нет.")
        lines.append("")
    if result.source_errors:
        lines.extend(["## Ошибки источников", ""])
        lines.extend(f"- {_md(source)} — {_md(error)}" for source, error in result.source_errors.items())
    return "\n".join(lines).rstrip() + "\n"
