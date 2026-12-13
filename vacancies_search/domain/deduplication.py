from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Iterable
from unicodedata import normalize
from urllib.parse import urlsplit

from .apply import application_provider
from .models import Job, canonical_job_url
from .policies import geographic_location


def _normalized(value: str) -> str:
    return re.sub(r"[\s\-‐‑‒–—]+", " ", normalize("NFKC", value).casefold()).strip()


def _listing_link(job: Job) -> tuple[str, str, str] | None:
    for link in (job.url, job.apply_url):
        canonical = canonical_job_url(link)
        if not canonical:
            continue
        url = urlsplit(canonical)
        if url.hostname in {"www.workingnomads.com", "workingnomads.com"}:
            match = re.fullmatch(r"(?:/job/go/|/jobs/[^/]+-)([0-9]+)", url.path)
            if match:
                return "workingnomads", "", match[1]
        if url.hostname == "freelancehunt.com":
            match = re.fullmatch(r"/project/[^/]+/([0-9]+)\.html", url.path)
            if match:
                return "freelancehunt", "", match[1]
        provider = application_provider(link)
        if provider:
            path = url.path
            if provider in {"ashby", "lever"}:
                path = path.removesuffix("/application" if provider == "ashby" else "/apply")
            region = "eu" if ".eu." in url.hostname else ""
            return provider, region, path
    if job.source.startswith("telegram:") and (job.engagement != "unknown" or job.payment != "unknown"):
        description = _normalized(job.description)
        if len(description) >= 120:
            return "freelance-telegram", _normalized(job.title), description
    return None


def _listing_details(job: Job) -> tuple | None:
    title = _normalized(job.title)
    company = _normalized(job.company)
    location = tuple(sorted({_normalized(place) for place in geographic_location(job).split(", ")} - {""}))
    modes = tuple(sorted(set(job.work_modes or (job.work_mode,)) - {"unknown"}))
    if title and company not in {"", "confidential", "anonymous", "не указана"} and (location or modes == ("remote",)):
        return title, company, location, modes, job.engagement, job.payment, _normalized(job.budget), _normalized(job.duration)
    return None


def vacancy_groups(jobs: Iterable[Job]) -> list[list[Job]]:
    by_url = defaultdict(list)
    for job in jobs:
        if job.title.strip() and (key := job.key):
            by_url[key].append(job)

    hosted_identities = {}
    for key, rows in by_url.items():
        links = {link for job in rows if (link := _listing_link(job))}
        hosted_identities[key] = links.pop() if len(links) == 1 else key

    by_link = defaultdict(list)
    for key, rows in by_url.items():
        identity = hosted_identities[key]
        if identity == key or (isinstance(identity, tuple) and identity[0] == "freelance-telegram"):
            targets = {target for job in rows if (target := canonical_job_url(job.apply_url)) in by_url and target != key}
            if len(targets) == 1:
                identity = hosted_identities[targets.pop()]
        by_link[identity].extend(rows)

    groups = []
    by_details = defaultdict(list)
    for identity, rows in by_link.items():
        details = {key for job in rows if (key := _listing_details(job))}
        if len(details) == 1:
            by_details[details.pop()].append((identity, rows))
        else:
            groups.append(rows)

    for candidates in by_details.values():
        sources = Counter(source for _, rows in candidates for source in {job.source for job in rows})
        countries = {job.country_code.upper() for _, rows in candidates for job in rows if job.country_code}
        employment = {_normalized(job.employment) for _, rows in candidates for job in rows if job.employment}
        # Distinct links from one source or to different hosted listings may be separate openings.
        hosted = sum(isinstance(identity, tuple) for identity, _ in candidates)
        if hosted > 1 or len(countries) > 1 or len(employment) > 1 or any(count > 1 for count in sources.values()):
            groups.extend(rows for _, rows in candidates)
        else:
            groups.append([job for _, rows in candidates for job in rows])
    return groups
