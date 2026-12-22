"""AC-011: CORS 허용 출처가 환경변수를 따른다."""

import pytest

ALLOWED = "http://localhost:5173"
EVIL = "http://evil.example"


def _preflight(client, origin, path="/api/v1/rooms"):
    return client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization",
        },
    )


@pytest.fixture
def env_client(monkeypatch, make_client, make_settings, test_db_name):
    """CORS_ORIGINS 환경변수로 만든 Settings로 앱을 만드는 팩토리 (.env는 읽지 않음).

    F-003: DB는 테스트 MongoDB의 임시 DB(test_db_name)를 쓴다 (기본 DB timeroom을 쓰면 격리가 깨진다).
    """

    def _make(cors_env):
        from app.config import Settings

        monkeypatch.setenv("CORS_ORIGINS", cors_env)
        base = make_settings()  # 테스트 MongoDB 연결 확인과 URI
        settings = Settings(_env_file=None, MONGODB_URI=base.MONGODB_URI, MONGODB_DB=test_db_name)
        return make_client(settings)

    return _make


# AC-011: CORS_ORIGINS=http://localhost:5173 앱은 그 출처의 사전 요청에 허용 헤더를 붙인다
def test_ac_011_allowed_origin_preflight(env_client):
    client = env_client(ALLOWED)
    res = _preflight(client, ALLOWED)
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == ALLOWED


# AC-011 (실패 경로): 허용 목록에 없는 출처에는 허용 헤더를 붙이지 않는다
def test_ac_011_disallowed_origin_preflight(env_client):
    client = env_client(ALLOWED)
    res = _preflight(client, EVIL)
    assert res.headers.get("access-control-allow-origin") is None
    # 허용 출처 요청과 대비: 같은 앱이 허용 출처에는 헤더를 붙여야 한다
    ok = _preflight(client, ALLOWED)
    assert ok.headers.get("access-control-allow-origin") == ALLOWED


# AC-011: 환경변수는 쉼표로 여러 출처를 받는다
def test_ac_011_comma_separated_origins(env_client):
    client = env_client("http://localhost:5173,http://localhost:3000")
    assert _preflight(client, "http://localhost:5173").headers.get(
        "access-control-allow-origin"
    ) == "http://localhost:5173"
    assert _preflight(client, "http://localhost:3000").headers.get(
        "access-control-allow-origin"
    ) == "http://localhost:3000"
    assert _preflight(client, EVIL).headers.get("access-control-allow-origin") is None


# AC-011: Settings로 직접 준 CORS_ORIGINS 목록도 따른다
def test_ac_011_settings_list(make_client):
    client = make_client(CORS_ORIGINS=[ALLOWED])
    assert _preflight(client, ALLOWED).headers.get("access-control-allow-origin") == ALLOWED
    assert _preflight(client, EVIL).headers.get("access-control-allow-origin") is None


# AC-011 (실패 경로): CORS_ORIGINS가 비어 있으면 어떤 출처도 허용하지 않는다
def test_ac_011_empty_origins_allows_none(make_client):
    client = make_client(CORS_ORIGINS=[])
    assert _preflight(client, ALLOWED).headers.get("access-control-allow-origin") is None
    # 앱 자체는 정상 동작해야 한다 (CORS 미설정이 앱을 깨뜨리지 않음)
    assert client.get("/health").status_code == 200


# AC-011: 허용 출처의 실제 요청 응답에도 허용 헤더가 붙는다
def test_ac_011_simple_request_header(env_client):
    client = env_client(ALLOWED)
    res = client.get("/api/v1/meta", headers={"Origin": ALLOWED})
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == ALLOWED
