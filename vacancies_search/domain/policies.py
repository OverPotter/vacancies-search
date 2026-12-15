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


NON_GEOGRAPHIC_LOCATION = re.compile(
    r"(?:(?:формат(?: работы)?|workplace)\s*:\s*)?(?:"
    r"(?:remote(?:ly)?|hybrid|on[ -]?site|office|work from home|(?:можно\s+)?удал[её]н\w*|гибрид\w*|офис)"
    r"(?:\s*(?:или|or|/)\s*(?:удал[её]н\w*|гибрид\w*|офис|remote|hybrid|office))*|"
    r"unknown|not (?:specified|stated)|n/a|не указан[ао]?|"
    r"(?:полная|частичная) занятость|full[ -]time|part[ -]time|контракт)",
    re.IGNORECASE,
)
RUSSIAN_LOCATION = re.compile(
    r"\b(?:росси[яию]|рф|russia|russian federation|москва|moscow|санкт[- ]петербург|"
    r"(?:saint|st\.?) petersburg|спб|новосибирск|екатеринбург|казань|нижний новгород|"
    r"краснодар|ростов[- ]на[- ]дону|уфа|самара|пермь|красноярск|омск|челябинск)\b",
    re.IGNORECASE,
)


def geographic_location(job: Job) -> str:
    parts = re.split(r"[,;·|()]+|\s+/\s+", job.location)
    locations = [" ".join(part.split()).strip(" -–—") for part in parts]
    return ", ".join(
        part for part in locations
        if part and not NON_GEOGRAPHIC_LOCATION.fullmatch(part)
        and not re.match(r"^(?:(?:от|до)\s+)?[\d$€₽£]", part, re.IGNORECASE)
    )


def matches_location(job: Job, request: SearchRequest) -> bool:
    if not request.location_terms and request.location_status == "any":
        return True
    location = geographic_location(job).casefold()
    if request.location_status == "known" and not location:
        return False
    if request.location_status == "unknown" and location:
        return False
    if not request.location_terms:
        return True
    terms = [term.casefold() for term in request.location_terms]
    if not location:
        return "unknown" in terms
    for term in terms:
        if term == "unknown":
            continue
        if term == "worldwide":
            if re.search(WORLDWIDE, location) and not re.search(EXCLUSION, location):
                return True
        elif re.search(rf"(?<!\w){re.escape(term)}(?!\w)", location):
            return True
    return False


WORK_PATTERNS = {
    "hybrid": r"\b(?:hybrid|гибрид\w*)\b",
    "remote": r"\b(?:remote(?:ly)?|work from home|удал[её]н\w*|дистанцион\w*)\b",
    "office": r"\b(?:on[ -]?site|in[ -]office|офис|офисн\w*|(?:в|из) офис[еа])\b",
}


def detect_work_modes(text: str) -> tuple[str, ...]:
    return tuple(mode for mode, pattern in WORK_PATTERNS.items() if re.search(pattern, text, re.IGNORECASE))


def detect_work_mode(text: str, explicit_remote: bool = False) -> str:
    if explicit_remote:
        return "remote"
    return next(iter(detect_work_modes(text)), "unknown")


def matches_keywords(job: Job, keywords: tuple[str, ...]) -> bool:
    text = " ".join((job.title, job.description, " ".join(job.tags))).casefold()
    for keyword in keywords:
        term = re.escape(keyword.strip().casefold())
        if term and not re.search(rf"(?<!\w){term}(?!\w)", text):
            return False
    return True


def matches_request(job: Job, request: SearchRequest) -> bool:
    if request.source_filter and job.source != request.source_filter:
        return False
    if request.engagement != "any" and job.engagement != request.engagement:
        return False
    if request.payment != "any" and job.payment != request.payment:
        return False
    modes = job.work_modes or (job.work_mode,)
    if job.source != "telegram:job_python" and ("hybrid" in modes or "office" in modes):
        russian_hh_search = job.source == "hh" and set(request.hh_areas) == {"113"}
        russian = russian_hh_search or job.country_code == "RU" or (
            not job.country_code and (job.source == "trudvsem" or RUSSIAN_LOCATION.search(geographic_location(job)))
        )
        if russian:
            return False
    if not matches_keywords(job, request.keywords):
        return False
    if request.company.strip().casefold() not in job.company.casefold():
        return False
    if request.tags:
        tags = {tag.strip().casefold() for tag in job.tags}
        if not any(tag.strip().casefold() in tags for tag in request.tags):
            return False
    if request.english != "any" and english_status(job.description) != request.english:
        return False
    if request.belarus != "any" and belarus_status(job) != request.belarus:
        return False
    if not matches_location(job, request):
        return False
    return request.work_mode == "any" or request.work_mode in modes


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
