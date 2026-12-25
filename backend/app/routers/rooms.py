"""시간의 방·인격·대화."""
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pymongo.asynchronous.database import AsyncDatabase

from app import schemas as s
from app.deps import get_current_user, get_db, get_llm, get_now, get_settings_dep
from app.services import chat as chat_service
from app.services import persona, room as room_service

router = APIRouter(tags=["rooms"])


@router.get("/rooms", response_model=list[s.RoomOut])
async def list_rooms(user: dict = Depends(get_current_user), db: AsyncDatabase = Depends(get_db),
                     settings=Depends(get_settings_dep), now: datetime = Depends(get_now)):
    """제한 시간이 지나도록 끝나지 않은 인격 생성은 failed로 보인다."""
    await room_service.fail_expired_builds(db, user, settings, now)
    return [await room_service.room_out(db, r, settings) for r in await room_service.list_rooms(db, user)]


@router.get("/rooms/{id}", response_model=s.RoomOut)
async def get_room(id: str, user: dict = Depends(get_current_user), db: AsyncDatabase = Depends(get_db),
                   settings=Depends(get_settings_dep), now: datetime = Depends(get_now)):
    """형식이 틀린 ID·없는 방·남의 방은 404 NOT_FOUND. 제한 시간이 지난 building은 failed로 보인다."""
    await room_service.fail_expired_builds(db, user, settings, now)
    return await room_service.room_out(db, await room_service.get_room(db, user, id), settings)


@router.post("/rooms/{id}/build", response_model=s.RoomOut, status_code=202)
async def build_room(id: str, request: Request, background: BackgroundTasks,
                     user: dict = Depends(get_current_user), db: AsyncDatabase = Depends(get_db),
                     llm=Depends(get_llm), settings=Depends(get_settings_dep), now: datetime = Depends(get_now)):
    """ready·failed 방과 제한 시간이 지난 building 방의 인격 생성을 시작한다. 그 밖의 상태는 409 ROOM_NOT_BUILDABLE."""
    room = await room_service.request_build(db, user, id, settings, now)
    background.add_task(persona.run_build, request.app.state.db, llm, room["_id"], room["build_id"])
    return await room_service.room_out(db, room, settings)


@router.post("/rooms/{id}/chat", response_model=s.ChatReply)
async def chat(id: str, body: s.ChatIn, user: dict = Depends(get_current_user),
               db: AsyncDatabase = Depends(get_db), llm=Depends(get_llm), now: datetime = Depends(get_now)):
    """built 방에서만. 아니면 409 ROOM_NOT_READY, AI 호출 실패는 502 LLM_ERROR(기록 안 남음)."""
    return await chat_service.send_message(db, llm, user, id, body.message, body.mood, now)


@router.get("/rooms/{id}/chat", response_model=list[s.ChatMessageOut])
async def chat_history(id: str, user: dict = Depends(get_current_user), db: AsyncDatabase = Depends(get_db)):
    return await chat_service.history(db, user, id)


@router.delete("/rooms/{id}/chat", status_code=204)
async def reset_chat(id: str, user: dict = Depends(get_current_user), db: AsyncDatabase = Depends(get_db)):
    await chat_service.reset(db, user, id)
