"""방의 인격과 대화: 전송, 기록 조회, 초기화."""
import logging
from datetime import date, datetime

from bson import ObjectId
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from starlette.concurrency import run_in_threadpool

from app import schemas as s
from app.adapters.llm.base import LLMClient, LLMError
from app.core.chat import MAX_TURNS, build_system_prompt, parse_reply
from app.core.profile import Profile
from app.db import CHAT_MESSAGES, PERSONAS, ROOMS, USERS, run_transaction
from app.errors import AppError
from app.services.room import get_room

logger = logging.getLogger(__name__)

SNIPPET_MAX = 80

# 대화 순서: 같은 시각이면 클라이언트가 순서대로 만든 ObjectId로 구분한다
_ORDER = [("created_at", 1), ("_id", 1)]


def _not_ready(message: str = "아직 대화할 수 없는 방입니다.") -> AppError:
    return AppError(409, "ROOM_NOT_READY", message)


async def _snippets(db: AsyncDatabase, room: dict) -> dict[str, str]:
    """방 사본 일기: 날짜 → 본문. 일기 사본 컬렉션은 4단계에서 만든다(지금은 비어 있음)."""
    return {}


def _evidence(dates: list[str], diaries: dict[str, str]) -> list[s.Evidence]:
    out = []
    for d in dates:
        text = diaries.get(d, "").strip()
        snippet = text if len(text) <= SNIPPET_MAX else text[: SNIPPET_MAX - 1] + "…"
        out.append(s.Evidence(date=date.fromisoformat(d), snippet=snippet or "(내용 없음)"))
    return out


async def _recent_turns(db: AsyncDatabase, room_id: ObjectId) -> list[dict[str, str]]:
    """최근 10턴(사용자+답변 = 1턴)을 오래된 순으로."""
    cursor = (db[CHAT_MESSAGES].find({"room_id": room_id}, {"role": 1, "content": 1})
              .sort([("created_at", -1), ("_id", -1)]).limit(MAX_TURNS * 2))
    rows = await cursor.to_list()
    rows.reverse()
    # 잘린 경계가 assistant로 시작하면 짝이 맞지 않으므로 버린다
    while rows and rows[0]["role"] != "user":
        rows.pop(0)
    return [{"role": r["role"], "content": r["content"]} for r in rows]


async def send_message(db: AsyncDatabase, llm: LLMClient, user: dict, room_id: str, message: str, mood: str,
                       now: datetime) -> s.ChatReply:
    room = await get_room(db, user, room_id)
    if room["status"] != "built":
        raise _not_ready()
    persona = await db[PERSONAS].find_one({"room_id": room["_id"]})
    if persona is None:
        raise _not_ready()

    diaries = await _snippets(db, room)
    system = build_system_prompt(
        Profile.model_validate(persona["profile"]),
        room.get("period_start") or "",
        room.get("period_end") or "",
        mood,
        now.date().isoformat(),
        sorted(diaries.items()),
    )
    messages = [{"role": "system", "content": system}, *await _recent_turns(db, room["_id"]),
                {"role": "user", "content": message}]
    # LLM 호출 전에 읽은 값. 저장 때 이 값이 그대로여야 한다(재제출·재생성·초기화가 끼어들면 저장하지 않음)
    build_id = room.get("build_id")
    chat_gen = room.get("chat_gen")
    persona_id = persona["_id"]

    try:
        # 세션·트랜잭션 없이 스레드풀에서 호출한다
        raw = await run_in_threadpool(llm.complete, messages, json_mode=True)
    except LLMError as e:
        logger.warning("대화 LLM 실패: room_id=%s (%s)", room_id, type(e).__name__)
        raise AppError(502, "LLM_ERROR", "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.") from None

    reply, dates = parse_reply(raw, set(diaries))

    async def _txn(session: AsyncClientSession) -> None:
        bumped = await db[USERS].update_one({"_id": user["_id"]}, {"$inc": {"rev": 1}}, session=session)
        if bumped.matched_count == 0:  # 그 사이 탈퇴함
            raise AppError(401, "UNAUTHORIZED", "로그인이 필요합니다.")
        res = await db[ROOMS].update_one(
            {"_id": room["_id"], "status": "built", "build_id": build_id, "chat_gen": chat_gen},
            {"$inc": {"rev": 1}},
            session=session,
        )
        if res.matched_count != 1:
            raise _not_ready("그 사이 방이 바뀌었습니다. 다시 보내 주세요.")
        current = await db[PERSONAS].find_one({"room_id": room["_id"]}, {"_id": 1}, session=session)
        if current is None or current["_id"] != persona_id:
            raise _not_ready("그 사이 인격이 다시 만들어졌습니다. 다시 보내 주세요.")
        # 사용자 메시지와 답을 한 번에, 순서대로 저장한다 (시도마다 새 ObjectId)
        await db[CHAT_MESSAGES].insert_many([
            {"_id": ObjectId(), "room_id": room["_id"], "role": "user", "content": message, "mood": mood,
             "evidence_dates": [], "created_at": now},
            {"_id": ObjectId(), "room_id": room["_id"], "role": "assistant", "content": reply, "mood": mood,
             "evidence_dates": dates, "created_at": now},
        ], ordered=True, session=session)

    await run_transaction(db, _txn)
    return s.ChatReply(reply=reply, evidence=_evidence(dates, diaries))


async def history(db: AsyncDatabase, user: dict, room_id: str) -> list[s.ChatMessageOut]:
    room = await get_room(db, user, room_id)
    diaries = await _snippets(db, room)
    rows = await db[CHAT_MESSAGES].find({"room_id": room["_id"]}).sort(_ORDER).to_list()
    return [
        s.ChatMessageOut(id=str(r["_id"]), role=r["role"], content=r["content"], mood=r.get("mood"),
                         evidence=_evidence([d for d in (r.get("evidence_dates") or []) if d in diaries], diaries),
                         created_at=r["created_at"])
        for r in rows
    ]


async def reset(db: AsyncDatabase, user: dict, room_id: str) -> None:
    """대화 기록을 지운다. chat_gen을 올려서 진행 중이던 대화 요청의 답이 나중에 저장되지 않게 한다."""
    room = await get_room(db, user, room_id)

    async def _txn(session: AsyncClientSession) -> None:
        await db[ROOMS].update_one({"_id": room["_id"]}, {"$inc": {"rev": 1, "chat_gen": 1}}, session=session)
        await db[CHAT_MESSAGES].delete_many({"room_id": room["_id"]}, session=session)

    await run_transaction(db, _txn)
