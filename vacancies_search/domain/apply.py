from dataclasses import dataclass
import re
from urllib.parse import urlsplit


_ATS_PATHS = {
    "boards.greenhouse.io": ("greenhouse", r"/[^/]+/jobs/[0-9]+/?"),
    "job-boards.greenhouse.io": ("greenhouse", r"/[^/]+/jobs/[0-9]+/?"),
    "boards.eu.greenhouse.io": ("greenhouse", r"/[^/]+/jobs/[0-9]+/?"),
    "job-boards.eu.greenhouse.io": ("greenhouse", r"/[^/]+/jobs/[0-9]+/?"),
    "jobs.lever.co": ("lever", r"/[^/]+/[0-9a-f-]{36}(?:/apply)?/?"),
    "jobs.eu.lever.co": ("lever", r"/[^/]+/[0-9a-f-]{36}(?:/apply)?/?"),
    "jobs.ashbyhq.com": ("ashby", r"/[^/]+/[0-9a-f-]{36}(?:/application)?/?"),
}


def https_url(value: str) -> str:
    if not value or any(char.isspace() or char == "\\" for char in value):
        return ""
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.netloc and url.hostname and url.username is None and url.port is None:
            return value
    except ValueError:
        pass
    return ""


def application_provider(value: str) -> str:
    if not https_url(value):
        return ""
    url = urlsplit(value)
    if url.hostname == "career.habr.com" and re.fullmatch(r"/vacancies/[0-9]+/?", url.path):
        return "habr"
    provider, path = _ATS_PATHS.get(url.hostname, ("", ""))
    return provider if provider and re.fullmatch(path, url.path) else ""


@dataclass(frozen=True)
class ApplyOptions:
    email: str = ""
    site_url: str = ""
    telegram_url: str = ""
    status: str = "unsupported"

    @property
    def provider(self) -> str:
        return application_provider(self.site_url)
