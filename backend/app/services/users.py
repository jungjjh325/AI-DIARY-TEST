"""사용자 계정: 탈퇴(그 사용자의 모든 문서를 한 트랜잭션으로 삭제)."""
from bson import ObjectId
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase

from app.db import CHAT_MESSAGES, PERSONAS, REFRESH_TOKENS, ROOMS, SURVEYS, USERS, run_transaction
from app.errors import AppError

# 종속 문서부터 지우고 사용자 문서를 마지막에 지운다
DELETE_ORDER: tuple[str, ...] = (CHAT_MESSAGES, PERSONAS, ROOMS, SURVEYS, REFRESH_TOKENS, USERS)


async def _delete_step(db: AsyncDatabase, session: AsyncClientSession, collection: str, flt: dict) -> None:
    """삭제 한 단계. 트랜잭션 세션 안에서 실행한다."""
    await db[collection].delete_many(flt, session=session)


async def delete_account(db: AsyncDatabase, user_id: ObjectId) -> None:
    """탈퇴. 중간에 실패하면 트랜잭션이 롤백되어 아무것도 지워지지 않는다."""

    async def _txn(session: AsyncClientSession) -> None:
        # 사용자 문서를 먼저 써서 같은 사용자의 늦은 쓰기 트랜잭션과 충돌하게 한다
        bumped = await db[USERS].update_one({"_id": user_id}, {"$inc": {"rev": 1}}, session=session)
        if bumped.matched_count == 0:
            raise AppError(401, "UNAUTHORIZED", "로그인이 필요합니다.")
        rooms = await db[ROOMS].find({"user_id": user_id}, {"_id": 1}, session=session).to_list()
        room_ids = [r["_id"] for r in rooms]
        filters = {
            CHAT_MESSAGES: {"room_id": {"$in": room_ids}},
            PERSONAS: {"room_id": {"$in": room_ids}},
            ROOMS: {"user_id": user_id},
            SURVEYS: {"user_id": user_id},
            REFRESH_TOKENS: {"user_id": user_id},
            USERS: {"_id": user_id},
        }
        for collection in DELETE_ORDER:
            await _delete_step(db, session, collection, filters[collection])

    await run_transaction(db, _txn)
