from functools import lru_cache
from os import getenv
from threading import Lock
from urllib.error import URLError
from urllib.parse import urlencode

from .http import USER_AGENT, request_json


_token_lock = Lock()


@lru_cache(maxsize=1)
def _request_token(client_id: str, secret: str, agent: str) -> str:
    data = urlencode({
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": secret,
    }).encode()
    try:
        token = request_json(
            "https://api.hh.ru/token", data=data,
            headers={"HH-User-Agent": agent, "Content-Type": "application/x-www-form-urlencoded"},
        )["access_token"]
    except (URLError, ValueError, KeyError, TypeError) as error:
        status = f" (HTTP {error.code})" if hasattr(error, "code") else ""
        raise RuntimeError(f"Не удалось получить токен HH.ru{status}. Проверьте HH_CLIENT_ID и HH_CLIENT_SECRET.") from None
    if not isinstance(token, str) or not token.strip():
        raise RuntimeError("HH.ru вернул пустой токен приложения.")
    return token


def hh_headers() -> dict[str, str]:
    agent = getenv("HH_USER_AGENT", "").strip() or USER_AGENT
    token = getenv("HH_ACCESS_TOKEN", "").strip()
    if not token:
        client_id = getenv("HH_CLIENT_ID", "").strip()
        secret = getenv("HH_CLIENT_SECRET", "").strip()
        if bool(client_id) != bool(secret):
            raise RuntimeError("Для HH.ru заполните обе переменные HH_CLIENT_ID и HH_CLIENT_SECRET.")
        if client_id:
            with _token_lock:
                token = _request_token(client_id, secret, agent)
    headers = {"HH-User-Agent": agent}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers
