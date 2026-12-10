from __future__ import annotations

import json
import urllib.request
from typing import Any, Mapping, Optional


USER_AGENT = "vacancies-search/0.2 (local public-source aggregator)"


def open_url(url: str, timeout: int = 12, *, headers: Optional[Mapping[str, str]] = None,
             data: Optional[bytes] = None):
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/rss+xml, application/xml, text/xml",
        },
    )
    for name, value in (headers or {}).items():
        request.add_unredirected_header(name, value)
    return urllib.request.urlopen(request, timeout=timeout)


def request_json(url: str, timeout: int = 12, *, headers: Optional[Mapping[str, str]] = None,
                 data: Optional[bytes] = None) -> Any:
    with open_url(url, timeout, headers=headers, data=data) as response:
        return json.load(response)

