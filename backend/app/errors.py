"""공통 에러 형식: {"error": {"code": "...", "message": "한국어 안내"}}.

요청 본문(일기 내용 등)은 에러 메시지에 절대 넣지 않는다.
"""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

_HTTP_MESSAGES = {
    400: ("BAD_REQUEST", "잘못된 요청입니다."),
    401: ("UNAUTHORIZED", "로그인이 필요합니다."),
    403: ("FORBIDDEN", "권한이 없습니다."),
    404: ("NOT_FOUND", "요청한 경로나 데이터를 찾을 수 없습니다."),
    405: ("METHOD_NOT_ALLOWED", "허용되지 않은 요청 방식입니다."),
    409: ("CONFLICT", "요청이 현재 상태와 충돌합니다."),
    413: ("PAYLOAD_TOO_LARGE", "요청이 너무 큽니다."),
    429: ("TOO_MANY_REQUESTS", "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요."),
}


class AppError(Exception):
    """서비스·라우터에서 던지는 예상된 오류."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def error_response(status_code: int, code: str, message: str, headers=None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
        headers=headers,
    )


def _field_name(loc) -> str:
    # ("body", "emotion") → "emotion", ("path", "date") → "date"
    parts = [str(p) for p in loc if p not in ("body", "path", "query", "header")]
    return ".".join(parts) or "요청"


async def _app_error(request: Request, exc: AppError):
    return error_response(exc.status_code, exc.code, exc.message)


async def _http_error(request: Request, exc: StarletteHTTPException):
    code, message = _HTTP_MESSAGES.get(exc.status_code, (f"HTTP_{exc.status_code}", "요청을 처리할 수 없습니다."))
    return error_response(exc.status_code, code, message, headers=getattr(exc, "headers", None))


async def _validation_error(request: Request, exc: RequestValidationError):
    # 필드 이름만 알려 주고 입력값(input)은 넣지 않는다
    fields = sorted({_field_name(e.get("loc", ())) for e in exc.errors()})
    return error_response(422, "VALIDATION_ERROR", f"입력값이 올바르지 않습니다: {', '.join(fields)}")


async def _mongo_error(request: Request, exc: PyMongoError):
    """MongoDB 오류. 예외 내용(중복 키 값 등)·traceback은 남기지 않고 종류와 요청 경로만 기록한다.

    전용 처리기로 등록해야 Starlette가 예외를 다시 던지지 않아 Uvicorn이 traceback을 남기지 않는다.
    """
    logger.error("MongoDB 오류(%s): %s %s", type(exc).__name__, request.method, request.url.path)
    return error_response(500, "INTERNAL_ERROR", "서버 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.")


async def _unhandled_error(request: Request, exc: Exception):
    logger.exception("처리되지 않은 오류: %s %s", request.method, request.url.path)
    return error_response(500, "INTERNAL_ERROR", "서버 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(PyMongoError, _mongo_error)
    app.add_exception_handler(Exception, _unhandled_error)
