"""요청·응답 모델. OpenAPI(/docs)로 노출되며 프론트와의 계약이다.

목 응답과 실제 구현이 같은 모델을 쓴다. 필드를 바꿀 때는 프론트와 먼저 맞춘다.
"""
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"

Emotion = Literal["기쁨", "슬픔", "화남", "불안", "평온"]
DiarySource = Literal["text", "voice"]
MediaKind = Literal["photo", "audio"]
RoomKind = Literal["survey", "diary"]
RoomStatus = Literal["collecting", "ready", "building", "built", "failed"]
ChatRole = Literal["user", "assistant"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ----- 인증 -----

class SignupIn(_Model):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    nickname: str = Field(min_length=1, max_length=30)
    code: str | None = Field(default=None, pattern=r"^[0-9]{6}$", description="메일로 받은 인증번호 6자리")


class EmailCodeIn(_Model):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=255)


class EmailCodeOut(_Model):
    expires_in: int = Field(description="인증번호 유효 시간(초)")
    resend_after: int = Field(description="다시 보낼 수 있을 때까지(초)")


class LoginIn(_Model):
    email: str = Field(max_length=255)
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(_Model):
    refresh_token: str = Field(min_length=1)


class User(_Model):
    id: str = Field(description="사용자 ID (24자 hex 문자열)")
    email: str | None = Field(description="카카오로 가입한 사용자는 null")
    nickname: str
    created_at: datetime


class TokenPair(_Model):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    user: User


class KakaoStartOut(_Model):
    authorize_url: str = Field(description="여기에 &state=무작위값을 붙여 이동한다")
    redirect_uri: str


class KakaoLoginIn(_Model):
    code: str = Field(min_length=1, max_length=2000)
    redirect_uri: str = Field(min_length=1, max_length=2000)


class KakaoSignupRequired(_Model):
    signup_required: Literal[True] = True
    signup_token: str = Field(description="10분 동안 /auth/kakao/signup에만 쓰는 임시표")
    nickname: str | None = Field(description="카카오 닉네임. 동의하지 않았으면 null")


class KakaoSignupIn(_Model):
    signup_token: str = Field(min_length=1, max_length=2000)
    nickname: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]


# ----- 메타 -----

class SurveyQuestion(_Model):
    id: str
    text: str
    kind: Literal["text", "choice"]
    choices: list[str] = []


class Meta(_Model):
    emotions: list[Emotion]
    emotion_reasons: list[str]
    survey_questions: list[SurveyQuestion]
    notices: list[str]
    provisional: bool = Field(description="감정 이유·설문 문항이 팀 확정 전 임시값이면 true")


# ----- 설문 -----

class SurveyIn(_Model):
    answers: dict[str, str | list[str]]


class SurveyOut(_Model):
    answers: dict[str, str | list[str]]
    created_at: datetime
    room_id: str = Field(description="설문으로 만든 임시 인격 방 ID (24자 hex 문자열)")


# ----- 미디어 -----

class MediaOut(_Model):
    id: int
    kind: MediaKind
    mime: str
    size_bytes: int
    url: str
    created_at: datetime


class TranscribeOut(_Model):
    text: str


# ----- 일기 -----

class DiaryIn(_Model):
    content: str = Field(min_length=1)
    emotion: Emotion
    emotion_reason: str | None = None
    source: DiarySource = "text"
    media_ids: list[int] = []


class DiaryOut(_Model):
    date: date
    content: str
    emotion: Emotion
    emotion_reason: str | None
    source: DiarySource
    media: list[MediaOut]
    char_count: int
    is_valid: bool = Field(description="MIN_CHARS_PER_DIARY 이상이라 방에 들어갈 수 있는 일기인지")
    shared: bool = Field(description="지금 24시간 공유 중인지")
    created_at: datetime
    updated_at: datetime


# ----- 방 -----

class Progress(_Model):
    count: int
    required: int


class RoomOut(_Model):
    id: str = Field(description="방 ID (24자 hex 문자열)")
    kind: RoomKind
    seq: int
    status: RoomStatus
    progress: Progress
    period_start: date | None
    period_end: date | None
    profile_summary: str | None = Field(description="생성된 인격의 짧은 소개. 생성 전이면 null")
    created_at: datetime


# ----- 대화 -----

class ChatIn(_Model):
    message: str = Field(min_length=1, max_length=2000)
    mood: Emotion


class Evidence(_Model):
    date: date
    snippet: str


class ChatReply(_Model):
    reply: str
    evidence: list[Evidence]


class ChatMessageOut(_Model):
    id: str = Field(description="메시지 ID (24자 hex 문자열)")
    role: ChatRole
    content: str
    mood: Emotion | None
    evidence: list[Evidence]
    created_at: datetime


# ----- 커플 -----

class InviteOut(_Model):
    code: str
    expires_at: datetime


class AcceptIn(_Model):
    code: str = Field(min_length=1)


class Partner(_Model):
    nickname: str


class CoupleOut(_Model):
    status: Literal["none", "active"]
    partner: Partner | None
    since: datetime | None


# ----- 공유 -----

class ShareIn(_Model):
    media_ids: list[int] = []


class ShareOut(_Model):
    id: int
    diary_date: date
    owner: Partner
    content: str
    media: list[MediaOut]
    shared_at: datetime
    expires_at: datetime
