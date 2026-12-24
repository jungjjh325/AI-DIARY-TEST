"""대화 프롬프트 조립·응답 파싱 (순수 코드).

응답 형식 지시 문구는 core/prompts/chat_output_instruction.txt(AI 담당)에 있고 코드에는 없다.
"""
import json

from app.core.profile import Profile
from app.core.templates import load_prompt, render_template

MAX_TURNS = 10  # 최근 10턴(사용자+답변 한 쌍 = 1턴)만 LLM에 보낸다
DIARY_SECTION_TITLE = "[근거로 고를 수 있는 일기]"


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def build_system_prompt(
    profile: Profile, start: str, end: str, mood: str, today: str, diaries: list[tuple[str, str]]
) -> str:
    """채운 chat_prompt.txt + 응답 형식 지시 + 근거로 고를 수 있는 일기 목록."""
    data = profile.model_dump()
    base = render_template(
        load_prompt("chat_prompt.txt"),
        {
            "시작날짜": start,
            "끝날짜": end,
            "현재날짜": today,
            "프로필_기본_성향": _dump(data["기본_성향"]),
            "프로필_감정_패턴": _dump(data["감정_패턴"]),
            "프로필_사건_기록": _dump(data["사건_기록"]),
            "프로필_반복되는_고민_바람": _dump(data["반복되는_고민_바람"]),
            "프로필_이_시기에_모르는_것": _dump(data["이_시기에_모르는_것"]),
            "선택한_감정": mood,
        },
    )
    instruction = load_prompt("chat_output_instruction.txt").strip()
    ordered = sorted(diaries, key=lambda d: d[0])
    diary_text = "\n\n".join(f"[{d}]\n{content}" for d, content in ordered) if ordered else "(없음)"
    return f"{base.rstrip()}\n\n{instruction}\n\n{DIARY_SECTION_TITLE}\n{diary_text}"


def parse_reply(raw: str, allowed_dates: set[str]) -> tuple[str, list[str]]:
    """LLM 응답에서 (reply, 근거 날짜)를 꺼낸다.

    JSON이 아니거나 reply가 문자열이 아니면 응답 전체를 reply로, 근거는 빈 목록으로 한다.
    근거 날짜는 방에 있는 날짜만 순서를 지켜 중복 없이 남긴다.
    """
    text = (raw or "").strip()
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text, []
    if not isinstance(data, dict) or not isinstance(data.get("reply"), str):
        return text, []
    dates = data.get("evidence_dates")
    kept: list[str] = []
    if isinstance(dates, list):
        for d in dates:
            if isinstance(d, str) and d in allowed_dates and d not in kept:
                kept.append(d)
    return data["reply"].strip(), kept
