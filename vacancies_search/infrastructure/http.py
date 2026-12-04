from __future__ import annotations

import json
import urllib.request
from typing import Any


USER_AGENT = "vacancies-search/0.2 (local public-source aggregator)"


def open_url(url: str, timeout: int = 12):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/rss+xml, application/xml, text/xml",
        },
    )
    return urllib.request.urlopen(request, timeout=timeout)


def request_json(url: str, timeout: int = 12) -> Any:
    with open_url(url, timeout) as response:
        return json.load(response)

