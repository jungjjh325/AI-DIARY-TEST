"""MongoDB 클라이언트·인덱스·트랜잭션·ID 도우미 (PyMongo Async API).

- 클라이언트는 앱 lifespan에서 만들고 닫는다(그 이벤트 루프에서만 쓴다).
- URI를 로그·메시지에 남길 때는 반드시 redact_uri()로 가린다.
"""
import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC
from typing import TypeVar
from urllib.parse import urlsplit

from bson import ObjectId
from fastapi import Request
from pymongo import ASCENDING, AsyncMongoClient
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase

from app.errors import AppError

logger = logging.getLogger(__name__)

T = TypeVar("T")

# 컬렉션 이름
USERS = "users"
REFRESH_TOKENS = "refresh_tokens"
SURVEYS = "surveys"
ROOMS = "rooms"
PERSONAS = "personas"
CHAT_MESSAGES = "chat_messages"
EMAIL_VERIFICATIONS = "email_verifications"
EMAIL_SEND_LOGS = "email_send_logs"

_OBJECT_ID_RE = re.compile(r"^[0-9a-f]{24}$")
_REDACTED = "<가린 URI>"


def make_mongo_client(settings) -> AsyncMongoClient:
    """설정으로 AsyncMongoClient를 만든다. 시각은 aware UTC로 주고받는다."""
    timeout = settings.MONGODB_TIMEOUT_MS
    return AsyncMongoClient(
        settings.MONGODB_URI,
        tz_aware=True,
        tzinfo=UTC,
        serverSelectionTimeoutMS=timeout,
        connectTimeoutMS=timeout,
        appname="timeroom",
    )


async def ensure_indexes(db: AsyncDatabase) -> None:
    """필요한 인덱스를 만든다. 같은 이름·같은 옵션이라 여러 번 실행해도 오류가 없다."""
    # 이메일 가입 사용자만 email 필드를 가진다(카카오 사용자는 필드 없음) → 문자열일 때만 고유
    await db[USERS].create_index(
        [("email", ASCENDING)],
        name="users_email_unique",
        unique=True,
        partialFilterExpression={"email": {"$type": "string"}},
    )
    await db[USERS].create_index([("kakao_id", ASCENDING)], name="users_kakao_id_unique", unique=True,
                                 partialFilterExpression={"kakao_id": {"$exists": True}})
    await db[REFRESH_TOKENS].create_index([("token_hash", ASCENDING)], name="refresh_tokens_hash_unique", unique=True)
    # 만료 시각이 지나면 서버가 자동으로 지운다
    await db[REFRESH_TOKENS].create_index([("expires_at", ASCENDING)], name="refresh_tokens_expires_ttl",
                                          expireAfterSeconds=0)
    await db[REFRESH_TOKENS].create_index([("user_id", ASCENDING)], name="refresh_tokens_user")
    await db[SURVEYS].create_index([("user_id", ASCENDING)], name="surveys_user_unique", unique=True)
    await db[ROOMS].create_index(
        [("user_id", ASCENDING), ("kind", ASCENDING), ("seq", ASCENDING)],
        name="rooms_user_kind_seq_unique",
        unique=True,
    )
    await db[PERSONAS].create_index([("room_id", ASCENDING)], name="personas_room_unique", unique=True)
    await db[CHAT_MESSAGES].create_index(
        [("room_id", ASCENDING), ("created_at", ASCENDING), ("_id", ASCENDING)],
        name="chat_messages_room_order",
    )
    await db[EMAIL_VERIFICATIONS].create_index([("email", ASCENDING)], name="email_verifications_email_unique",
                                               unique=True)
    await db[EMAIL_VERIFICATIONS].create_index([("expires_at", ASCENDING)], name="email_verifications_expires_ttl",
                                               expireAfterSeconds=0)
    await db[EMAIL_SEND_LOGS].create_index([("sent_at", ASCENDING)], name="email_send_logs_ttl",
                                           expireAfterSeconds=24 * 60 * 60)


async def run_transaction(db: AsyncDatabase, fn: Callable[[AsyncClientSession], Awaitable[T]]) -> T:
    """fn을 트랜잭션 안에서 실행한다. 일시적 오류(WriteConflict 등)는 자동 재시도된다.

    fn은 여러 번 실행될 수 있으므로 ObjectId 생성 등은 fn 안에서 하고, 모든 연산에 session을 넘긴다.
    """
    async with db.client.start_session() as session:
        return await session.with_transaction(fn)


def parse_object_id(value) -> ObjectId | None:
    """24자 소문자 hex 문자열이면 ObjectId, 아니면 None(호출 쪽에서 404로 처리)."""
    if not isinstance(value, str) or not _OBJECT_ID_RE.fullmatch(value):
        return None
    return ObjectId(value)


def redact_uri(uri: str) -> str:
    """URI의 비밀번호를 ***로 가리고 쿼리 문자열을 통째로 지운다. 파싱에 실패하면 전체를 가린다."""
    try:
        parts = urlsplit(uri)
        if not parts.scheme or not parts.netloc:
            return _REDACTED
        userinfo, at, hosts = parts.netloc.rpartition("@")
        if at:
            user, colon, _password = userinfo.partition(":")
            netloc = f"{user}:***@{hosts}" if colon else f"{user}@{hosts}"
        else:
            netloc = hosts
        return f"{parts.scheme}://{netloc}{parts.path or '/'}"
    except Exception:
        return _REDACTED


async def try_ensure_indexes(app) -> bool:
    """인덱스를 만들어 본다. 실패하면 경고만 남기고 False (어떤 예외든 앱을 멈추지 않는다)."""
    try:
        await ensure_indexes(app.state.db)
    except Exception as exc:
        # 예외 메시지에 URI가 담길 수 있으므로 종류와 가린 URI만 남긴다
        logger.warning("MongoDB 인덱스를 만들지 못했습니다(%s, %s)", type(exc).__name__,
                       redact_uri(app.state.settings.MONGODB_URI))
        return False
    return True


async def ensure_ready(app) -> bool:
    """인덱스가 준비됐으면 True. 아니면 앱별 잠금 안에서 인덱스 생성을 한 번 다시 시도한다."""
    if getattr(app.state, "indexes_ready", False):
        return True
    lock = getattr(app.state, "indexes_lock", None)
    if lock is None:
        lock = app.state.indexes_lock = asyncio.Lock()
    async with lock:
        if getattr(app.state, "indexes_ready", False):
            return True
        app.state.indexes_ready = await try_ensure_indexes(app)
        return app.state.indexes_ready


async def get_db(request: Request) -> AsyncDatabase:
    """요청용 DB. 인덱스가 준비되지 않았고 다시 만들 수도 없으면 503 DB_UNAVAILABLE."""
    app = request.app
    db = getattr(app.state, "db", None)
    if db is None:
        raise RuntimeError("MongoDB 클라이언트가 없습니다. 앱 lifespan 안에서(TestClient는 with로) 요청하세요.")
    if not await ensure_ready(app):
        raise AppError(503, "DB_UNAVAILABLE", "데이터베이스에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.")
    return db
