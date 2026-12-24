"""1단계 목(mock) 응답 도우미와 예시 데이터.

목 라우트는 응답에 `X-Mock: true` 헤더를 붙인다. 실제 구현으로 바꾸면 이 의존성을 뺀다.
예시 값은 schemas의 모델로 만들어 최종 응답과 모양이 같다.
"""
from datetime import UTC, date, datetime, timedelta

from fastapi import Response

from app import schemas as s

MOCK_HEADER = "X-Mock"

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def mock_id(n: int) -> str:
    """사용자·방·메시지 ID 예시 (실제 API와 같은 24자 hex 문자열)."""
    return f"{n:024x}"


def mark_mock(response: Response) -> None:
    """라우터 의존성: 정상 응답에 X-Mock 헤더를 붙인다 (에러 응답에는 붙지 않는다)."""
    response.headers[MOCK_HEADER] = "true"


def user() -> s.User:
    return s.User(id=mock_id(1), email="user@example.com", nickname="하루", created_at=NOW)


def media(media_id: int = 1, kind: str = "photo") -> s.MediaOut:
    mime = "image/png" if kind == "photo" else "audio/webm"
    return s.MediaOut(id=media_id, kind=kind, mime=mime, size_bytes=68,
                      url=f"/api/v1/media/{media_id}", created_at=NOW)


SAMPLE_CONTENT = (
    "오늘은 아침 일찍 일어나서 동네를 한 바퀴 산책했다. 바람이 차가웠지만 하늘이 맑아서 기분이 좋았다. "
    "돌아오는 길에 빵집에 들러 소금빵을 샀는데 아직 따뜻했다. 오후에는 밀린 과제를 하느라 바빴지만 "
    "저녁에 친구랑 통화하면서 웃었더니 피곤이 조금 풀렸다."
)


def diary(day: date = date(2026, 1, 15), content: str = SAMPLE_CONTENT, emotion: str = "기쁨",
          emotion_reason: str | None = "날씨", source: str = "text", min_chars: int = 100) -> s.DiaryOut:
    return s.DiaryOut(
        date=day, content=content, emotion=emotion, emotion_reason=emotion_reason, source=source,
        media=[media()], char_count=len(content), is_valid=len(content) >= min_chars, shared=False,
        created_at=NOW, updated_at=NOW,
    )


def couple() -> s.CoupleOut:
    return s.CoupleOut(status="active", partner=s.Partner(nickname="별"), since=NOW)


def share(owner_nickname: str = "별", day: date = date(2026, 1, 15)) -> s.ShareOut:
    return s.ShareOut(id=1, diary_date=day, owner=s.Partner(nickname=owner_nickname), content=SAMPLE_CONTENT,
                      media=[media()], shared_at=NOW, expires_at=NOW + timedelta(hours=24))


# 1x1 투명 PNG
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f"
    b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)
