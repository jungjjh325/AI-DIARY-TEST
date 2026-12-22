"""서버·DB 상태 확인."""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError

from app.db import ensure_ready

router = APIRouter(tags=["health"])


def _degraded() -> JSONResponse:
    return JSONResponse(status_code=503, content={"status": "degraded", "db": "error"})


@router.get("/health")
async def health(request: Request):
    """요청마다 MongoDB에 ping을 보낸다. 인덱스가 준비되지 않았으면 먼저 다시 만들어 본다."""
    db = getattr(request.app.state, "db", None)
    if db is None:
        return _degraded()
    try:
        if not await ensure_ready(request.app):
            return _degraded()
        await db.command("ping")
    except PyMongoError:
        return _degraded()
    return {"status": "ok", "db": "ok"}
