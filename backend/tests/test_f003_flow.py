"""F-003 전체 흐름: 가입 → 설문 → 대화(AC-017)와 실제/목 경로의 X-Mock 구분, F-002 흐름 동작(AC-016)."""

import pytest

PREFIX = "/api/v1"
PASSWORD = "password123"


# ---------------------------------------------------------------------------
# 공용 도우미 (잠긴 명세 안에 두려고 파일마다 둔다)
# ---------------------------------------------------------------------------

def oid(value):
    from bson import ObjectId

    return ObjectId(value)


def new_oid_hex():
    from bson import ObjectId

    return str(ObjectId())


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def signup(client, email="me@example.com", password=PASSWORD, nickname="하루"):
    res = client.post(f"{PREFIX}/auth/signup", json={"email": email, "password": password, "nickname": nickname})
    assert res.status_code == 201, res.text
    return res.json()


def make_answers(client, tag="A"):
    """/meta의 모든 문항에 답한다. 선택형은 선택지 안의 값."""
    res = client.get(f"{PREFIX}/meta")
    assert res.status_code == 200, res.text
    answers = {}
    for i, q in enumerate(res.json()["survey_questions"]):
        if q["kind"] == "choice":
            answers[q["id"]] = q["choices"][0]
        else:
            answers[q["id"]] = f"{tag}-답변{i}: 요즘은 산책하고 빵 사 먹는 게 낙이야"
    return answers


def submit_survey(client, headers, answers):
    res = client.put(f"{PREFIX}/survey", json={"answers": answers}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["room_id"]


MOCK_HEADER = "X-Mock"

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f"
    b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)
DIARY_BODY = {"content": "오늘은 아침 일찍 일어나 산책을 했다.", "emotion": "기쁨", "emotion_reason": "날씨",
              "source": "text", "media_ids": []}

# 목으로 남은 경로 (일기·미디어·커플·공유): (메서드, 경로, 요청 인자, 기대 상태)
MOCK_CASES = [
    ("PUT", "/diaries/2026-01-15", {"json": DIARY_BODY}, 200),
    ("GET", "/diaries", {}, 200),
    ("GET", "/diaries/2026-01-15", {}, 200),
    ("POST", "/media", {"files": {"file": ("a.png", PNG_BYTES, "image/png")}, "data": {"kind": "photo"}}, 201),
    ("GET", "/media/1", {}, 200),
    ("POST", "/media/1/transcribe", {}, 200),
    ("POST", "/couple/invites", {}, 201),
    ("GET", "/couple", {}, 200),
    ("PUT", "/diaries/2026-01-15/share", {"json": {"media_ids": []}}, 200),
    ("GET", "/shares/inbox", {}, 200),
    ("GET", "/shares/mine", {}, 200),
]


def assert_real(res, expected_status):
    """실제 구현 경로: 기대 상태이고 X-Mock 헤더가 없다."""
    assert res.status_code == expected_status, res.text
    assert MOCK_HEADER not in res.headers, f"실제 구현 경로에 X-Mock이 붙음: {res.request.method} {res.request.url}"


# ---------------------------------------------------------------------------
# AC-017
# ---------------------------------------------------------------------------

# AC-017: 가입 → /meta → 설문 → 방 상태 → 대화 2번 → 기록 조회가 모두 성공하고 방은 built, 기록 4개, X-Mock 없음
def test_ac_017_signup_survey_chat_flow(make_env, mongo_db):
    env = make_env()  # 가짜 LLM 기본 응답만 쓴다
    c = env.client

    res = c.post(f"{PREFIX}/auth/signup", json={"email": "flow@example.com", "password": PASSWORD, "nickname": "하루"})
    assert_real(res, 201)
    headers = bearer(res.json()["access_token"])

    res = c.get(f"{PREFIX}/meta")
    assert_real(res, 200)
    answers = {}
    for i, q in enumerate(res.json()["survey_questions"]):
        answers[q["id"]] = q["choices"][0] if q["kind"] == "choice" else f"흐름 테스트 답 {i}"

    res = c.put(f"{PREFIX}/survey", json={"answers": answers}, headers=headers)
    assert_real(res, 200)
    room_id = res.json()["room_id"]

    res = c.get(f"{PREFIX}/rooms/{room_id}", headers=headers)
    assert_real(res, 200)
    assert res.json()["kind"] == "survey"
    assert res.json()["status"] == "built"

    for text in ("안녕, 과거의 나", "요즘 뭐가 제일 재밌어?"):
        res = c.post(f"{PREFIX}/rooms/{room_id}/chat", json={"message": text, "mood": "평온"}, headers=headers)
        assert_real(res, 200)
        body = res.json()
        assert isinstance(body["reply"], str) and body["reply"].strip()
        assert body["evidence"] == []

    res = c.get(f"{PREFIX}/rooms/{room_id}/chat", headers=headers)
    assert_real(res, 200)
    history = res.json()
    assert len(history) == 4
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]
    assert [history[0]["content"], history[2]["content"]] == ["안녕, 과거의 나", "요즘 뭐가 제일 재밌어?"]
    assert mongo_db()["chat_messages"].count_documents({"room_id": oid(room_id)}) == 4


# AC-017: 목으로 남은 경로(일기·미디어·커플·공유)는 유효한 토큰으로 호출하면 X-Mock: true
@pytest.mark.parametrize("method,path,kwargs,status", MOCK_CASES, ids=[f"{m} {p}" for m, p, _, _ in MOCK_CASES])
def test_ac_017_mock_paths_with_valid_token(make_env, method, path, kwargs, status):
    env = make_env()
    headers = bearer(signup(env.client)["access_token"])
    res = env.client.request(method, PREFIX + path, headers=headers, **kwargs)
    assert res.status_code == status, res.text
    assert res.headers.get(MOCK_HEADER) == "true"


# AC-017 (실패 경로): 목 경로도 토큰이 없으면 401 UNAUTHORIZED이고 X-Mock이 없다 (가입한 사용자가 있어도)
@pytest.mark.parametrize("method,path,kwargs,status", MOCK_CASES, ids=[f"{m} {p}" for m, p, _, _ in MOCK_CASES])
def test_ac_017_mock_paths_without_token(make_env, check_error, method, path, kwargs, status):
    env = make_env()
    headers = bearer(signup(env.client)["access_token"])
    assert env.client.get(f"{PREFIX}/rooms", headers=headers).status_code == 200  # 토큰이 있으면 통과하는 앱
    res = env.client.request(method, PREFIX + path, **kwargs)
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")
    assert MOCK_HEADER not in res.headers


# ---------------------------------------------------------------------------
# AC-016: F-002 흐름(실제/목 경로 구분, 토큰 검증) 동작이 MongoDB에서 그대로 통과한다
# ---------------------------------------------------------------------------

# AC-016: 실제 구현 경로(auth·users·survey·rooms)에는 X-Mock이 없다 (에러 응답 포함)
def test_ac_016_real_paths_have_no_mock_header(make_env):
    env = make_env()
    c = env.client
    tokens = signup(env.client, email="real@example.com")
    headers = bearer(tokens["access_token"])

    res = c.post(f"{PREFIX}/auth/login", json={"email": "real@example.com", "password": PASSWORD})
    assert_real(res, 200)
    res = c.post(f"{PREFIX}/auth/refresh", json={"refresh_token": res.json()["refresh_token"]})
    assert_real(res, 200)
    assert_real(c.get(f"{PREFIX}/rooms", headers=headers), 200)
    assert_real(c.get(f"{PREFIX}/survey", headers=headers), 404)

    room_id = submit_survey(c, headers, make_answers(c))
    assert_real(c.get(f"{PREFIX}/survey", headers=headers), 200)
    assert_real(c.get(f"{PREFIX}/rooms", headers=headers), 200)
    assert_real(c.get(f"{PREFIX}/rooms/not-an-id", headers=headers), 404)
    assert_real(c.post(f"{PREFIX}/rooms/{room_id}/build", headers=headers), 409)  # built → ROOM_NOT_BUILDABLE
    assert_real(c.delete(f"{PREFIX}/rooms/{room_id}/chat", headers=headers), 204)
    assert_real(c.post(f"{PREFIX}/auth/logout", json={"refresh_token": tokens["refresh_token"]}, headers=headers), 204)
    assert_real(c.delete(f"{PREFIX}/users/me", headers=headers), 204)


# AC-016 (실패 경로): 목 경로도 실제 로그인 토큰을 요구한다 — 발급하지 않은 Bearer 값은 401 UNAUTHORIZED
@pytest.mark.parametrize("method,path,kwargs,status", MOCK_CASES, ids=[f"{m} {p}" for m, p, _, _ in MOCK_CASES])
def test_ac_016_mock_paths_reject_fake_token(make_env, check_error, method, path, kwargs, status):
    env = make_env()
    headers = bearer(signup(env.client)["access_token"])
    assert env.client.get(f"{PREFIX}/rooms", headers=headers).status_code == 200  # 진짜 토큰은 통과하는 앱
    res = env.client.request(method, PREFIX + path, headers=bearer("test-token"), **kwargs)
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")
    assert MOCK_HEADER not in res.headers


# AC-016 (실패 경로): 목 경로에서도 만료된 access 토큰은 401 TOKEN_EXPIRED
def test_ac_016_mock_path_rejects_expired_token(make_env, check_error):
    env = make_env()
    headers = bearer(signup(env.client)["access_token"])
    assert env.client.get(f"{PREFIX}/diaries", headers=headers).status_code == 200
    env.clock.advance(minutes=31)
    res = env.client.get(f"{PREFIX}/diaries", headers=headers)
    assert res.status_code == 401
    check_error(res.json(), "TOKEN_EXPIRED")
