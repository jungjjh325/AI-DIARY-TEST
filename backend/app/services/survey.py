"""가입 설문: 답 검증, 저장, 설문 방(임시 인격) 준비."""
from datetime import datetime

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app import schemas as s
from app.core import meta_values
from app.db import CHAT_MESSAGES, PERSONAS, ROOMS, SURVEYS, USERS, run_transaction
from app.errors import AppError

SURVEY_ROOM_SEQ = 1
MAX_ANSWER_CHARS = 500  # 답 하나의 최대 글자 수 (프롬프트가 너무 길어지지 않게)


def _invalid(detail: str) -> AppError:
    return AppError(422, "VALIDATION_ERROR", f"입력값이 올바르지 않습니다: {detail}")


def validate_answers(answers: dict, questions: list[dict]) -> None:
    """모든 문항에 답해야 하고, 없는 문항은 안 되며, 선택형은 선택지 안의 값이어야 한다."""
    ids = [q["id"] for q in questions]
    unknown = sorted(set(answers) - set(ids))
    if unknown:
        raise _invalid(f"없는 문항 {', '.join(unknown)}")
    missing = [i for i in ids if i not in answers]
    if missing:
        raise _invalid(f"답하지 않은 문항 {', '.join(missing)}")
    for q in questions:
        value = answers[q["id"]]
        values = value if isinstance(value, list) else [value]
        if not values or any(not isinstance(v, str) or not v.strip() for v in values):
            raise _invalid(f"{q['id']} 답이 비어 있음")
        if any(len(v) > MAX_ANSWER_CHARS for v in values):
            raise _invalid(f"{q['id']} 답이 {MAX_ANSWER_CHARS}자를 넘음")
        if q["kind"] == "choice":
            if isinstance(value, list) or value not in q["choices"]:
                raise _invalid(f"{q['id']}는 선택지 중 하나여야 함")


async def get_survey(db: AsyncDatabase, user: dict) -> dict | None:
    return await db[SURVEYS].find_one({"user_id": user["_id"]})


async def survey_room(db: AsyncDatabase, user: dict) -> dict | None:
    return await db[ROOMS].find_one({"user_id": user["_id"], "kind": "survey", "seq": SURVEY_ROOM_SEQ})


# 동시 제출 때 upsert가 겹치면 나는 중복 키 (트랜잭션 전체를 한 번 더 실행하면 기존 문서를 갱신한다)
_RETRY_KEYS = ({"user_id": 1}, {"user_id": 1, "kind": 1, "seq": 1})


async def submit_survey(db: AsyncDatabase, user: dict, answers: dict, now: datetime) -> tuple[dict, dict]:
    """설문을 저장(다시 내면 덮어씀)하고 설문 방을 building으로 만든다. (설문 문서, 방 문서)를 돌려준다.

    다시 낸 경우 같은 방을 쓰고, 그 방의 인격과 대화 기록은 지운다. 생성은 호출한 쪽이 백그라운드로 시작한다.
    """
    validate_answers(answers, meta_values.SURVEY_QUESTIONS)
    day = now.date().isoformat()

    async def _txn(session: AsyncClientSession) -> tuple[dict, dict]:
        # 사용자 문서에 실제로 써서 탈퇴 트랜잭션과 충돌하게 한다. 그 사이 탈퇴했으면 아무것도 만들지 않는다
        bumped = await db[USERS].update_one({"_id": user["_id"]}, {"$inc": {"rev": 1}}, session=session)
        if bumped.matched_count == 0:
            raise AppError(401, "UNAUTHORIZED", "로그인이 필요합니다.")
        survey = await db[SURVEYS].find_one_and_update(
            {"user_id": user["_id"]},
            {"$set": {"answers": answers, "created_at": now}},
            upsert=True, return_document=ReturnDocument.AFTER, session=session,
        )
        room = await db[ROOMS].find_one_and_update(
            {"user_id": user["_id"], "kind": "survey", "seq": SURVEY_ROOM_SEQ},
            {
                "$setOnInsert": {"created_at": now},
                "$set": {"status": "building", "period_start": day, "period_end": day, "build_id": ObjectId()},
                "$inc": {"rev": 1, "chat_gen": 1},
            },
            upsert=True, return_document=ReturnDocument.AFTER, session=session,
        )
        await db[PERSONAS].delete_many({"room_id": room["_id"]}, session=session)
        await db[CHAT_MESSAGES].delete_many({"room_id": room["_id"]}, session=session)
        return survey, room

    try:
        return await run_transaction(db, _txn)
    except DuplicateKeyError as exc:
        if (exc.details or {}).get("keyPattern") not in _RETRY_KEYS:
            raise
        return await run_transaction(db, _txn)


def survey_out(survey: dict, room: dict) -> s.SurveyOut:
    return s.SurveyOut(answers=survey["answers"], created_at=survey["created_at"], room_id=str(room["_id"]))
