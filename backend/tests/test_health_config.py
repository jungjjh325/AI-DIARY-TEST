"""AC-001(/health), AC-002(설정 기본값과 환경변수)."""

import pytest


# AC-001: 테스트 DB에 연결된 앱에서 /health는 200과 status/db ok를 돌려준다
def test_ac_001_health_ok(make_client):
    client = make_client()
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "db": "ok"}


# AC-001: /health는 인증 헤더 없이 루트 경로에 있고 /api/v1 아래에는 없다
def test_ac_001_health_is_root_path(make_client):
    client = make_client()
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/health").status_code == 404


# AC-001 (실패 경로): DB에 연결할 수 없으면 ok가 아니라 503 degraded/error를 돌려준다 (design.md)
def test_ac_001_health_db_unreachable(make_client):
    # F-003: 닫힌 포트의 MongoDB에는 연결할 수 없다 (짧은 타임아웃)
    client = make_client(MONGODB_URI="mongodb://127.0.0.1:1/?directConnection=true", MONGODB_TIMEOUT_MS=500)
    res = client.get("/health")
    assert res.status_code == 503
    assert res.json() == {"status": "degraded", "db": "error"}


# AC-002: 관련 환경변수가 없으면 기본값이 지시서 §1과 같다
def test_ac_002_settings_defaults():
    from app.config import Settings

    s = Settings(_env_file=None)
    assert s.ROOM_SIZE == 30  # 2026-11-28 사용자 결정으로 기본값 10 → 30
    assert s.MIN_CHARS_PER_DIARY == 100
    assert s.MIN_TOTAL_CHARS == 0
    assert s.AUTO_BUILD is True
    assert s.OPENAI_MODEL is None


# AC-002: 비밀값(API 키·JWT 비밀값)은 기본값이 없다
def test_ac_002_settings_secrets_have_no_default():
    from app.config import Settings

    s = Settings(_env_file=None)
    assert s.OPENAI_API_KEY is None
    assert s.JWT_SECRET is None


# AC-002: 환경변수 ROOM_SIZE=5를 주면 5가 된다
def test_ac_002_room_size_from_env(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("ROOM_SIZE", "5")
    s = Settings(_env_file=None)
    assert s.ROOM_SIZE == 5


# AC-002: 다른 기본값들도 환경변수로 바꿀 수 있다
def test_ac_002_other_values_from_env(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("MIN_CHARS_PER_DIARY", "50")
    monkeypatch.setenv("MIN_TOTAL_CHARS", "3000")
    monkeypatch.setenv("AUTO_BUILD", "false")
    monkeypatch.setenv("OPENAI_MODEL", "some-model")
    s = Settings(_env_file=None)
    assert s.MIN_CHARS_PER_DIARY == 50
    assert s.MIN_TOTAL_CHARS == 3000
    assert s.AUTO_BUILD is False
    assert s.OPENAI_MODEL == "some-model"


# AC-002 (실패 경로): 숫자가 아닌 ROOM_SIZE는 검증 오류다
def test_ac_002_invalid_room_size_rejected(monkeypatch):
    from pydantic import ValidationError

    from app.config import Settings

    monkeypatch.setenv("ROOM_SIZE", "열개")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


# AC-002: get_settings()는 같은 기본값을 가진 Settings를 돌려준다
def test_ac_002_get_settings_returns_settings():
    from app.config import Settings, get_settings

    if hasattr(get_settings, "cache_clear"):
        get_settings.cache_clear()
    s = get_settings()
    assert isinstance(s, Settings)
    assert s.ROOM_SIZE == 30  # 2026-11-28 사용자 결정으로 기본값 10 → 30
    if hasattr(get_settings, "cache_clear"):
        get_settings.cache_clear()
