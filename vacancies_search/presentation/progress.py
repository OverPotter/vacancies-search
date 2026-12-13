import asyncio
import json
import logging
from typing import Callable

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from vacancies_search.application.search import SearchProgress


PROGRESS_STREAM = "application/x-ndjson"
logger = logging.getLogger(__name__)


def stream_progress(collect: Callable[[SearchProgress], dict], failure: str) -> StreamingResponse:
    async def frames():
        loop = asyncio.get_running_loop()
        events: asyncio.Queue = asyncio.Queue()
        closed = False

        def publish(event: dict) -> None:
            if not closed:
                loop.call_soon_threadsafe(events.put_nowait, event)

        def progress(completed: int, total: int) -> None:
            publish({"type": "progress", "completed": completed, "total": total})

        def run() -> None:
            try:
                publish({"type": "result", "payload": collect(progress)})
            except HTTPException as error:
                publish({"type": "error", "error": error.detail})
            except Exception:
                logger.exception(failure)
                publish({"type": "error", "error": failure})

        worker = asyncio.create_task(asyncio.to_thread(run))
        try:
            while True:
                event = await events.get()
                yield json.dumps(event, ensure_ascii=False) + "\n"
                if event["type"] != "progress":
                    break
        finally:
            closed = True
            worker.cancel()

    return StreamingResponse(
        frames(), media_type=PROGRESS_STREAM,
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "Vary": "Accept"},
    )
