from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from os import getenv
from pathlib import Path
from typing import Optional, Sequence
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from vacancies_search.application.search import SearchService
from vacancies_search.domain.apply import application_provider
from vacancies_search.domain.mail import DEFAULT_BODY, DEFAULT_SUBJECT, is_email_address, render_template
from vacancies_search.domain.models import (
    AGE_WINDOWS, BELARUS_OPTIONS, ENGAGEMENTS, ENGLISH_OPTIONS, LOCATION_STATUS, PAYMENT_TYPES, SEARCH_KINDS, WORK_MODES,
    Job, SearchRequest,
)
from vacancies_search.infrastructure.apply_pages import inspect_page
from vacancies_search.infrastructure.catalog import ATS_SOURCES, DEFAULT_FREELANCE_SOURCES, DEFAULT_SOURCES, custom_feeds, select_sources
from vacancies_search.infrastructure.browser_apply import Candidate, run_browser, SUPPORTED
from vacancies_search.infrastructure.job_boards import hh_default_areas
from vacancies_search.presentation.hh_browser import SITES, vacancy_site
from vacancies_search.reporting.markdown import render_markdown
from vacancies_search.reporting.structured import render_csv, render_json, render_text


RENDERERS = {"markdown": render_markdown, "json": render_json, "csv": render_csv, "table": render_text}
DEFAULT_DASHBOARD = f"http://127.0.0.1:{getenv('VACANCIES_PORT', '32780')}"


def search_command(args: argparse.Namespace) -> int:
    defaults = DEFAULT_FREELANCE_SOURCES if args.kind == "freelance" else DEFAULT_SOURCES
    board_names = [
        f"{provider}:{board}"
        for provider in ATS_SOURCES
        for board in getattr(args, f"{provider}_board")
    ]
    names = [
        name for name in (args.source or defaults)
        if (name != "rss" or not args.rss)
        and (name not in ATS_SOURCES or not getattr(args, f"{name}_board"))
    ]
    names.extend(board_names)
    names.extend(f"telegram:{channel}" for channel in args.telegram)
    sources = select_sources(names, kind=args.kind) if names else []
    if args.kind == "freelance" and args.rss:
        raise ValueError("Для фриланса используйте источники из списка sources.")
    sources.extend(custom_feeds(args.rss))
    request = SearchRequest(
        keywords=tuple(value.strip() for value in args.keyword if value.strip()),
        english=args.english,
        belarus=args.belarus,
        work_mode=args.work_mode,
        age=args.age,
        limit=args.limit,
        location_terms=tuple(args.location),
        location_status=args.location_status,
        company=args.company,
        tags=tuple(args.tag),
        hh_areas=tuple(args.area) or (hh_default_areas() if "hh" in names else ()),
        kind=args.kind,
        engagement=args.engagement,
        payment=args.payment,
    )
    result = SearchService(sources).search(request)
    report = render_markdown(request, result) if args.format == "markdown" else RENDERERS[args.format](result)
    if args.output:
        Path(args.output).write_text(report, encoding="utf-8")
        print(f"Отчёт сохранён: {args.output}")
    else:
        sys.stdout.write(report)
    if args.format != "markdown":
        for name, error in result.source_errors.items():
            print(f"{name}: {error}", file=sys.stderr)
    return 0 if result.sources_succeeded else 1


def sources_command(args: argparse.Namespace) -> int:
    print("По умолчанию: " + ", ".join(DEFAULT_SOURCES))
    print("Фриланс: " + ", ".join(DEFAULT_FREELANCE_SOURCES))
    print("Доски компаний: " + ", ".join(f"{provider}:BOARD" for provider in ATS_SOURCES))
    print("Собственные ленты: --rss URL")
    print("Telegram: --telegram CHANNEL или https://t.me/CHANNEL")
    return 0


def hh_login_command(args: argparse.Namespace) -> int:
    from vacancies_search.presentation.hh_browser import login

    login(args.site)
    return 0


def hh_apply_command(args: argparse.Namespace) -> int:
    from vacancies_search.presentation.hh_browser import send_application

    vacancy_site(args.url)
    if args.send:
        dashboard = dashboard_url(args.dashboard)
        job, automatic = send_application(args.url)
        record_hh_application(dashboard, job, automatic)
        print("Отклик записан в журнал дашборда.")
    elif not webbrowser.open(args.url):
        raise OSError("Не удалось открыть браузер.")
    return 0


def dashboard_url(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed.username is not None or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("--dashboard принимает локальный адрес дашборда, например http://127.0.0.1:32780")
    return parsed._replace(path="").geturl()


def record_hh_application(dashboard: str, job: Job, automatic: bool) -> None:
    request = Request(dashboard + "/api/applications", method="PUT", headers={"Content-Type": "application/json"},
                      data=json.dumps({
                          "url": job.url, "title": job.title, "company": job.company, "source": "hh",
                          "channel": "hh", "automatic": automatic,
                      }).encode())
    try:
        with urlopen(request, timeout=5) as response:
            if response.status != 200:
                raise OSError("Журнал вернул неожиданный ответ.")
    except OSError as error:
        raise OSError("HH подтвердил отклик, но журнал недоступен. Проверьте раздел «Отклики» на сайте HH.") from error


def hh_batch_command(args: argparse.Namespace) -> int:
    from uuid import UUID

    from vacancies_search.presentation.hh_browser import browser_page, submit_application

    dashboard = dashboard_url(args.dashboard)
    preview = UUID(args.preview).hex
    try:
        with urlopen(f"{dashboard}/api/hh/batch/{preview}", timeout=10) as response:
            plan = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            raise ValueError("Предпросмотр устарел. Сформируйте список HH заново.") from error
        raise
    sites: dict[str, list[str]] = {}
    for url in plan["urls"]:
        sites.setdefault(vacancy_site(url), []).append(url)
    sent = 0
    recorded = 0
    skipped = plan["skipped"]
    try:
        for site, urls in sites.items():
            with browser_page(site, headless=True) as page:
                for url in urls:
                    print(url, flush=True)
                    try:
                        job, automatic = submit_application(page, url)
                    except ValueError as error:
                        print(f"Пропущено: {error}", flush=True)
                        skipped += 1
                        continue
                    record_hh_application(dashboard, job, automatic)
                    sent += automatic
                    recorded += 1
    finally:
        print(f"Новых откликов: {sent}. Записано в журнал: {recorded}. Пропущено: {skipped}.", flush=True)
    return 0


def telegram_login_command(args: argparse.Namespace) -> int:
    from vacancies_search.infrastructure.telegram_delivery import TelegramSettings

    settings = TelegramSettings.load(Path(args.cache).parent)
    if not settings:
        raise ValueError("задайте VACANCIES_TELEGRAM_API_ID, VACANCIES_TELEGRAM_API_HASH и VACANCIES_TELEGRAM_PHONE")
    if not sys.stdin.isatty():
        raise ValueError("вход в Telegram нужно запустить в интерактивном терминале")
    settings.login()
    return 0


def apply_form_command(args: argparse.Namespace) -> int:
    url = args.url
    provider = application_provider(url)
    if not provider:
        options = inspect_page(Job("", "", "", url))
        url, provider = options.site_url, options.provider
    if provider not in SUPPORTED:
        raise ValueError("укажите публичную форму отклика Greenhouse, Lever или Хабра")
    if provider != "habr" and not is_email_address(args.email):
        raise ValueError("укажите адрес для связи через --email")
    if provider == "habr" and not (args.phone or args.telegram):
        raise ValueError("гостевой форме Хабра нужен --phone или --telegram")
    resume = Path(args.resume).expanduser()
    if not resume.is_file() or resume.suffix.lower() != ".pdf":
        raise ValueError("укажите существующий PDF через --resume")
    letter = args.letter
    if not letter and args.title:
        _, letter = render_template(
            {"subject": DEFAULT_SUBJECT, "body": DEFAULT_BODY}, Job("", args.title, args.company, url),
        )
    candidate = Candidate(
        first_name=args.first_name,
        last_name=args.last_name,
        email=args.email,
        phone=args.phone,
        telegram=args.telegram,
        letter=letter,
        resume=resume,
    )
    return run_browser(url, provider, candidate, submit=args.submit)


def api_command(args: argparse.Namespace) -> int:
    try:
        import uvicorn
    except ModuleNotFoundError:
        raise ValueError("установите зависимости API: python -m pip install '.[web]'") from None
    from vacancies_search.presentation.http_api import create_app

    uvicorn.run(create_app(Path(args.cache), args.rss), host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Локальный поиск IT-вакансий")
    subparsers = parser.add_subparsers(dest="command", required=True)
    search = subparsers.add_parser("search", help="Найти вакансии и сформировать отчёт")
    search.add_argument("--keyword", action="append", default=[], help="Ключевое слово. Можно повторять")
    search.add_argument("--kind", choices=SEARCH_KINDS, default="vacancies", help="Каталог вакансий или фриланса")
    search.add_argument("--engagement", choices=ENGAGEMENTS, default="any")
    search.add_argument("--payment", choices=PAYMENT_TYPES, default="any")
    search.add_argument("--area", action="append", default=[], help="ID региона HH.ru. Можно повторять")
    search.add_argument("--source", action="append", default=[], help="Источник или ATS:BOARD. Можно повторять")
    for provider in ATS_SOURCES:
        search.add_argument(f"--{provider}-board", action="append", default=[], metavar="BOARD")
    search.add_argument("--rss", action="append", default=[], help="Дополнительный RSS/Atom URL")
    search.add_argument("--telegram", action="append", default=[], help="Публичный Telegram-канал или ссылка t.me")
    search.add_argument("--english", choices=ENGLISH_OPTIONS, default="any")
    search.add_argument("--company", default="", help="Название компании или его часть")
    search.add_argument("--tag", action="append", default=[], help="Тег вакансии. Можно повторять")
    search.add_argument("--belarus", choices=BELARUS_OPTIONS, default="any", help="Совместимость со старыми запросами")
    search.add_argument(
        "--location", action="append", default=[],
        help="Страна, город, регион, worldwide или unknown. Можно повторять",
    )
    search.add_argument(
        "--location-status", choices=LOCATION_STATUS, default="any",
        help="География: любая (any), указанная (known) или неизвестная (unknown)",
    )
    search.add_argument("--work-mode", choices=WORK_MODES, default="any")
    search.add_argument("--age", choices=(*AGE_WINDOWS, "all"), default="all")
    search.add_argument("--limit", type=int, help="Ограничить число строк в отчёте")
    search.add_argument("--format", choices=tuple(RENDERERS), default="markdown")
    search.add_argument("--output", help="Записать отчёт в файл")
    search.set_defaults(handler=search_command)
    subparsers.add_parser("sources", help="Показать доступные источники").set_defaults(handler=sources_command)
    login = subparsers.add_parser("telegram-login", help="Подключить личный Telegram к локальной очереди")
    login.add_argument("--cache", default=".cache/vacancies.sqlite3", help="Путь к SQLite сервера")
    login.set_defaults(handler=telegram_login_command)
    hh_login = subparsers.add_parser("hh-login", help="Сохранить сессию HH в локальном Chromium")
    hh_login.add_argument("--site", choices=SITES, default="hh.ru")
    hh_login.set_defaults(handler=hh_login_command)
    hh_apply = subparsers.add_parser("apply", help="Открыть вакансию HH или отправить выбранный отклик")
    hh_apply.add_argument("url", help="Ссылка на вакансию hh.ru или rabota.by")
    hh_apply.add_argument("--send", action="store_true", help="Отправить один отклик с резюме по умолчанию")
    hh_apply.add_argument("--dashboard", default=DEFAULT_DASHBOARD,
                          help="Локальный адрес журнала откликов")
    hh_apply.set_defaults(handler=hh_apply_command)
    hh_batch = subparsers.add_parser("hh-apply-batch", help="Отправить отклики из предпросмотра HH")
    hh_batch.add_argument("preview", help="Идентификатор списка вакансий из дашборда")
    hh_batch.add_argument("--dashboard", default=DEFAULT_DASHBOARD, help="Локальный адрес дашборда")
    hh_batch.set_defaults(handler=hh_batch_command)
    apply_form = subparsers.add_parser(
        "apply-form", help="Открыть и заполнить публичную форму отклика",
    )
    apply_form.add_argument("--url", required=True, help="Ссылка на hosted-форму Greenhouse, Lever или Хабра")
    apply_form.add_argument("--first-name", default="Артур")
    apply_form.add_argument("--last-name", default="Тропарев")
    apply_form.add_argument("--email", default="")
    apply_form.add_argument("--phone", default="")
    apply_form.add_argument("--telegram", default="")
    apply_form.add_argument("--title", default="", help="Название вакансии для шаблона письма")
    apply_form.add_argument("--company", default="", help="Компания для шаблона письма")
    apply_form.add_argument("--letter", default="", help="Готовое письмо вместо стандартного шаблона")
    apply_form.add_argument("--resume", required=True)
    apply_form.add_argument("--submit", action="store_true", help="Нажать отправку после подтверждения в терминале")
    apply_form.set_defaults(handler=apply_form_command)
    api = subparsers.add_parser("api", help="Запустить HTTP API")
    api.add_argument("--host", default="127.0.0.1", help="Адрес для HTTP API")
    api.add_argument("--port", type=int, default=8765)
    api.add_argument("--cache", default=".cache/vacancies.sqlite3", help="Путь к кэшу SQLite")
    api.add_argument("--rss", action="append", default=[], help="Дополнительный RSS/Atom URL")
    api.set_defaults(handler=api_command)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or (arguments[0].startswith("--") and arguments[0] != "--help"):
        arguments.insert(0, "search")
    parser = build_parser()
    args = parser.parse_args(arguments)
    try:
        return args.handler(args)
    except (ValueError, OSError) as error:
        parser.exit(2, f"vacancies-search: {error}\n")
