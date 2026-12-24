"""앱 팩토리."""
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.adapters.kakao import HttpKakaoClient, KakaoClient
from app.adapters.llm import LLMClient, make_llm
from app.adapters.mail import Mailer, make_mailer
from app.config import Settings, get_settings
from app.db import make_mongo_client, try_ensure_indexes
from app.errors import register_error_handlers
from app.routers import account, couple, diaries, health, kakao_dev, meta, rooms

API_PREFIX = "/api/v1"

DESCRIPTION = """
타임룸(TimeRoom) 백엔드 API.

2단계: 인증·사용자·설문·방·대화·meta는 실제 구현이다. 일기·미디어·커플·공유는 아직 **목(mock)** 이며
응답 헤더 `X-Mock: true`로 구분한다(로그인은 실제 토큰이 필요). 응답 모양(스키마)은 실제 구현에서도 그대로 유지한다.

에러는 항상 `{"error": {"code": "...", "message": "한국어 안내"}}` 형식이다.
"""


def _utcnow() -> datetime:
    return datetime.now(UTC)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """앱 시작 때 MongoDB 클라이언트를 만들고 인덱스를 준비한다. 종료 때 클라이언트를 닫는다.

    인덱스 생성이 실패해도(DB에 닿지 않음) 앱은 뜨고, 요청 때 get_db가 다시 시도한다.
    """
    settings = app.state.settings
    app.state.mongo = make_mongo_client(settings)
    app.state.db = app.state.mongo[settings.MONGODB_DB]
    try:
        app.state.indexes_ready = await try_ensure_indexes(app)
        yield
    finally:
        await app.state.mongo.close()


def create_app(
    settings: Settings | None = None,
    *,
    llm: LLMClient | None = None,
    mailer: Mailer | None = None,
    kakao: KakaoClient | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    """llm·mailer·kakao·clock은 테스트에서 가짜 구현과 고정 시각을 넣을 때 쓴다."""
    settings = settings or get_settings()
    # pymongo DEBUG 명령 로그에는 문서 내용(설문 답·대화·토큰 해시)이 담기므로 끈다
    logging.getLogger("pymongo").setLevel(logging.WARNING)
    for name in ("httpx", "httpcore"):  # 카카오 통신 내용이 DEBUG 로그에 남지 않게
        logging.getLogger(name).setLevel(logging.WARNING)
    app = FastAPI(title="TimeRoom API", version="0.1.0", description=DESCRIPTION, lifespan=lifespan)
    app.state.settings = settings
    app.state.llm = llm or make_llm(settings)
    app.state.mailer = mailer or make_mailer(settings)
    app.state.kakao = kakao or HttpKakaoClient(settings)
    app.state.clock = clock or _utcnow

    if settings.CORS_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ORIGINS,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Mock"],
        )

    register_error_handlers(app)

    app.include_router(health.router)
    if settings.KAKAO_DEV_FRONT_URL:
        logging.getLogger("uvicorn.access").addFilter(kakao_dev.HideCallbackQuery())
        app.include_router(kakao_dev.router)
    for router in (account.public, account.protected, meta.router, diaries.router, rooms.router, couple.router):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
