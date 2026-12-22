"""AC-003(404 공통 에러), AC-004(422 공통 에러), AC-005(Bearer 헤더 검사).

2단계(F-002) 갱신: 인증이 실제 JWT 검증으로 바뀌었다.
- auth_headers는 이제 고정 사용자의 실제 토큰이다 (conftest).
- 형식만 맞는 'Bearer test-token'도 이제는 401이어야 하므로 거부 목록에 추가했다.
- 실제 데이터가 필요한 경로(rooms/{id}, survey 등)는 설문을 먼저 내서 방을 만든 뒤 호출한다.
- refresh는 실제 refresh 토큰으로, signup은 고정 사용자와 다른 이메일로 호출한다.
"""

import pytest

VALID_DIARY = {
    "content": "오늘은 아침 일찍 일어나 산책을 했다.",
    "emotion": "기쁨",
    "emotion_reason": "날씨",
    "source": "text",
    "media_ids": [],
}


# AC-003: 없는 경로는 404 + {"error": {"code": "NOT_FOUND", "message": 한국어}}
def test_ac_003_unknown_path_returns_not_found(make_client, check_error):
    client = make_client()
    res = client.get("/api/v1/없는경로")
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")


# AC-003: 인증 헤더가 있어도 없는 경로는 NOT_FOUND다
def test_ac_003_unknown_path_with_auth_header(make_client, auth_headers, check_error):
    client = make_client()
    res = client.get("/api/v1/no-such-path/123", headers=auth_headers)
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")


# AC-003: /api/v1 밖의 없는 경로도 같은 형식이다
def test_ac_003_unknown_root_path(make_client, check_error):
    client = make_client()
    res = client.post("/nothing-here", json={})
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")


# AC-004: 잘못된 날짜 경로 변수는 422 VALIDATION_ERROR
def test_ac_004_invalid_date_path(make_client, auth_headers, check_error):
    client = make_client()
    res = client.put("/api/v1/diaries/2026-13-40", json=VALID_DIARY, headers=auth_headers)
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")


# AC-004: 날짜 형식이 아닌 문자열도 422
@pytest.mark.parametrize("bad_date", ["2026/01/01", "2026-1-1", "yesterday", "2026-02-30"])
def test_ac_004_malformed_date_get(make_client, auth_headers, check_error, bad_date):
    client = make_client()
    res = client.get(f"/api/v1/diaries/{bad_date}", headers=auth_headers)
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")


# AC-004: 감정 목록에 없는 emotion은 422
def test_ac_004_unknown_emotion(make_client, auth_headers, check_error):
    client = make_client()
    body = dict(VALID_DIARY, emotion="행복")
    res = client.put("/api/v1/diaries/2026-01-15", json=body, headers=auth_headers)
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")


# AC-004: 대화 기분(mood)도 감정 목록 밖이면 422
def test_ac_004_unknown_chat_mood(make_client, auth_headers, make_survey_room, check_error):
    client = make_client()
    # F-003: ID 오류(404)와 본문 오류(422)가 섞이지 않게 실제로 있는 본인 방 ID로 호출한다
    room_id = make_survey_room(client, auth_headers)
    res = client.post(
        f"/api/v1/rooms/{room_id}/chat", json={"message": "안녕", "mood": "신남"}, headers=auth_headers
    )
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")


# AC-004: 빈 일기 내용(content 1자 이상 필요)은 422
def test_ac_004_empty_content(make_client, auth_headers, check_error):
    client = make_client()
    body = dict(VALID_DIARY, content="")
    res = client.put("/api/v1/diaries/2026-01-15", json=body, headers=auth_headers)
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")


# AC-004: ObjectId 형식이 아닌 방 id 경로 변수는 없는 ID와 같은 404 NOT_FOUND (F-003에서 422 → 404로 바뀐 계약)
def test_ac_004_non_integer_id(make_client, auth_headers, check_error):
    client = make_client()
    res = client.get("/api/v1/rooms/abc", headers=auth_headers)
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")


# AC-004: 에러 메시지에 요청 본문(일기 내용)을 그대로 넣지 않는다
def test_ac_004_error_does_not_echo_content(make_client, auth_headers, check_error):
    client = make_client()
    secret = "아무에게도말하지않은비밀내용"
    body = dict(VALID_DIARY, content=secret, emotion="행복")
    res = client.put("/api/v1/diaries/2026-01-15", json=body, headers=auth_headers)
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")
    assert secret not in res.text


# 인증이 필요한 경로 예시 (메서드, 경로, JSON 본문)
# 2단계: {room_id}는 거부 테스트에서는 1, 통과 테스트에서는 실제로 만든 설문 방 id로 채운다
PROTECTED = [
    ("GET", "/api/v1/rooms", None),
    ("GET", "/api/v1/rooms/{room_id}", None),
    ("POST", "/api/v1/rooms/{room_id}/chat", {"message": "안녕", "mood": "평온"}),
    ("PUT", "/api/v1/diaries/2026-01-15", VALID_DIARY),
    ("GET", "/api/v1/diaries/2026-01-15", None),
    ("DELETE", "/api/v1/users/me", None),
    ("POST", "/api/v1/auth/logout", {"refresh_token": "r"}),
    ("GET", "/api/v1/survey", None),
    ("GET", "/api/v1/couple", None),
    ("GET", "/api/v1/shares/inbox", None),
]

BAD_HEADERS = [
    pytest.param({}, id="no-header"),
    pytest.param({"Authorization": "Basic dXNlcjpwYXNz"}, id="basic"),
    pytest.param({"Authorization": "Bearer "}, id="bearer-empty"),
    pytest.param({"Authorization": "Bearer"}, id="bearer-only"),
    pytest.param({"Authorization": "test-token"}, id="no-scheme"),
    # 2단계: 형식은 맞지만 실제로 발급된 토큰이 아니면 거부한다 (1단계에서는 통과하던 값)
    pytest.param({"Authorization": "Bearer test-token"}, id="bearer-not-issued"),
]


# AC-005: Bearer 헤더가 없거나 형식이 틀리면 401 UNAUTHORIZED
@pytest.mark.parametrize("headers", BAD_HEADERS)
@pytest.mark.parametrize("method,path,body", PROTECTED, ids=[f"{m} {p}" for m, p, _ in PROTECTED])
def test_ac_005_protected_requires_bearer(make_client, check_error, method, path, body, headers):
    client = make_client()
    res = client.request(method, path.format(room_id=1), json=body, headers=headers)
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")


# AC-005: 올바른 Bearer 헤더면 같은 경로가 401이 아니다
@pytest.mark.parametrize("method,path,body", PROTECTED, ids=[f"{m} {p}" for m, p, _ in PROTECTED])
def test_ac_005_protected_accepts_bearer(make_client, auth_headers, make_survey_room, method, path, body):
    client = make_client()
    # 2단계: 방·설문 경로는 실제 데이터를 읽으므로 설문을 먼저 내서 방을 만든다 (없으면 404가 정상)
    room_id = make_survey_room(client, auth_headers)
    res = client.request(method, path.format(room_id=room_id), json=body, headers=auth_headers)
    assert res.status_code in (200, 201, 202, 204), res.text


# 헤더 없이 성공해야 하는 경로 (메서드, 경로, JSON 본문, 기대 상태)
# 2단계: signup은 고정 사용자(a@example.com)와 다른 이메일, login은 고정 사용자,
#        refresh는 로그인해서 받은 실제 refresh 토큰을 쓴다 ("REAL_REFRESH_TOKEN"이면 테스트 안에서 만든다)
PUBLIC = [
    ("POST", "/api/v1/auth/signup", {"email": "new@example.com", "password": "password123", "nickname": "하루"}, 201),
    ("POST", "/api/v1/auth/login", {"email": "a@example.com", "password": "password123"}, 200),
    ("POST", "/api/v1/auth/refresh", "REAL_REFRESH_TOKEN", 200),
    ("GET", "/api/v1/meta", None, 200),
    ("GET", "/health", None, 200),
]


# AC-005: signup/login/refresh/meta/health는 헤더 없이도 성공한다
@pytest.mark.parametrize("method,path,body,status", PUBLIC, ids=[f"{m} {p}" for m, p, _, _ in PUBLIC])
def test_ac_005_public_paths_without_header(make_client, login_tokens, method, path, body, status):
    client = make_client()
    if body == "REAL_REFRESH_TOKEN":
        body = {"refresh_token": login_tokens(client)["refresh_token"]}
    res = client.request(method, path, json=body)
    assert res.status_code == status, res.text
