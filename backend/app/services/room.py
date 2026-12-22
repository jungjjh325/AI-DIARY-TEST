"""시간의 방: 조회(본인 것만), 응답 변환, 인격 생성 재요청."""
from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from app import schemas as s
from app.db import PERSONAS, ROOMS, parse_object_id
from app.errors import AppError

SUMMARY_MAX = 80


def not_found() -> AppError:
    return AppError(404, "NOT_FOUND", "요청한 경로나 데이터를 찾을 수 없습니다.")


async def get_room(db: AsyncDatabase, user: dict, room_id: str) -> dict:
    """본인 방만. 형식이 틀린 ID·없는 방·남의 방은 모두 404."""
    oid = parse_object_id(room_id)
    if oid is None:
        raise not_found()
    room = await db[ROOMS].find_one({"_id": oid, "user_id": user["_id"]})
    if room is None:
        raise not_found()
    return room


async def list_rooms(db: AsyncDatabase, user: dict) -> list[dict]:
    """설문 방이 먼저(kind 내림차순: survey > diary), 같은 종류는 seq 순."""
    cursor = db[ROOMS].find({"user_id": user["_id"]}).sort([("kind", -1), ("seq", 1)])
    return await cursor.to_list()


def _summary(persona: dict | None) -> str | None:
    if persona is None:
        return None
    try:
        text = persona["profile"]["기본_성향"]["관심사"]["설명"]
    except (KeyError, TypeError):
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip()
    return text if len(text) <= SUMMARY_MAX else text[: SUMMARY_MAX - 1] + "…"


async def room_out(db: AsyncDatabase, room: dict, settings) -> s.RoomOut:
    if room["kind"] == "survey":
        progress = s.Progress(count=1, required=1)  # 설문 방: 설문 1개로 완성
    else:
        # 일기 컬렉션이 생기기 전(4단계 전)까지 진행도는 0
        progress = s.Progress(count=0, required=settings.ROOM_SIZE)
    persona = await db[PERSONAS].find_one({"room_id": room["_id"]}) if room["status"] == "built" else None
    return s.RoomOut(
        id=str(room["_id"]), kind=room["kind"], seq=room["seq"], status=room["status"], progress=progress,
        period_start=room.get("period_start"), period_end=room.get("period_end"),
        profile_summary=_summary(persona), created_at=room["created_at"],
    )


async def request_build(db: AsyncDatabase, user: dict, room_id: str) -> dict:
    """ready·failed 방만 다시 만들 수 있다. 조건부 갱신으로 같은 요청이 동시에 와도 한 번만 building이 된다."""
    oid = parse_object_id(room_id)
    if oid is None:
        raise not_found()
    room = await db[ROOMS].find_one_and_update(
        {"_id": oid, "user_id": user["_id"], "status": {"$in": ["ready", "failed"]}},
        {"$set": {"status": "building", "build_id": ObjectId()}, "$inc": {"rev": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if room is not None:
        return room
    if await db[ROOMS].find_one({"_id": oid, "user_id": user["_id"]}, {"_id": 1}) is None:
        raise not_found()
    raise AppError(409, "ROOM_NOT_BUILDABLE", "지금은 인격을 만들 수 없는 상태입니다.")
