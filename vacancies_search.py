#!/usr/bin/env python3
"""Local vacancy search across public JSON and RSS sources.

The script uses deterministic filters only. It does not require an account,
an API key, a browser session, or an AI model.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from io import StringIO
from typing import Dict, Iterable, List, Optional, Sequence


USER_AGENT = "vacancies-search/0.1 (local open-source vacancy search)"


@dataclass
class Job:
    source: str
    title: str
    company: str
    url: str
    description: str = ""
    location: str = ""
    work_mode: str = "unknown"
    employment: str = ""
    published: str = ""

    def searchable_text(self) -> str:
        return " ".join(
            [
                self.title,
                self.company,
                self.description,
                self.location,
                self.work_mode,
                self.employment,
            ]
        ).lower()


def clean_html(value: object) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def detect_work_mode(text: str) -> str:
    lowered = text.lower()
    if re.search(r"\b(remote|remotely|work from home|удал[её]н|дистанцион)", lowered):
        return "remote"
    if re.search(r"\b(hybrid|гибрид)", lowered):
        return "hybrid"
    if re.search(r"\b(onsite|on-site|office|офис)", lowered):
        return "office"
    return "unknown"


def request_json(url: str) -> object:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def fetch_remotive(keywords: Sequence[str]) -> List[Job]:
    params = {"limit": "100"}
    if keywords:
        params["search"] = " ".join(keywords)
    url = "https://remotive.com/api/remote-jobs?" + urllib.parse.urlencode(params)
    payload = request_json(url)
    rows = payload.get("jobs", []) if isinstance(payload, dict) else []
    jobs = []
    for row in rows:
        description = clean_html(row.get("description"))
        location = clean_html(row.get("candidate_required_location"))
        text = " ".join([description, location, clean_html(row.get("title"))])
        jobs.append(
            Job(
                source="remotive",
                title=clean_html(row.get("title")),
                company=clean_html(row.get("company_name")),
                url=str(row.get("url", "")),
                description=description,
                location=location,
                work_mode=detect_work_mode(text),
                employment=clean_html(row.get("job_type")),
                published=clean_html(row.get("publication_date")),
            )
        )
    return jobs


def fetch_arbeitnow() -> List[Job]:
    payload = request_json("https://www.arbeitnow.com/api/job-board-api")
    rows = payload.get("data", []) if isinstance(payload, dict) else []
    jobs = []
    for row in rows:
        description = clean_html(row.get("description"))
        location = clean_html(row.get("location"))
        text = " ".join([description, location, clean_html(row.get("title"))])
        jobs.append(
            Job(
                source="arbeitnow",
                title=clean_html(row.get("title")),
                company=clean_html(row.get("company_name")),
                url=str(row.get("url", "")),
                description=description,
                location=location,
                work_mode="remote" if row.get("remote") else detect_work_mode(text),
                employment=clean_html(row.get("job_types")),
                published=clean_html(row.get("created_at")),
            )
        )
    return jobs


def fetch_greenhouse(boards: Sequence[str]) -> List[Job]:
    jobs = []
    for board in boards:
        url = f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(board)}/jobs?content=true"
        payload = request_json(url)
        rows = payload.get("jobs", []) if isinstance(payload, dict) else []
        for row in rows:
            description = clean_html(row.get("content"))
            location_data = row.get("location") or {}
            location = clean_html(location_data.get("name")) if isinstance(location_data, dict) else clean_html(location_data)
            text = " ".join([description, location, clean_html(row.get("title"))])
            jobs.append(
                Job(
                    source=f"greenhouse:{board}",
                    title=clean_html(row.get("title")),
                    company=board,
                    url=str(row.get("absolute_url", "")),
                    description=description,
                    location=location,
                    work_mode=detect_work_mode(text),
                    published=clean_html(row.get("updated_at")),
                )
            )
    return jobs


def fetch_rss(urls: Sequence[str]) -> List[Job]:
    jobs = []
    for url in urls:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            root = ET.parse(response).getroot()
        for item in root.findall(".//item"):
            title = clean_html(item.findtext("title"))
            link = clean_html(item.findtext("link"))
            description = clean_html(item.findtext("description"))
            text = " ".join([title, description])
            jobs.append(
                Job(
                    source=f"rss:{urllib.parse.urlparse(url).netloc}",
                    title=title,
                    company="",
                    url=link,
                    description=description,
                    work_mode=detect_work_mode(text),
                    published=clean_html(item.findtext("pubDate")),
                )
            )
    return jobs


ENGLISH_REQUIRED = re.compile(
    r"\b(english|английск|b2|c1|c2|upper[- ]intermediate|fluent|advanced|intermediate)\b",
    re.IGNORECASE,
)
ENGLISH_OPTIONAL = re.compile(r"\b(optional|nice to have|будет плюсом|не обязател|не требуется)\b", re.IGNORECASE)
BELARUS = re.compile(r"\b(belarus|беларус|минск|minsk|белорус)", re.IGNORECASE)
WORLDWIDE = re.compile(r"\b(worldwide|anywhere|любой стране|из любой страны|global)", re.IGNORECASE)


def matches_english(job: Job, mode: str) -> bool:
    if mode == "any":
        return True
    text = job.searchable_text()
    required = bool(ENGLISH_REQUIRED.search(text) and not ENGLISH_OPTIONAL.search(text))
    return required if mode == "required" else not required


def matches_belarus(job: Job, mode: str) -> bool:
    if mode == "any":
        return True
    supported = bool(BELARUS.search(job.searchable_text()) or WORLDWIDE.search(job.searchable_text()))
    return supported if mode == "yes" else not supported


def filter_jobs(jobs: Iterable[Job], keywords: Sequence[str], english: str, belarus: str, work_mode: str) -> List[Job]:
    terms = [term.lower().strip() for term in keywords if term.strip()]
    result = []
    for job in jobs:
        text = job.searchable_text()
        if terms and not all(term in text for term in terms):
            continue
        if not matches_english(job, english) or not matches_belarus(job, belarus):
            continue
        if work_mode != "any" and job.work_mode != work_mode:
            continue
        result.append(job)
    return deduplicate(result)


def deduplicate(jobs: Iterable[Job]) -> List[Job]:
    seen = set()
    unique = []
    for job in jobs:
        key = job.url or (job.title.lower(), job.company.lower(), job.location.lower())
        if key in seen:
            continue
        seen.add(key)
        unique.append(job)
    return unique


def print_table(jobs: Sequence[Job]) -> None:
    if not jobs:
        print("Вакансии не найдены.")
        return
    for index, job in enumerate(jobs, 1):
        print(f"{index}. {job.title} — {job.company or 'компания не указана'}")
        print(f"   {job.source} | {job.work_mode} | {job.location or 'локация не указана'}")
        print(f"   {job.url}")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Поиск IT-вакансий по открытым источникам без ИИ")
    parser.add_argument("--keyword", action="append", default=[], help="Ключевое слово. Можно указать несколько раз")
    parser.add_argument("--source", choices=["remotive", "arbeitnow", "greenhouse", "rss"], action="append", default=None, help="Источник, можно указать несколько раз")
    parser.add_argument("--greenhouse-board", action="append", default=[], help="Slug Greenhouse-доски, например gitlab")
    parser.add_argument("--rss", action="append", default=[], help="Публичный RSS/Atom URL")
    parser.add_argument("--english", choices=["any", "required", "not-required"], default="any")
    parser.add_argument("--belarus", choices=["any", "yes", "no"], default="any", help="Работа из Беларуси или worldwide")
    parser.add_argument("--work-mode", choices=["any", "remote", "hybrid", "office"], default="any")
    parser.add_argument("--format", choices=["table", "json", "csv"], default="table")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    jobs: List[Job] = []
    failures: Dict[str, str] = {}
    sources = list(dict.fromkeys(args.source or ["remotive", "arbeitnow"]))
    for source in sources:
        try:
            if source == "remotive":
                jobs.extend(fetch_remotive(args.keyword))
            elif source == "arbeitnow":
                jobs.extend(fetch_arbeitnow())
            elif source == "greenhouse":
                jobs.extend(fetch_greenhouse(args.greenhouse_board))
            elif source == "rss":
                jobs.extend(fetch_rss(args.rss))
        except Exception as error:  # Network failures should not hide other sources.
            failures[source] = str(error)
    jobs = filter_jobs(jobs, args.keyword, args.english, args.belarus, args.work_mode)
    if args.format == "json":
        print(json.dumps([asdict(job) for job in jobs], ensure_ascii=False, indent=2))
    elif args.format == "csv":
        writer = csv.DictWriter(sys.stdout, fieldnames=list(Job.__dataclass_fields__))
        writer.writeheader()
        writer.writerows(asdict(job) for job in jobs)
    else:
        print_table(jobs)
    if failures:
        print("\nИсточники с ошибками:", file=sys.stderr)
        for source, error in failures.items():
            print(f"- {source}: {error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

