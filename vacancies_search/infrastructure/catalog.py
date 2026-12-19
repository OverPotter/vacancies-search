from __future__ import annotations

import re
import os
from pathlib import Path
from typing import Sequence
from urllib.parse import urlsplit

from vacancies_search.application.search import VacancySource
from vacancies_search.domain.models import SearchKind
from .ats import AshbySource, GreenhouseSource, LeverSource
from .feeds import RssSource
from .freelance import FreelancehuntSource, FreelanceRuSource
from .guru import GuruSource
from .international import DevITJobsSource, WorkingNomadsSource
from .international_freelance import JobicyFreelanceSource, WeWorkRemotelyFreelanceSource
from .python_org import PythonOrgSource
from .job_boards import (
    ArbeitnowSource, HhSource, HimalayasSource, JobicySource,
    RemoteOkSource, RemotiveSource, TrudVsemSource,
)
from .telegram import FreelanceTelegramSource, PrivateTelegramSource, TelegramSource


PUBLIC_SOURCES = {
    "habr": RssSource("habr", "https://career.habr.com/vacancies/rss", search_field="q"),
    "hh": HhSource(),
    "trudvsem": TrudVsemSource(),
    "arbeitnow": ArbeitnowSource(),
    "jobicy": JobicySource(),
    "remoteok": RemoteOkSource(),
    "himalayas": HimalayasSource(),
    "remotive": RemotiveSource(),
    "pythonorg": PythonOrgSource("pythonorg", "https://www.python.org/jobs/feed/rss/"),
    "wwr": RssSource("wwr", "https://weworkremotely.com/categories/remote-programming-jobs.rss", remote=True),
    "workingnomads": WorkingNomadsSource(),
    "devitjobs_uk": DevITJobsSource("devitjobs_uk", "https://devitjobs.uk"),
    "devitjobs_na": DevITJobsSource("devitjobs_na", "https://devitjobs.com"),
    "germantechjobs": DevITJobsSource("germantechjobs", "https://germantechjobs.de"),
    "swissdevjobs": DevITJobsSource("swissdevjobs", "https://swissdevjobs.ch"),
}
ATS_SOURCES = {"greenhouse": GreenhouseSource, "ashby": AshbySource, "lever": LeverSource}
DEFAULT_TELEGRAM = (
    "job_python", "pythonrabota", "workingincrypto", "python_vakansii_jobs", "jobs404",
    "remote_python_jobs", "dev_jobs_remote",
)
PRIVATE_TELEGRAM_INVITE = "rEFRM0YtZRUyYzli"
PRIVATE_TELEGRAM_SOURCE = "telegram:it_match_private"
DEFAULT_SOURCES = (*PUBLIC_SOURCES, *(f"telegram:{channel}" for channel in DEFAULT_TELEGRAM), PRIVATE_TELEGRAM_SOURCE)
FREELANCE_SOURCES = {
    "freelancehunt": FreelancehuntSource(),
    "freelance_ru": FreelanceRuSource(),
    "telegram:itfreelancers": FreelanceTelegramSource("itfreelancers"),
    "guru": GuruSource(),
    "jobicy_freelance": JobicyFreelanceSource(),
    "wwr_freelance": WeWorkRemotelyFreelanceSource(),
}
DEFAULT_FREELANCE_SOURCES = tuple(FREELANCE_SOURCES)


def source_search_kind(name: str) -> SearchKind:
    return "freelance" if name in FREELANCE_SOURCES else "vacancies"


def select_sources(names: Sequence[str], *, kind: str = "vacancies") -> list[VacancySource]:
    if kind == "freelance":
        sources = []
        for name in dict.fromkeys(names or DEFAULT_FREELANCE_SOURCES):
            if name not in FREELANCE_SOURCES:
                raise ValueError(f"{name!r} не входит в каталог фриланса")
            sources.append(FREELANCE_SOURCES[name])
        return sources
    sources = []
    for name in dict.fromkeys(names or DEFAULT_SOURCES):
        if name in PUBLIC_SOURCES:
            sources.append(PUBLIC_SOURCES[name])
            continue
        provider, _, board = name.partition(":")
        if name in FREELANCE_SOURCES:
            raise ValueError(f"для {name!r} выберите режим freelance")
        if provider == "telegram" and board:
            if name == PRIVATE_TELEGRAM_SOURCE:
                directory = Path(os.getenv("VACANCIES_TELEGRAM_SESSION_DIR", ".cache"))
                sources.append(PrivateTelegramSource(directory, PRIVATE_TELEGRAM_INVITE, "it_match_private"))
                continue
            sources.append(TelegramSource(board))
            continue
        if provider not in ATS_SOURCES or not re.fullmatch(r"[a-zA-Z0-9_-]+", board):
            raise ValueError(f"неизвестный источник {name!r}. Список доступен через команду sources")
        sources.append(ATS_SOURCES[provider](board))
    return list({source.name: source for source in sources}.values())


def custom_feeds(urls: Sequence[str]) -> list[VacancySource]:
    feeds = []
    for index, url in enumerate(dict.fromkeys(urls), start=1):
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None:
                raise ValueError
        except ValueError:
            raise ValueError("--rss ожидает HTTP(S)-адрес ленты без учётных данных") from None
        name = f"rss:{parsed.hostname}:{index}"
        feeds.append(RssSource(name, url))
    return feeds
