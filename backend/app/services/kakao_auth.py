"""카카오 로그인·가입. 처음 온 사람은 임시표(signup_token)를 받고 닉네임을 확인한 뒤 가입한다."""
import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode

import jwt
from bson import ObjectId
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app import schemas as s
from app.adapters.kakao import AUTHORIZE_URL, KakaoClient, KakaoCodeError, KakaoError
from app.config import jwt_secret
from app.db import USERS, run_transaction
from app.errors import AppError
from app.services import auth

logger = logging.getLogger(__name__)

SIGNUP_TOKEN_TYPE = "kakao_signup"
SIGNUP_TOKEN_MINUTES = 10


def _require_settings(settings) -> None:
    if not (settings.KAKAO_REST_API_KEY and settings.KAKAO_CLIENT_SECRET and settings.KAKAO_REDIRECT_URIS):
        raise AppError(500, "SERVER_MISCONFIGURED", "서버에 카카오 로그인 설정이 없습니다. 관리자에게 알려 주세요.")


def start_info(settings) -> s.KakaoStartOut:
    _require_settings(settings)
    redirect_uri = settings.KAKAO_REDIRECT_URIS[0]
    query = urlencode({"client_id": settings.KAKAO_REST_API_KEY, "redirect_uri": redirect_uri,
                       "response_type": "code"})
    return s.KakaoStartOut(authorize_url=f"{AUTHORIZE_URL}?{query}", redirect_uri=redirect_uri)


async def login(db: AsyncDatabase, body: s.KakaoLoginIn, client: KakaoClient, settings,
                now: datetime) -> s.TokenPair | s.KakaoSignupRequired:
    _require_settings(settings)
    if body.redirect_uri not in settings.KAKAO_REDIRECT_URIS:
        raise AppError(400, "INVALID_REDIRECT_URI", "허용하지 않은 카카오 로그인 주소입니다.")
    try:
        kakao = await client.login(body.code, body.redirect_uri)
    except KakaoCodeError:
        raise AppError(401, "KAKAO_LOGIN_FAILED",
                       "카카오 로그인이 만료되었거나 거부되었습니다. 다시 로그인해 주세요.") from None
    except KakaoError as exc:
        logger.warning("카카오 로그인 통신 실패(%s)", exc)
        raise AppError(502, "KAKAO_UNAVAILABLE", "카카오와 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.") from None

    async def _txn(session: AsyncClientSession) -> s.TokenPair | None:
        user = await db[USERS].find_one_and_update({"kakao_id": kakao.kakao_id}, {"$inc": {"rev": 1}}, session=session)
        return await auth.issue_tokens(db, user, settings, now, session=session) if user else None

    tokens = await run_transaction(db, _txn)
    if tokens is not None:
        return tokens
    issued = int(now.timestamp())
    token = jwt.encode(
        {"type": SIGNUP_TOKEN_TYPE, "kakao_id": kakao.kakao_id, "iat": issued,
         "exp": issued + int(timedelta(minutes=SIGNUP_TOKEN_MINUTES).total_seconds())},
        jwt_secret(settings), algorithm=auth.ALGORITHM)
    return s.KakaoSignupRequired(signup_token=token, nickname=kakao.nickname)


def _read_signup_token(token: str, settings, now: datetime) -> int:
    invalid = AppError(401, "INVALID_SIGNUP_TOKEN",
                       "가입 시간이 지났거나 잘못된 요청입니다. 카카오 로그인부터 다시 해 주세요.")
    try:
        payload = jwt.decode(token, jwt_secret(settings), algorithms=[auth.ALGORITHM],
                             options={"verify_exp": False, "verify_iat": False,
                                      "require": ["type", "kakao_id", "exp"]})
    except jwt.PyJWTError:
        raise invalid from None
    kakao_id, exp = payload["kakao_id"], payload["exp"]
    if (payload["type"] != SIGNUP_TOKEN_TYPE or type(kakao_id) is not int or type(exp) is not int
            or now.timestamp() >= exp):
        raise invalid
    return kakao_id


async def signup(db: AsyncDatabase, body: s.KakaoSignupIn, settings, now: datetime) -> s.TokenPair:
    kakao_id = _read_signup_token(body.signup_token, settings, now)

    async def _txn(session: AsyncClientSession) -> s.TokenPair:
        # email·password_hash 필드는 만들지 않는다(이메일 고유 인덱스와 섞이지 않게)
        user = {"_id": ObjectId(), "kakao_id": kakao_id, "nickname": body.nickname, "created_at": now, "rev": 0}
        await db[USERS].insert_one(user, session=session)
        return await auth.issue_tokens(db, user, settings, now, session=session)

    try:
        return await run_transaction(db, _txn)
    except DuplicateKeyError as exc:
        if (exc.details or {}).get("keyPattern") == {"kakao_id": 1}:
            raise AppError(409, "KAKAO_ALREADY_REGISTERED",
                           "이미 가입한 카카오 계정입니다. 다시 로그인해 주세요.") from None
        raise
