"""공용 의존성: DB, 현재 시각, LLM, 로그인 사용자."""
from datetime import datetime

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pymongo.asynchronous.database import AsyncDatabase

from app.db import USERS, get_db, parse_object_id
from app.errors import AppError
from app.services.auth import decode_access_payload, from_db_time

# OpenAPI(/docs)에 Bearer 인증 방식을 노출한다. 오류 형식은 직접 만든다(auto_error=False).
bearer_scheme = HTTPBearer(auto_error=False, description="로그인 후 받은 access_token")

__all__ = ["bearer_scheme", "get_current_user", "get_db", "get_kakao", "get_llm", "get_mailer", "get_now",
           "get_settings_dep"]


def get_now(request: Request) -> datetime:
    """현재 시각(UTC). 테스트는 create_app(clock=...)으로 고정한다."""
    return request.app.state.clock()


def get_llm(request: Request):
    return request.app.state.llm


def get_kakao(request: Request):
    return request.app.state.kakao


def get_mailer(request: Request):
    return request.app.state.mailer


def get_settings_dep(request: Request):
    return request.app.state.settings


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncDatabase = Depends(get_db),
) -> dict:
    """유효한 access 토큰의 사용자 문서. 없거나 무효하면 401."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials.strip():
        raise AppError(401, "UNAUTHORIZED", "로그인이 필요합니다.")
    user_id, issued_at = decode_access_payload(
        credentials.credentials.strip(), request.app.state.settings, get_now(request)
    )
    oid = parse_object_id(user_id)
    user = await db[USERS].find_one({"_id": oid}) if oid is not None else None
    # 탈퇴한 사용자의 토큰, 또는 가입 전에 발급된 토큰은 거부 (iat는 정수 초, created_at은 밀리초)
    if user is None or issued_at < int(from_db_time(user["created_at"]).timestamp()):
        raise AppError(401, "UNAUTHORIZED", "로그인이 필요합니다.")
    return user
