from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Sequence
from urllib.parse import parse_qs, urlsplit

from vacancies_search.application.search import SearchService, VacancySource
from vacancies_search.domain.models import SearchRequest
from vacancies_search.infrastructure.catalog import DEFAULT_SOURCES, custom_feeds, select_sources
from vacancies_search.reporting.markdown import render_markdown
from vacancies_search.reporting.structured import render_json


def _parse_request(query: str) -> tuple[SearchRequest, list[str]]:
    values = parse_qs(query, keep_blank_values=True, max_num_fields=50)
    allowed = {"keyword", "q", "source", "english", "belarus", "work_mode", "age", "limit", "telegram"}
    if unexpected := sorted(values.keys() - allowed):
        raise ValueError(f"неизвестные параметры: {', '.join(unexpected)}")

    def scalar(name: str, default: str) -> str:
        items = values.get(name, [default])
        if len(items) != 1:
            raise ValueError(f"{name} допускает одно значение")
        return items[0]

    limit = scalar("limit", "")
    names = list(values.get("source", DEFAULT_SOURCES))
    names.extend(f"telegram:{channel}" for channel in values.get("telegram", []))
    return SearchRequest(
        keywords=tuple(word.strip() for word in values.get("keyword", values.get("q", [])) if word.strip()),
        english=scalar("english", "any"),
        belarus=scalar("belarus", "any"),
        work_mode=scalar("work_mode", "any"),
        age=scalar("age", "all"),
        limit=int(limit) if limit else None,
    ), names


def make_server(
    port: int,
    feeds: Sequence[str] = (),
    service_factory: Callable[[Sequence[VacancySource]], SearchService] = SearchService,
) -> ThreadingHTTPServer:
    configured_feeds = custom_feeds(feeds)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path)
            if path.path == "/health":
                self._send(200, '{"status":"ok"}\n', "application/json")
                return
            if path.path not in {"/search", "/report.md"}:
                self._error(404, "Доступны /search, /report.md и /health")
                return
            try:
                request, names = _parse_request(path.query)
                sources = select_sources(names)
            except ValueError as error:
                self._error(400, str(error))
                return

            result = service_factory([*sources, *configured_feeds]).search(request)
            status = 200 if result.sources_succeeded else 502
            if path.path == "/report.md":
                self._send(status, render_markdown(request, result), "text/markdown")
            else:
                self._send(status, render_json(result), "application/json")

        def _error(self, status: int, message: str):
            self._send(status, json.dumps({"error": message}, ensure_ascii=False) + "\n", "application/json")

        def _send(self, status: int, body: str, content_type: str):
            encoded = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
