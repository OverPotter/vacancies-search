from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Optional

from .models import AGE_WINDOWS, Job, SearchRequest


ENGLISH = r"(?:\benglish\b|\bанглийск\w*)"
LANGUAGE_LEVEL = r"(?:\b[abc][12]\b|upper[- ]intermediate|intermediate|fluent|advanced|proficien\w*|свободн\w*|разговорн\w*)"
REQUIRED = r"(?:requir\w*|must(?: have)?|обязател\w*|необходим\w*|требуется|знание|владение)"
OPTIONAL = r"(?:not required|optional|nice[ -]to[ -]have|a plus|preferred|плюсом|желател\w*|не\s+(?:обязател\w*|требуется|нужен))"
BELARUS = r"(?:\bbelarus\b|\bminsk\b|\b(?:беларус|белорус|минск)\w*)"
WORLDWIDE = r"(?:worldwide|anywhere in the world|из любой (?:страны|точки мира)|по всему миру)"
EXCLUSION = r"(?:except|excluding|outside of|исключая|кроме|за исключением)"
NEAR = r"[^\n.!?;]{0,32}"


def _near(text: str, left: str, right: str) -> bool:
    return bool(re.search(rf"(?:{left}{NEAR}{right}|{right}{NEAR}{left})", text))


def english_status(description: str) -> str:
    text = description.casefold()
    clauses = re.split(r"[.!?;\n]+", text)
    optional = False
    for clause in clauses:
        if _near(clause, ENGLISH, OPTIONAL):
            optional = True
        elif _near(clause, ENGLISH, REQUIRED) or _near(clause, ENGLISH, LANGUAGE_LEVEL):
            return "required"
    return "not-required" if optional else "unknown"


def belarus_status(job: Job) -> str:
    location = job.location.casefold()
    description = job.description.casefold()
    if _near(location, BELARUS, EXCLUSION) or _near(description, BELARUS, EXCLUSION):
        return "no"
    if re.search(BELARUS, location):
        return "yes"
    if re.search(WORLDWIDE, location) and not re.search(EXCLUSION, f"{location} {description}"):
        return "yes"
    if re.search(rf"(?:work|hire|candidates?|работ\w+|нанима\w+)[^.!?;]{{0,28}}(?:from|based in|из|в)\s+{BELARUS}", description):
        return "yes"
    if re.search(r"\b(?:eu|european union|us|usa|uk|united states|united kingdom)\s+only\b|\bтолько\s+(?:в\s+|из\s+)?(?:ес|рф|росси\w*)\b", f"{location} {description}"):
        return "no"
    return "unknown"


WORK_PATTERNS = {
    "hybrid": r"\b(?:hybrid|гибрид\w*)\b",
    "remote": r"\b(?:remote(?:ly)?|work from home|удал[её]н\w*|дистанцион\w*)\b",
    "office": r"\b(?:on[ -]?site|in[ -]office|офис|офисн\w*|работа в офисе)\b",
}


def detect_work_modes(text: str) -> tuple[str, ...]:
    return tuple(mode for mode, pattern in WORK_PATTERNS.items() if re.search(pattern, text, re.IGNORECASE))


def detect_work_mode(text: str, explicit_remote: bool = False) -> str:
    if explicit_remote:
        return "remote"
    return next(iter(detect_work_modes(text)), "unknown")


def matches_request(job: Job, request: SearchRequest) -> bool:
    text = " ".join((job.title, job.description, " ".join(job.tags))).casefold()
    for keyword in request.keywords:
        term = re.escape(keyword.strip().casefold())
        if term and not re.search(rf"(?<!\w){term}(?!\w)", text):
            return False
    if request.english != "any" and english_status(job.description) != request.english:
        return False
    if request.belarus != "any" and belarus_status(job) != request.belarus:
        return False
    return request.work_mode == "any" or request.work_mode in (job.work_modes or (job.work_mode,))


def publication_age(job: Job, now: datetime) -> Optional[timedelta]:
    if job.published_at is None or job.published_at > now:
        return None
    return now - job.published_at


def age_band(job: Job, now: datetime) -> str:
    age = publication_age(job, now)
    if age is None:
        return "unknown"
    if age <= timedelta(hours=24):
        return "last_24_hours"
    if age <= timedelta(days=3):
        return "last_3_days"
    if age <= timedelta(days=7):
        return "last_7_days"
    return "older"


def within_age(job: Job, window: str, now: datetime) -> bool:
    if window == "all":
        return True
    age = publication_age(job, now)
    return age is not None and age <= timedelta(hours=AGE_WINDOWS[window])
