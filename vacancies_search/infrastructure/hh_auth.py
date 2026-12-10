import json
from functools import lru_cache
from hashlib import sha256
from os import getenv, replace, unlink
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

from .http import USER_AGENT, request_json


_token_lock = Lock()


@lru_cache(maxsize=1)
def _request_token(client_id: str, secret: str, agent: str, token_file: str) -> str:
    app = sha256(client_id.encode()).hexdigest()
    path = Path(token_file) if token_file else None
    if path:
        try:
            cached = json.loads(path.read_text())
            cached_token = cached.get("token") if isinstance(cached, dict) and cached.get("app") == app else None
            if isinstance(cached_token, str) and cached_token.strip():
                return cached_token
        except (FileNotFoundError, ValueError):
            pass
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
    except HTTPError as error:
        with error:
            try:
                details = json.load(error)
            except ValueError:
                details = {}
        if isinstance(details, dict) and details.get("error_description") == "app token refresh too early":
            raise RuntimeError("HH.ru пока запрещает перевыпуск токена приложения. Укажите действующий HH_ACCESS_TOKEN из кабинета разработчика.") from None
        raise RuntimeError(f"Не удалось получить токен HH.ru (HTTP {error.code}). Проверьте HH_CLIENT_ID и HH_CLIENT_SECRET.") from None
    except (URLError, ValueError, KeyError, TypeError):
        raise RuntimeError("Не удалось получить токен HH.ru. Проверьте HH_CLIENT_ID и HH_CLIENT_SECRET.") from None
    if not isinstance(token, str) or not token.strip():
        raise RuntimeError("HH.ru вернул пустой токен приложения.")
    if path:
        temp_file = ""
        try:
            with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
                temp_file = output.name
                json.dump({"app": app, "token": token}, output)
            replace(temp_file, path)
        finally:
            if temp_file:
                try:
                    unlink(temp_file)
                except FileNotFoundError:
                    pass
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
                token = _request_token(client_id, secret, agent, getenv("HH_TOKEN_FILE", "").strip())
    headers = {"HH-User-Agent": agent}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers
