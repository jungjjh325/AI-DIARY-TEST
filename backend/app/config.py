"""환경변수 → 설정.

비밀값(API 키, JWT 비밀값)은 환경변수로만 받고 코드에 기본값을 두지 않는다.
"""
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.errors import AppError

# 실행 위치와 상관없이 backend/.env만 읽는다
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    # MongoDB (트랜잭션을 쓰므로 replica set 필요). 기본값은 로컬 docker compose의 rs0
    # 운영(Atlas): mongodb+srv://user:pass@cluster.example.mongodb.net/
    MONGODB_URI: str = "mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true"
    MONGODB_DB: str = "timeroom"
    # 서버 선택·연결 타임아웃(ms). DB가 닿지 않을 때 /health가 이 시간 뒤 503을 준다
    MONGODB_TIMEOUT_MS: int = 2000

    # 방 생성 규칙 (지시서 §1 기본값)
    ROOM_SIZE: int = 30  # 2026-11-28 결정: 데이터를 충분히 모으려고 10 → 30
    MIN_CHARS_PER_DIARY: int = 100
    MIN_TOTAL_CHARS: int = 0
    AUTO_BUILD: bool = True
    # 인격 생성이 이 시간(초) 안에 안 끝나면(서버 재시작 등) 방을 failed로 바꿔 다시 만들 수 있게 한다
    BUILD_TIMEOUT_SECONDS: int = Field(default=300, gt=0)

    # 비밀값·모델명: 기본값 없음
    OPENAI_API_KEY: str | None = None
    OPENAI_MODEL: str | None = None
    JWT_SECRET: str | None = None

    # 토큰 유효 시간
    ACCESS_TOKEN_MINUTES: int = 30
    REFRESH_TOKEN_DAYS: int = 14

    # 이메일 인증. true면 인증번호 없이는 이메일 가입을 받지 않는다
    EMAIL_VERIFICATION_REQUIRED: bool = False
    EMAIL_DAILY_LIMIT: int = 200  # 서버 전체의 하루 발송 상한
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 465
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None

    # 카카오 로그인. 세 값이 모두 있어야 동작한다. 허용 주소는 쉼표로 구분하고 첫 번째를 기본으로 쓴다
    KAKAO_REST_API_KEY: str | None = None
    KAKAO_CLIENT_SECRET: str | None = None
    KAKAO_REDIRECT_URIS: Annotated[list[str], NoDecode] = []
    # 개발용: 주면 /auth/kakao/callback을 열어 이 프론트 주소로 넘긴다. 운영에서는 비워 둔다
    KAKAO_DEV_FRONT_URL: str | None = None

    # LLM 제공자: openai | fake (fake는 키 없이 정해진 답을 준다. 프론트 개발용)
    LLM_PROVIDER: str = "openai"

    # 프론트 개발 서버 등 허용 출처. 환경변수는 쉼표 구분 문자열 ("http://a,http://b")
    CORS_ORIGINS: Annotated[list[str], NoDecode] = []

    @field_validator("CORS_ORIGINS", "KAKAO_REDIRECT_URIS", mode="before")
    @classmethod
    def _split_origins(cls, value):
        if isinstance(value, str):
            return [o.strip() for o in value.split(",") if o.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


def jwt_secret(settings: Settings) -> str:
    """토큰 서명과 인증번호 해시에 쓰는 비밀값. 없으면 요청을 500으로 끝낸다."""
    if not settings.JWT_SECRET:
        raise AppError(500, "SERVER_MISCONFIGURED", "서버 설정(JWT_SECRET)이 없습니다. 관리자에게 알려 주세요.")
    return settings.JWT_SECRET
