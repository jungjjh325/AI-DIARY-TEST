"""인증: 비밀번호 해시(argon2), access 토큰(JWT), refresh 토큰(DB에 해시만 저장)."""
import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from bson import ObjectId
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import schemas as s
from app.db import REFRESH_TOKENS, USERS, run_transaction
from app.errors import AppError
from app.models import RefreshToken, User

_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("timeroom-dummy-password")  # 없는 이메일도 같은 시간이 걸리게
ALGORITHM = "HS256"


def to_db_time(dt: datetime) -> datetime:
    """DB에는 UTC 기준 naive datetime으로 저장한다."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def from_db_time(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


# ----- 비밀번호 -----

def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


# ----- access 토큰 -----

def _secret(settings) -> str:
    if not settings.JWT_SECRET:
        raise AppError(500, "SERVER_MISCONFIGURED", "서버 설정(JWT_SECRET)이 없습니다. 관리자에게 알려 주세요.")
    return settings.JWT_SECRET


def create_access_token(user_id: str, settings, now: datetime) -> str:
    issued = int(now.timestamp())
    payload = {
        "sub": str(user_id),
        "type": "access",
        "iat": issued,
        "exp": issued + settings.ACCESS_TOKEN_MINUTES * 60,
    }
    return jwt.encode(payload, _secret(settings), algorithm=ALGORITHM)


def decode_access_token(token: str, settings, now: datetime) -> int:
    return decode_access_payload(token, settings, now)[0]


def decode_access_payload(token: str, settings, now: datetime) -> tuple[int, int]:
    """유효하면 (user_id, iat). 만료는 TOKEN_EXPIRED, 그 밖의 문제는 UNAUTHORIZED (401).

    만료 검사는 주입된 now로 한다(테스트에서 시각을 고정할 수 있게).
    """
    try:
        payload = jwt.decode(
            token, _secret(settings), algorithms=[ALGORITHM],
            options={"verify_exp": False, "verify_iat": False, "require": ["sub", "exp", "type"]},
        )
    except jwt.PyJWTError:
        raise AppError(401, "UNAUTHORIZED", "로그인이 필요합니다.") from None
    if payload.get("type") != "access":
        raise AppError(401, "UNAUTHORIZED", "로그인이 필요합니다.")
    if now.timestamp() >= float(payload["exp"]):
        raise AppError(401, "TOKEN_EXPIRED", "로그인이 만료되었습니다. 토큰을 갱신해 주세요.")
    try:
        return int(payload["sub"]), int(payload.get("iat", 0))
    except (TypeError, ValueError):
        raise AppError(401, "UNAUTHORIZED", "로그인이 필요합니다.") from None


# ----- refresh 토큰 -----

def _hash_refresh(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def user_out(user: dict) -> s.User:
    return s.User(id=str(user["_id"]), email=user.get("email"), nickname=user["nickname"],
                  created_at=from_db_time(user["created_at"]))


async def issue_tokens(db: AsyncDatabase, user: dict, settings, now: datetime, *,
                       session: AsyncClientSession | None = None) -> s.TokenPair:
    """access + refresh 토큰을 새로 발급한다. refresh 토큰은 해시만 저장한다(트랜잭션은 호출하는 쪽)."""
    raw = secrets.token_urlsafe(48)
    await db[REFRESH_TOKENS].insert_one({
        "_id": ObjectId(),
        "user_id": user["_id"],
        "token_hash": _hash_refresh(raw),
        "expires_at": now + timedelta(days=settings.REFRESH_TOKEN_DAYS),
        "revoked_at": None,
    }, session=session)
    return s.TokenPair(
        access_token=create_access_token(str(user["_id"]), settings, now),
        refresh_token=raw,
        user=user_out(user),
    )


def _invalid_refresh() -> AppError:
    return AppError(401, "INVALID_REFRESH_TOKEN", "다시 로그인해 주세요.")


def rotate_refresh(db: Session, raw_refresh: str, settings, now: datetime) -> s.TokenPair:
    """쓴 refresh 토큰은 폐기하고 새 토큰 쌍을 준다."""
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == _hash_refresh(raw_refresh)))
    if row is None or row.revoked_at is not None or from_db_time(row.expires_at) <= now:
        raise _invalid_refresh()
    user = db.get(User, row.user_id)
    if user is None:
        raise _invalid_refresh()
    # 같은 토큰으로 동시에 요청해도 한 번만 성공하게 조건부로 폐기한다
    revoked = db.execute(
        update(RefreshToken).where(RefreshToken.id == row.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=to_db_time(now))
    ).rowcount
    if revoked != 1:
        db.rollback()
        raise _invalid_refresh()
    pair = issue_tokens(db, user, settings, now)
    db.commit()
    return pair


def revoke_refresh(db: Session, user: User, raw_refresh: str, now: datetime) -> None:
    """본인 refresh 토큰을 폐기한다. 이미 무효이거나 남의 토큰이면 아무것도 하지 않는다."""
    row = db.scalar(select(RefreshToken).where(
        RefreshToken.token_hash == _hash_refresh(raw_refresh), RefreshToken.user_id == user.id,
    ))
    if row is not None and row.revoked_at is None:
        row.revoked_at = to_db_time(now)
        db.commit()


# ----- 가입·로그인 -----

def _email_taken() -> AppError:
    return AppError(409, "EMAIL_TAKEN", "이미 가입한 이메일입니다.")


async def signup(db: AsyncDatabase, body: s.SignupIn, settings, now: datetime) -> s.TokenPair:
    """사용자와 refresh 토큰을 한 트랜잭션으로 만든다. 같은 이메일은 고유 인덱스가 막는다(409)."""
    email = body.email.strip().lower()
    nickname = body.nickname.strip()
    # argon2 해시는 무거우므로 트랜잭션 밖, 스레드풀에서 먼저 끝낸다
    password_hash = await run_in_threadpool(hash_password, body.password)
    if await db[USERS].find_one({"email": email}, {"_id": 1}) is not None:
        raise _email_taken()

    async def _txn(session: AsyncClientSession) -> s.TokenPair:
        # 재시도될 수 있으므로 ObjectId는 시도마다 새로 만든다
        user = {"_id": ObjectId(), "email": email, "password_hash": password_hash, "nickname": nickname,
                "created_at": now, "rev": 0}
        await db[USERS].insert_one(user, session=session)
        return await issue_tokens(db, user, settings, now, session=session)

    try:
        return await run_transaction(db, _txn)
    except DuplicateKeyError as exc:
        if (exc.details or {}).get("keyPattern") == {"email": 1}:  # 같은 이메일 가입이 동시에 들어온 경우
            raise _email_taken() from None
        raise


def login(db: Session, body: s.LoginIn, settings, now: datetime) -> s.TokenPair:
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    ok = verify_password(user.password_hash if user else _DUMMY_HASH, body.password)
    if user is None or not ok:
        raise AppError(401, "INVALID_CREDENTIALS", "이메일 또는 비밀번호가 맞지 않습니다.")
    pair = issue_tokens(db, user, settings, now)
    db.commit()
    return pair
