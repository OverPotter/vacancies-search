from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from vacancies_search.application.search import SearchService
from vacancies_search.domain.models import AGE_WINDOWS, BELARUS_OPTIONS, ENGLISH_OPTIONS, WORK_MODES, SearchRequest
from vacancies_search.infrastructure.catalog import ATS_SOURCES, DEFAULT_SOURCES, OPTIONAL_SOURCES, custom_feeds, select_sources
from vacancies_search.reporting.markdown import render_markdown
from vacancies_search.reporting.structured import render_csv, render_json, render_text


RENDERERS = {"markdown": render_markdown, "json": render_json, "csv": render_csv, "table": render_text}


def search_command(args: argparse.Namespace) -> int:
    board_names = [
        f"{provider}:{board}"
        for provider in ATS_SOURCES
        for board in getattr(args, f"{provider}_board")
    ]
    names = [
        name for name in (args.source or DEFAULT_SOURCES)
        if (name != "rss" or not args.rss)
        and (name not in ATS_SOURCES or not getattr(args, f"{name}_board"))
    ]
    names.extend(board_names)
    names.extend(f"telegram:{channel}" for channel in args.telegram)
    sources = select_sources(names) if names else []
    sources.extend(custom_feeds(args.rss))
    request = SearchRequest(
        keywords=tuple(value.strip() for value in args.keyword if value.strip()),
        english=args.english,
        belarus=args.belarus,
        work_mode=args.work_mode,
        age=args.age,
        limit=args.limit,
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
    print("Дополнительно: " + ", ".join(OPTIONAL_SOURCES))
    print("Доски компаний: " + ", ".join(f"{provider}:BOARD" for provider in ATS_SOURCES))
    print("Собственные ленты: --rss URL")
    print("Telegram: --telegram CHANNEL или https://t.me/CHANNEL")
    return 0


def api_command(args: argparse.Namespace) -> int:
    from vacancies_search.presentation.http_api import make_server

    with make_server(args.port, args.rss) as server:
        print(f"API запущен: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Локальный поиск IT-вакансий")
    subparsers = parser.add_subparsers(dest="command", required=True)
    search = subparsers.add_parser("search", help="Найти вакансии и сформировать отчёт")
    search.add_argument("--keyword", action="append", default=[], help="Ключевое слово. Можно повторять")
    search.add_argument("--source", action="append", default=[], help="Источник или ATS:BOARD. Можно повторять")
    for provider in ATS_SOURCES:
        search.add_argument(f"--{provider}-board", action="append", default=[], metavar="BOARD")
    search.add_argument("--rss", action="append", default=[], help="Дополнительный RSS/Atom URL")
    search.add_argument("--telegram", action="append", default=[], help="Публичный Telegram-канал или ссылка t.me")
    search.add_argument("--english", choices=ENGLISH_OPTIONS, default="any")
    search.add_argument("--belarus", choices=BELARUS_OPTIONS, default="any")
    search.add_argument("--work-mode", choices=WORK_MODES, default="any")
    search.add_argument("--age", choices=(*AGE_WINDOWS, "all"), default="all")
    search.add_argument("--limit", type=int, help="Ограничить число строк в отчёте")
    search.add_argument("--format", choices=tuple(RENDERERS), default="markdown")
    search.add_argument("--output", help="Записать отчёт в файл")
    search.set_defaults(handler=search_command)
    subparsers.add_parser("sources", help="Показать доступные источники").set_defaults(handler=sources_command)
    api = subparsers.add_parser("api", help="Запустить HTTP API на 127.0.0.1")
    api.add_argument("--port", type=int, default=8765)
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
