from __future__ import annotations

import asyncio
from typing import TypeVar

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr, ValidationError

from vacancies_search.infrastructure.telegram_account import TelegramAccount
from vacancies_search.presentation.mail_routes import local_mail_request


_NO_STORE = {"Cache-Control": "no-store"}
_AuthModel = TypeVar("_AuthModel", bound=BaseModel)


class LoginInput(BaseModel):
    api_id: str = Field(default="", max_length=10)
    api_hash: SecretStr = Field(default=SecretStr(""), max_length=32)
    phone: SecretStr = Field(default=SecretStr(""), max_length=16)


class CodeInput(BaseModel):
    ticket: str = Field(min_length=32, max_length=32)
    code: str = Field(pattern=r"^[0-9]{4,12}$")


class PasswordInput(BaseModel):
    ticket: str = Field(min_length=32, max_length=32)
    password: SecretStr = Field(min_length=1, max_length=256)


async def _parse(request: Request, model: type[_AuthModel]) -> _AuthModel:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Ожидаются данные формы Telegram.", headers=_NO_STORE)
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > 4096:
            raise HTTPException(413, "Слишком большой запрос.", headers=_NO_STORE)
        payload.extend(chunk)
    try:
        return model.model_validate_json(payload)
    except ValidationError:
        raise HTTPException(422, "Проверьте поля формы Telegram.", headers=_NO_STORE) from None


def telegram_auth_routes(account: TelegramAccount) -> APIRouter:
    router = APIRouter(prefix="/api/telegram/auth", tags=["Подключение Telegram"],
                       dependencies=[Depends(local_mail_request)])

    @router.get("")
    def connection(response: Response):
        response.headers.update(_NO_STORE)
        ready, detail = account.status()
        return {"profile": account.profile(), "ready": ready, "detail": detail}

    @router.post("/disconnect")
    def disconnect(response: Response):
        response.headers.update(_NO_STORE)
        account.disconnect()
        return {"disconnected": True}

    @router.post("/request-code")
    async def request_code(request: Request, response: Response):
        response.headers.update(_NO_STORE)
        data = await _parse(request, LoginInput)
        try:
            return await asyncio.to_thread(account.request_code, data.api_id, data.api_hash.get_secret_value(),
                                           data.phone.get_secret_value())
        except ModuleNotFoundError:
            raise HTTPException(503, "Установите зависимости Telegram.", headers=_NO_STORE) from None
        except ValueError as error:
            raise HTTPException(422, str(error), headers=_NO_STORE) from None

    async def verify(ticket: str, stage: str, secret: str, response: Response):
        response.headers.update(_NO_STORE)
        try:
            return await asyncio.to_thread(account.verify, ticket, stage, secret)
        except ValueError as error:
            raise HTTPException(422, str(error), headers=_NO_STORE) from None
        except OSError:
            raise HTTPException(503, "Не удалось сохранить Telegram-сессию.", headers=_NO_STORE) from None

    @router.post("/verify-code")
    async def verify_code(request: Request, response: Response):
        data = await _parse(request, CodeInput)
        return await verify(data.ticket, "code", data.code, response)

    @router.post("/verify-password")
    async def verify_password(request: Request, response: Response):
        data = await _parse(request, PasswordInput)
        return await verify(data.ticket, "password", data.password.get_secret_value(), response)

    return router
