"""인격(프로필) 생성. 원본 profile_builder.py의 요청·검증·근거 검사를 이식했다.

- 총 3번 시도한다. 실패한 응답 원문은 파일·로그에 남기지 않는다.
- LLM 호출 중에는 DB 트랜잭션을 열어 두지 않는다(run_build).
"""
import json
import logging
import re

from datetime import UTC, datetime

from bson import ObjectId
from pydantic import ValidationError
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from starlette.concurrency import run_in_threadpool

from app.adapters.llm.base import LLMClient, LLMError
from app.core.profile import Profile
from app.core.templates import load_prompt, render_template
from app.db import PERSONAS, ROOMS, SURVEYS, run_transaction

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3  # 첫 시도 포함 총 3번


class ProfileBuildError(RuntimeError):
    pass


def request_profile(prompt: str, llm: LLMClient) -> Profile:
    """LLM에 프로필을 요청하고 Profile로 검증한다. 형식이 틀리면 총 3번까지 다시 요청한다."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        raw = llm.complete([{"role": "user", "content": prompt}], json_mode=True)
        try:
            return Profile.model_validate_json(raw)
        except ValidationError as e:
            logger.warning("프로필 응답 검증 실패 (%d/%d번째 시도, 오류 %d개)", attempt, MAX_ATTEMPTS, e.error_count())
    raise ProfileBuildError(f"모델 응답이 프로필 형식에 맞지 않아 {MAX_ATTEMPTS}번 시도 후 중단했습니다.")


def _normalize(text: str) -> str:
    """비교용: 공백을 모두 지우고 앞뒤 따옴표를 뗀다."""
    text = text.strip().strip("\"'“”‘’")
    return re.sub(r"\s+", "", text)


def find_missing_evidence(profile: Profile, contents: list[str]) -> list[str]:
    """일기 본문과 정확히 일치하지 않는 근거 문장 (공백·앞뒤 따옴표만 무시)."""
    corpus = _normalize("".join(contents))
    return [x for x in profile.all_evidence() if _normalize(x) and _normalize(x) not in corpus]


# ----- 설문 인격 -----

def _answer_text(value) -> str:
    return ", ".join(value) if isinstance(value, list) else str(value)


def survey_prompt(answers: dict, questions: list[dict], survey_date: str) -> str:
    """survey_prompt.txt를 채운다. 기간(시작·끝)은 설문 작성일."""
    lines = [f"Q. {q['text']}\nA. {_answer_text(answers.get(q['id'], ''))}" for q in questions]
    return render_template(
        load_prompt("survey_prompt.txt"),
        {"시작날짜": survey_date, "끝날짜": survey_date, "설문_문항과_답": "\n\n".join(lines)},
    )


def neutralize_survey_profile(profile: Profile) -> Profile:
    """설문 인격은 일기 근거가 없으므로 근거 문장·사건 기록을 비우고 추정으로 표시한다."""
    data = profile.model_dump()
    basic = data["기본_성향"]
    for key in ("말투", "관심사", "생각하는_방식"):
        basic[key]["근거_문장"] = []
    basic["생각하는_방식"]["추정"] = True
    for item in data["감정_패턴"]:
        item["근거_문장"] = []
    data["사건_기록"] = []
    return Profile.model_validate(data)


def diary_prompt(snapshots: list[tuple[str, str]]) -> str:
    """일기 방용 profile_prompt.txt. snapshots는 (YYYY-MM-DD, 본문) 목록 (4단계에서 사용)."""
    ordered = sorted(snapshots, key=lambda d: d[0])
    return render_template(
        load_prompt("profile_prompt.txt"),
        {
            "시작날짜": ordered[0][0],
            "끝날짜": ordered[-1][0],
            "편수": str(len(ordered)),
            "일기_전체_날짜순": "\n\n".join(f"[{day}]\n{content}" for day, content in ordered),
        },
    )


# ----- 백그라운드 생성 -----

async def _load_prompt_input(db: AsyncDatabase, room_id: ObjectId, build_id: ObjectId):
    """프롬프트에 필요한 값만 읽는다. 방이 이 생성 요청의 것이 아니면 None."""
    from app.core import meta_values

    room = await db[ROOMS].find_one({"_id": room_id, "status": "building", "build_id": build_id})
    if room is None:
        return None
    if room["kind"] == "survey":
        survey = await db[SURVEYS].find_one({"user_id": room["user_id"]})
        # 재제출은 설문과 build_id를 한 트랜잭션에서 바꾼다. 읽는 사이 바뀌었으면 이 작업은 이미 무효다
        if await db[ROOMS].count_documents({"_id": room_id, "status": "building", "build_id": build_id}) != 1:
            return None
        if survey is None:
            return ("error", None, None)
        prompt = survey_prompt(survey["answers"], meta_values.SURVEY_QUESTIONS, room["period_start"])
        return ("survey", prompt, [])
    # 일기 방은 일기 컬렉션이 생기는 단계(4단계)에서 만든다
    return ("error", None, None)


async def _finish(db: AsyncDatabase, room_id: ObjectId, build_id: ObjectId, profile: Profile | None,
                  unmatched: list[str]) -> None:
    """결과를 저장한다. 그 사이 다시 내거나 재생성을 요청해 build_id가 바뀌었으면 아무것도 하지 않는다."""

    async def _txn(session: AsyncClientSession) -> None:
        status = "failed" if profile is None else "built"
        res = await db[ROOMS].update_one(
            {"_id": room_id, "status": "building", "build_id": build_id},
            {"$set": {"status": status}, "$inc": {"rev": 1}},
            session=session,
        )
        if res.matched_count != 1:
            return
        await db[PERSONAS].delete_many({"room_id": room_id}, session=session)
        if profile is not None:
            await db[PERSONAS].insert_one({
                "_id": ObjectId(),
                "room_id": room_id,
                "profile": json.loads(profile.model_dump_json()),
                "unmatched_evidence": unmatched,
                "built_at": datetime.now(UTC),
            }, session=session)

    await run_transaction(db, _txn)


async def run_build(db: AsyncDatabase, llm: LLMClient, room_id: ObjectId, build_id: ObjectId) -> None:
    """방의 인격을 만든다. 성공하면 built, 실패하면 failed. 예외를 밖으로 내보내지 않는다."""
    try:
        try:
            loaded = await _load_prompt_input(db, room_id, build_id)
            if loaded is None:
                return
            kind, prompt, contents = loaded
            if kind == "error":
                await _finish(db, room_id, build_id, None, [])
                return
            # LLM 호출은 스레드풀에서, 세션·트랜잭션 없이 한다
            profile = await run_in_threadpool(request_profile, prompt, llm)
            if kind == "survey":
                profile, unmatched = neutralize_survey_profile(profile), []
            else:
                unmatched = find_missing_evidence(profile, contents)
            await _finish(db, room_id, build_id, profile, unmatched)
        except (ProfileBuildError, LLMError) as e:
            logger.warning("인격 생성 실패: room_id=%s (%s)", room_id, type(e).__name__)
            await _finish(db, room_id, build_id, None, [])
        except Exception as e:
            # 예외 내용에 프롬프트·응답이 담길 수 있으므로 종류만 남긴다
            logger.error("인격 생성 중 예기치 않은 오류: room_id=%s (%s)", room_id, type(e).__name__)
            await _finish(db, room_id, build_id, None, [])
    except Exception as e:  # 실패 저장마저 실패한 경우(DB 끊김 등)
        logger.error("인격 생성 결과를 저장하지 못했습니다: room_id=%s (%s)", room_id, type(e).__name__)
