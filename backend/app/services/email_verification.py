"""이메일 인증번호: 발송과 확인. 번호 원문은 저장하지 않고 로그에도 남기지 않는다."""
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from starlette.concurrency import run_in_threadpool

from app import schemas as s
from app.adapters.mail import Mailer, MailError
from app.db import EMAIL_SEND_LOGS, EMAIL_VERIFICATIONS, USERS
from app.errors import AppError

logger = logging.getLogger(__name__)

CODE_MINUTES = 5
RESEND_SECONDS = 60
MAX_ATTEMPTS = 5
DAILY_PER_EMAIL = 10


def _hash(settings, value: str) -> str:
    """6자리 번호는 단순 해시로는 쉽게 풀리므로 서버 비밀값으로 서명한다."""
    if not settings.JWT_SECRET:
        raise AppError(500, "SERVER_MISCONFIGURED", "서버 설정(JWT_SECRET)이 없습니다. 관리자에게 알려 주세요.")
    return hmac.new(settings.JWT_SECRET.encode(), f"email-verify:{value}".encode(), hashlib.sha256).hexdigest()


def invalid_code() -> AppError:
    return AppError(400, "INVALID_EMAIL_CODE", "인증번호가 틀렸거나 만료되었습니다. 다시 확인하거나 새로 받아 주세요.")


async def send_code(db: AsyncDatabase, raw_email: str, mailer: Mailer, settings, now: datetime) -> s.EmailCodeOut:
    email = raw_email.strip().lower()
    if await db[USERS].find_one({"email": email}, {"_id": 1}) is not None:
        raise AppError(409, "EMAIL_TAKEN", "이미 가입한 이메일입니다.")

    email_hash = _hash(settings, email)
    recent = {"sent_at": {"$gt": now - timedelta(days=1)}}
    if (await db[EMAIL_SEND_LOGS].count_documents({"email_hash": email_hash, **recent}) >= DAILY_PER_EMAIL
            or await db[EMAIL_SEND_LOGS].count_documents(recent) >= settings.EMAIL_DAILY_LIMIT):
        raise AppError(429, "EMAIL_DAILY_LIMIT",
                       "오늘 보낼 수 있는 인증 메일을 모두 썼습니다. 내일 다시 시도해 주세요.")

    code = f"{secrets.randbelow(1_000_000):06d}"
    code_hash = _hash(settings, f"{email}:{code}")
    try:
        # 60초 안에 보낸 문서가 있으면 조건에 안 맞아 새로 넣으려다 고유 인덱스에 걸린다(동시 요청 포함)
        await db[EMAIL_VERIFICATIONS].update_one(
            {"email": email, "sent_at": {"$lte": now - timedelta(seconds=RESEND_SECONDS)}},
            {"$set": {"code_hash": code_hash, "attempts": 0, "sent_at": now,
                      "expires_at": now + timedelta(minutes=CODE_MINUTES)}},
            upsert=True,
        )
    except DuplicateKeyError:
        raise AppError(429, "EMAIL_RESEND_TOO_SOON", "인증 메일은 1분에 한 번만 보낼 수 있습니다.") from None

    text = (f"인증번호: {code}\n\n{CODE_MINUTES}분 안에 회원가입 화면에 입력해 주세요.\n"
            "직접 요청하지 않았다면 이 메일을 무시하세요.")
    try:
        await run_in_threadpool(mailer.send, email, "[AI 일기장] 이메일 인증번호", text)
    except (MailError, AppError) as exc:
        # 못 보냈으면 기다리지 않고 다시 시도할 수 있게 지운다
        await db[EMAIL_VERIFICATIONS].delete_one({"email": email, "code_hash": code_hash})
        if isinstance(exc, AppError):
            raise
        logger.warning("인증 메일을 보내지 못했습니다(%s)", exc)
        raise AppError(502, "EMAIL_SEND_FAILED", "인증 메일을 보내지 못했습니다. 잠시 후 다시 시도해 주세요.") from None
    await db[EMAIL_SEND_LOGS].insert_one({"email_hash": email_hash, "sent_at": now})
    return s.EmailCodeOut(expires_in=CODE_MINUTES * 60, resend_after=RESEND_SECONDS)


async def check_code(db: AsyncDatabase, email: str, code: str, settings, now: datetime) -> dict:
    """맞으면 가입 트랜잭션에서 지울 문서 조건을 돌려준다. 시도 횟수를 먼저 올려 동시에 찍어 보지 못하게 한다."""
    row = await db[EMAIL_VERIFICATIONS].find_one_and_update(
        {"email": email, "expires_at": {"$gt": now}, "attempts": {"$lt": MAX_ATTEMPTS}},
        {"$inc": {"attempts": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if row is None or not hmac.compare_digest(row["code_hash"], _hash(settings, f"{email}:{code}")):
        raise invalid_code()
    return {"_id": row["_id"], "code_hash": row["code_hash"]}
