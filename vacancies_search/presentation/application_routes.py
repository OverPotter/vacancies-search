from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from vacancies_search.domain.applications import Application, ApplicationChannel
from vacancies_search.domain.models import Job
from vacancies_search.infrastructure.sqlite_applications import SqliteApplications


class ApplicationInput(BaseModel):
    url: str = Field(min_length=1, max_length=8192)
    title: str = Field(min_length=1, max_length=500)
    company: str = Field(default="", max_length=500)
    source: str = Field(default="", max_length=255)
    channel: ApplicationChannel
    automatic: bool = False


def application_routes(store: SqliteApplications) -> APIRouter:
    router = APIRouter(prefix="/api/applications", tags=["Отклики"])

    @router.get("")
    def list_applications(response: Response) -> list[Application]:
        response.headers["Cache-Control"] = "no-store"
        return store.list()

    @router.put("")
    def record_application(data: ApplicationInput) -> Application:
        try:
            return store.record(Job(data.source, data.title, data.company, data.url.strip()), data.channel, data.automatic)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.delete("/{application_id}", status_code=204)
    def remove_application(application_id: int) -> Response:
        store.remove(application_id)
        return Response(status_code=204)

    return router
