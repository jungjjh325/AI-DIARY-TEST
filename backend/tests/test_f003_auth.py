"""F-003 인증·탈퇴: 사용자 ID(AC-006), refresh 해시·TTL 전 만료(AC-008), 교체·재사용·로그아웃(AC-009),
탈퇴(AC-010), 탈퇴 롤백(AC-011), 로그 비밀값(AC-020), F-002 가입·로그인·토큰·탈퇴 동작(AC-016).

앱은 conftest의 make_env(가짜 LLM·가변 시계·테스트 임시 DB)로 만든다.
DB 확인은 동기 pymongo 클라이언트(mongo_db)로 하고, 앱의 AsyncMongoClient는 직접 쓰지 않는다.
시계는 세션 시작 시각(FIXED_NOW)에서 시작하며, 만료 테스트는 앱 시계만 앞으로 돌린다.
"""

import hashlib
import logging
import re
import uuid
from datetime import timedelta

import pytest

PREFIX = "/api/v1"
PASSWORD = "password123"
OBJECT_ID_RE = re.compile(r"^[0-9a-f]{24}$")
HANGUL_RE = re.compile(r"[가-힣]")
USER_COLLECTIONS = ("users", "refresh_tokens", "surveys", "rooms", "personas", "chat_messages")


# ---------------------------------------------------------------------------
# 공용 도우미 (잠긴 명세 안에 두려고 파일마다 둔다)
# ---------------------------------------------------------------------------

def oid(value):
    from bson import ObjectId

    return ObjectId(value)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def signup(client, email="me@example.com", password=PASSWORD, nickname="하루"):
    res = client.post(f"{PREFIX}/auth/signup", json={"email": email, "password": password, "nickname": nickname})
    assert res.status_code == 201, res.text
    return res.json()


def login(client, email="me@example.com", password=PASSWORD):
    return client.post(f"{PREFIX}/auth/login", json={"email": email, "password": password})


def refresh(client, token):
    return client.post(f"{PREFIX}/auth/refresh", json={"refresh_token": token})


def logout(client, access, refresh_token):
    return client.post(f"{PREFIX}/auth/logout", json={"refresh_token": refresh_token}, headers=bearer(access))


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


def chat(client, headers, room_id, message, mood="평온"):
    return client.post(f"{PREFIX}/rooms/{room_id}/chat", json={"message": message, "mood": mood}, headers=headers)


def sha256_hex(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def assert_tokens(body, email, nickname):
    assert isinstance(body.get("access_token"), str) and body["access_token"]
    assert isinstance(body.get("refresh_token"), str) and body["refresh_token"]
    assert body["access_token"] != body["refresh_token"]
    user = body["user"]
    assert isinstance(user["id"], str) and OBJECT_ID_RE.match(user["id"]), user["id"]
    assert user["email"] == email
    assert user["nickname"] == nickname


def room_ids_of(db, user_id):
    """그 사용자의 방 ObjectId 목록 (탈퇴 전에 확보해 두고 종속 문서 검사에 쓴다)."""
    return [r["_id"] for r in db["rooms"].find({"user_id": oid(user_id)}, {"_id": 1})]


def user_counts(db, user_id, room_ids):
    """그 사용자의 컬렉션별 문서 수. personas·chat_messages는 미리 확보한 방 ID 목록으로 센다."""
    uid = oid(user_id)
    return {
        "users": db["users"].count_documents({"_id": uid}),
        "refresh_tokens": db["refresh_tokens"].count_documents({"user_id": uid}),
        "surveys": db["surveys"].count_documents({"user_id": uid}),
        "rooms": db["rooms"].count_documents({"user_id": uid}),
        "personas": db["personas"].count_documents({"room_id": {"$in": list(room_ids)}}),
        "chat_messages": db["chat_messages"].count_documents({"room_id": {"$in": list(room_ids)}}),
    }


class CollectionFault:
    """pymongo 비동기 컬렉션 메서드 수준에서, 지정한 컬렉션 이름의 지정한 연산만 실패시킨다.

    구현 구조(서비스 함수 이름 등)에 묶이지 않도록 AsyncCollection 메서드를 감싼다.
    armed가 참일 때만 실패하고, 호출된 (컬렉션, 메서드)를 calls에 기록한다.
    """

    def __init__(self, monkeypatch, collection, methods):
        from pymongo.asynchronous.collection import AsyncCollection
        from pymongo.errors import OperationFailure

        self.collection = collection
        self.armed = False
        self.calls = []
        for method in methods:
            original = getattr(AsyncCollection, method)

            def make(original, method):
                async def wrapper(coll, *args, **kwargs):
                    if self.armed and coll.name == self.collection:
                        self.calls.append((coll.name, method))
                        raise OperationFailure(f"테스트: {coll.name}.{method} 실패 주입")
                    return await original(coll, *args, **kwargs)

                return wrapper

            monkeypatch.setattr(AsyncCollection, method, make(original, method))


def user_with_chat(env, email, tag="A", turns=2):
    """가입 → 설문 → 설문 방에서 turns턴 대화. (가입 응답, 헤더, room_id)"""
    tokens = signup(env.client, email=email)
    headers = bearer(tokens["access_token"])
    room_id = submit_survey(env.client, headers, make_answers(env.client, tag))
    for i in range(turns):
        res = chat(env.client, headers, room_id, f"{tag} 질문 {i}")
        assert res.status_code == 200, res.text
    return tokens, headers, room_id


# ---------------------------------------------------------------------------
# AC-006
# ---------------------------------------------------------------------------

# AC-006: 가입 201·로그인 200의 user.id는 같은 24자 hex 문자열이고 users 문서 _id와 같다
def test_ac_006_user_id_is_object_id_string(make_env, mongo_db):
    env = make_env()
    password = "Pw-원문노출금지-6006"
    created = env.client.post(f"{PREFIX}/auth/signup",
                              json={"email": "id@example.com", "password": password, "nickname": "하루"})
    assert created.status_code == 201, created.text
    logged = login(env.client, "id@example.com", password)
    assert logged.status_code == 200, logged.text

    user_id = created.json()["user"]["id"]
    assert isinstance(user_id, str) and OBJECT_ID_RE.match(user_id), user_id
    assert logged.json()["user"]["id"] == user_id

    db = mongo_db()
    doc = db["users"].find_one({"email": "id@example.com"})
    assert doc is not None
    assert str(doc["_id"]) == user_id
    assert doc["password_hash"].startswith("$argon2")
    # 비밀번호 원문은 DB 어디에도 없다
    for name in db.list_collection_names():
        for stored in db[name].find():
            assert password not in repr(stored), f"{name} 컬렉션에 비밀번호 원문이 있음"


# AC-006: access 토큰의 sub도 같은 hex 문자열이다
def test_ac_006_access_token_subject_is_hex(make_env):
    import jwt

    env = make_env()
    body = signup(env.client, email="sub@example.com")
    payload = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert payload["sub"] == body["user"]["id"]
    assert OBJECT_ID_RE.match(payload["sub"])


# ---------------------------------------------------------------------------
# AC-008
# ---------------------------------------------------------------------------

# AC-008: 가입·로그인·교체에서 받은 refresh 토큰 모두 원문은 어느 문서에도 없고 token_hash(sha256 hex)만 있다
def test_ac_008_refresh_token_stored_as_hash(make_env, mongo_db):
    env = make_env()
    created = signup(env.client)
    logged = login(env.client).json()
    rotated = refresh(env.client, logged["refresh_token"])
    assert rotated.status_code == 200, rotated.text
    raws = [created["refresh_token"], logged["refresh_token"], rotated.json()["refresh_token"]]

    docs = list(mongo_db()["refresh_tokens"].find())
    assert len(docs) >= 3, "가입·로그인·교체에서 만든 refresh 토큰 문서가 없음"
    hashes = {d["token_hash"] for d in docs}
    for doc in docs:
        assert re.fullmatch(r"[0-9a-f]{64}", doc["token_hash"]), doc["token_hash"]
        for raw in raws:
            assert raw not in repr(doc), "refresh 토큰 원문이 문서에 저장됨"
    for raw in raws:
        assert sha256_hex(raw) in hashes


# AC-008: TTL이 아직 안 지운(서버 기준 미래) 문서도 앱 시계 기준으로 만료됐으면 refresh는 401 INVALID_REFRESH_TOKEN
def test_ac_008_expired_by_app_clock_rejected_before_ttl(make_env, mongo_db, check_error):
    env = make_env()
    start = env.clock()  # 세션 시작 시각(FIXED_NOW)
    body = signup(env.client)
    uid = oid(body["user"]["id"])
    tokens = mongo_db()["refresh_tokens"]

    expired_raw = f"expired-refresh-{uuid.uuid4().hex}"
    fresh_raw = f"fresh-refresh-{uuid.uuid4().hex}"
    # 서버 시각 기준으로는 둘 다 미래라 TTL이 지우지 않는다
    tokens.insert_one({"user_id": uid, "token_hash": sha256_hex(expired_raw),
                       "expires_at": start + timedelta(days=1), "revoked_at": None})
    tokens.insert_one({"user_id": uid, "token_hash": sha256_hex(fresh_raw),
                       "expires_at": start + timedelta(days=1, hours=1), "revoked_at": None})

    env.clock.set(start + timedelta(days=1, seconds=1))  # 앱 기준으로는 첫 문서가 1초 전에 만료됨
    assert tokens.count_documents({"token_hash": sha256_hex(expired_raw)}) == 1, "만료 문서가 이미 지워짐"

    res = refresh(env.client, expired_raw)
    assert res.status_code == 401, res.text
    check_error(res.json(), "INVALID_REFRESH_TOKEN")

    # 대조: 같은 방식으로 넣은, 앱 기준 아직 유효한 문서는 통과한다 (해시 방식이 맞는지 확인)
    ok = refresh(env.client, fresh_raw)
    assert ok.status_code == 200, ok.text


# ---------------------------------------------------------------------------
# AC-009
# ---------------------------------------------------------------------------

# AC-009: refresh 교체 200 → 같은 토큰 재사용 401 → 로그아웃 204 → 로그아웃한 토큰 401, 두 문서에 revoked_at이 있다
def test_ac_009_rotate_reuse_logout(make_env, mongo_db, check_error):
    env = make_env()
    signup(env.client, email="me@example.com", nickname="하루")
    old = login(env.client).json()

    first = refresh(env.client, old["refresh_token"])
    assert first.status_code == 200, first.text
    new = first.json()
    assert_tokens(new, "me@example.com", "하루")
    assert new["refresh_token"] != old["refresh_token"]

    second = refresh(env.client, old["refresh_token"])
    assert second.status_code == 401
    check_error(second.json(), "INVALID_REFRESH_TOKEN")

    out = logout(env.client, new["access_token"], new["refresh_token"])
    assert out.status_code == 204, out.text

    after = refresh(env.client, new["refresh_token"])
    assert after.status_code == 401
    check_error(after.json(), "INVALID_REFRESH_TOKEN")

    tokens = mongo_db()["refresh_tokens"]
    used = tokens.find_one({"token_hash": sha256_hex(old["refresh_token"])})
    logged_out = tokens.find_one({"token_hash": sha256_hex(new["refresh_token"])})
    assert used is not None and used["revoked_at"] is not None
    assert logged_out is not None and logged_out["revoked_at"] is not None


# AC-009 (실패 경로): 재사용 거부·로그아웃 뒤에도 그 사용자의 다른 세션 토큰은 그대로 쓸 수 있다
def test_ac_009_other_session_unaffected(make_env, mongo_db):
    env = make_env()
    signup(env.client)
    s1 = login(env.client).json()
    s2 = login(env.client).json()
    assert logout(env.client, s1["access_token"], s1["refresh_token"]).status_code == 204
    assert refresh(env.client, s1["refresh_token"]).status_code == 401
    assert refresh(env.client, s2["refresh_token"]).status_code == 200
    doc = mongo_db()["refresh_tokens"].find_one({"token_hash": sha256_hex(s2["refresh_token"])})
    assert doc is not None and doc["revoked_at"] is not None  # 쓴 토큰은 교체되며 폐기된다


# AC-009 (실패 경로): refresh 교체 중 새 토큰 저장이 실패하면 500이고, 기존 토큰은 폐기되지 않아 다시 쓸 수 있다
def test_ac_009_rotate_failure_keeps_old_token(monkeypatch, make_env, mongo_db, check_error):
    env = make_env(raise_server_exceptions=False)
    signup(env.client)
    old = login(env.client).json()
    fault = CollectionFault(monkeypatch, "refresh_tokens", ["insert_one", "insert_many", "bulk_write"])

    fault.armed = True
    res = refresh(env.client, old["refresh_token"])
    fault.armed = False
    assert fault.calls, "새 refresh 토큰 저장 단계까지 가지 않음"
    assert res.status_code == 500, res.text
    check_error(res.json(), "INTERNAL_ERROR")

    doc = mongo_db()["refresh_tokens"].find_one({"token_hash": sha256_hex(old["refresh_token"])})
    assert doc is not None
    assert doc["revoked_at"] is None, "실패한 교체가 기존 토큰을 폐기함"
    again = refresh(env.client, old["refresh_token"])
    assert again.status_code == 200, again.text


# ---------------------------------------------------------------------------
# AC-010
# ---------------------------------------------------------------------------

# AC-010: 탈퇴하면 204이고 A의 6개 컬렉션 문서가 0개(종속 문서는 탈퇴 전 방 ID로 확인), B는 그대로, A의 이전 토큰은 401
def test_ac_010_delete_me_removes_all_documents(make_env, mongo_db, check_error):
    env = make_env()
    a_tokens, a_headers, a_room = user_with_chat(env, "a-user@example.com", tag="A")
    b_tokens, b_headers, b_room = user_with_chat(env, "b-user@example.com", tag="B")
    login(env.client, "a-user@example.com")  # refresh 토큰 문서를 하나 더 만든다

    db = mongo_db()
    a_id, b_id = a_tokens["user"]["id"], b_tokens["user"]["id"]
    a_rooms = room_ids_of(db, a_id)
    b_rooms = room_ids_of(db, b_id)
    assert a_rooms == [oid(a_room)] and b_rooms == [oid(b_room)]
    a_before = user_counts(db, a_id, a_rooms)
    b_before = user_counts(db, b_id, b_rooms)
    # 테스트 자체 점검: 지우기 전에는 모든 컬렉션에 A의 문서가 있다
    assert all(a_before[name] >= 1 for name in USER_COLLECTIONS), a_before
    assert a_before["chat_messages"] == 4
    assert a_before["refresh_tokens"] >= 2

    res = env.client.delete(f"{PREFIX}/users/me", headers=a_headers)
    assert res.status_code == 204, res.text

    assert user_counts(db, a_id, a_rooms) == {name: 0 for name in USER_COLLECTIONS}
    for name in ("personas", "chat_messages"):
        assert db[name].count_documents({"room_id": {"$in": a_rooms}}) == 0, f"탈퇴 뒤 {name} 문서가 남음"
    assert user_counts(db, b_id, b_rooms) == b_before
    assert env.client.get(f"{PREFIX}/rooms/{b_room}", headers=b_headers).status_code == 200

    old = env.client.get(f"{PREFIX}/rooms", headers=a_headers)
    assert old.status_code == 401
    check_error(old.json(), "UNAUTHORIZED")


# ---------------------------------------------------------------------------
# AC-011
# ---------------------------------------------------------------------------

# AC-011: 탈퇴 중 마지막 삭제 단계(users)에서 예외가 나면 오류 응답이고 어떤 문서도 지워지지 않는다
def test_ac_011_delete_failure_rolls_back(monkeypatch, make_env, mongo_db):
    import app.services.users as users_module

    env = make_env(raise_server_exceptions=False)
    tokens, headers, room_id = user_with_chat(env, "rollback@example.com")
    db = mongo_db()
    user_id = tokens["user"]["id"]
    rooms = room_ids_of(db, user_id)
    before = user_counts(db, user_id, rooms)
    assert all(before[name] >= 1 for name in USER_COLLECTIONS), before

    original = users_module._delete_step
    steps = []  # 호출된 삭제 단계 (트랜잭션 재시도 시 처음 단계부터 다시 기록된다)

    async def failing(*args, **kwargs):
        collection = kwargs["collection"] if "collection" in kwargs else args[2]
        steps.append(collection)
        if collection == "users":
            raise RuntimeError("테스트: 마지막 삭제 단계 실패")
        return await original(*args, **kwargs)

    monkeypatch.setattr(users_module, "_delete_step", failing)
    res = env.client.delete(f"{PREFIX}/users/me", headers=headers)
    assert res.status_code != 204
    assert 500 <= res.status_code < 600, res.text
    body = res.json()
    assert set(body) == {"error"}, body
    assert isinstance(body["error"].get("code"), str) and body["error"]["code"]
    assert HANGUL_RE.search(body["error"].get("message", ""))
    # 시도별로 나눈다: 각 시도는 첫 단계(chat_messages)부터 시작한다. 트랜잭션 재시도는 허용한다.
    expected = ["chat_messages", "personas", "rooms", "surveys", "refresh_tokens", "users"]
    attempts = []
    for step in steps:
        if step == expected[0] or not attempts:
            attempts.append([])
        attempts[-1].append(step)
    assert attempts, "삭제 단계가 호출되지 않음"
    # 마지막 시도는 설계(DELETE_ORDER) 순서대로 마지막 users 단계까지 갔다
    assert attempts[-1] == expected, steps
    # 그 전 시도들은 같은 순서의 앞부분까지만 진행됐다
    for attempt in attempts[:-1]:
        assert attempt == expected[:len(attempt)], steps

    assert user_counts(db, user_id, rooms) == before
    monkeypatch.setattr(users_module, "_delete_step", original)
    assert env.client.get(f"{PREFIX}/rooms/{room_id}", headers=headers).status_code == 200


# ---------------------------------------------------------------------------
# AC-020
# ---------------------------------------------------------------------------

def _log_text(caplog):
    return caplog.text + "\n" + "\n".join(r.getMessage() for r in caplog.records)


def _connect_with_test_uri(monkeypatch, secret_uri, real_uri):
    """make_mongo_client에는 비밀번호 든 Settings가 그대로 들어가게 두고, 그 안에서 pymongo AsyncMongoClient를
    만드는 순간에만 연결 대상 URI를 테스트 URI로 바꾼다 (app.db가 참조하는 AsyncMongoClient 이름을 감싼다).

    그래서 make_mongo_client 안에서 settings.MONGODB_URI를 로그에 남기면 비밀번호가 잡힌다.
    """
    import app.db as db_module

    real_client = db_module.AsyncMongoClient
    redirected = []

    def client_factory(*args, **kwargs):
        if args and args[0] == secret_uri:
            args = (real_uri, *args[1:])
            redirected.append(True)
        elif kwargs.get("host") == secret_uri:
            kwargs = {**kwargs, "host": real_uri}
            redirected.append(True)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(db_module, "AsyncMongoClient", client_factory)
    return redirected


# AC-020: DEBUG 로그에 비밀번호 원문·access·refresh 토큰·JWT_SECRET·MONGODB_URI 비밀번호가 없다
def test_ac_020_secrets_not_logged(monkeypatch, make_env, make_settings, caplog):
    caplog.set_level(logging.DEBUG)
    mongo_password = f"MongoPw{uuid.uuid4().hex}"
    secret_uri = f"mongodb://timeroom_app:{mongo_password}@127.0.0.1:27017/timeroom?replicaSet=rs0&authSource=admin"
    redirected = _connect_with_test_uri(monkeypatch, secret_uri, make_settings().MONGODB_URI)

    # 앱 시작. 직접 가입하므로 고정 사용자를 넣지 않는다 (비밀번호 URI로 테스트가 따로 접속하지 않게)
    env = make_env(MONGODB_URI=secret_uri, insert_fixed_user=False)
    assert redirected, "앱이 비밀번호 든 URI로 app.db의 AsyncMongoClient를 만들지 않음"
    password = "Pw-로그에남으면안됨-2020"
    created = signup(env.client, email="log@example.com", password=password)
    logged = login(env.client, "log@example.com", password)
    assert logged.status_code == 200, logged.text
    rotated = refresh(env.client, logged.json()["refresh_token"])
    assert rotated.status_code == 200, rotated.text
    r = rotated.json()
    assert logout(env.client, r["access_token"], r["refresh_token"]).status_code == 204
    health = env.client.get("/health")
    assert health.status_code == 200, health.text
    assert health.json() == {"status": "ok", "db": "ok"}

    secrets = {
        "비밀번호": password,
        "JWT_SECRET": env.settings.JWT_SECRET,
        "MongoDB 비밀번호": mongo_password,
    }
    for i, body in enumerate((created, logged.json(), r)):
        secrets[f"access 토큰 {i}"] = body["access_token"]
        secrets[f"refresh 토큰 {i}"] = body["refresh_token"]
    text = _log_text(caplog)
    leaked = [name for name, value in secrets.items() if value and value in text]
    assert leaked == [], f"로그에 비밀값이 남음: {leaked}"


# AC-020: 요청 처리 중 표식이 든 PyMongoError가 나면 500 INTERNAL_ERROR이고 로그에 표식과 traceback이 없다
#         (서버 예외를 그대로 올리는 TestClient로, 처리기가 응답한 뒤 예외를 다시 던지는 구현도 잡는다)
def test_ac_020_pymongo_error_not_logged(make_env, caplog, check_error):
    from pymongo.errors import PyMongoError

    from app.deps import get_current_user

    caplog.set_level(logging.DEBUG)
    marker = f"LEAK-MARKER-{uuid.uuid4().hex}"
    env = make_env(raise_server_exceptions=True)

    def broken_user():
        raise PyMongoError(f'E11000 duplicate key error dup key: {{ email: "{marker}@example.com" }}')

    env.app.dependency_overrides[get_current_user] = broken_user
    res = env.client.get(f"{PREFIX}/rooms", headers=bearer("anything"))
    assert res.status_code == 500, res.text
    check_error(res.json(), "INTERNAL_ERROR")
    assert marker not in res.text

    text = _log_text(caplog)
    assert marker not in text, "로그에 PyMongoError 메시지(표식)가 남음"
    assert "Traceback" not in text
    assert all(record.exc_info is None for record in caplog.records), "traceback(exc_info)이 기록됨"


# ---------------------------------------------------------------------------
# AC-016: F-002 가입·로그인·토큰 검증·refresh·로그아웃·탈퇴 동작이 MongoDB에서 그대로 통과한다
# ---------------------------------------------------------------------------

# AC-016: 가입하면 201과 토큰 쌍, 사용자 정보를 받고 access 토큰으로 바로 보호된 경로를 쓴다
def test_ac_016_signup_returns_tokens_and_user(make_env):
    env = make_env()
    res = env.client.post(f"{PREFIX}/auth/signup",
                          json={"email": "me@example.com", "password": PASSWORD, "nickname": "하루"})
    assert res.status_code == 201, res.text
    body = res.json()
    assert_tokens(body, "me@example.com", "하루")
    assert body["token_type"] == "bearer"
    rooms = env.client.get(f"{PREFIX}/rooms", headers=bearer(body["access_token"]))
    assert rooms.status_code == 200, rooms.text
    assert rooms.json() == []


# AC-016: users 문서에는 비밀번호 원문이 아니라 argon2 해시가 저장된다
def test_ac_016_password_stored_as_argon2_hash(make_env, mongo_db):
    from argon2 import PasswordHasher

    env = make_env()
    body = signup(env.client)
    stored = mongo_db()["users"].find_one({"_id": oid(body["user"]["id"])})["password_hash"]
    assert stored != PASSWORD and PASSWORD not in stored
    assert stored.startswith("$argon2")
    assert PasswordHasher().verify(stored, PASSWORD)


# AC-016 (경계값): 비밀번호 정확히 8자는 가입된다
def test_ac_016_password_exactly_8_chars_ok(make_env):
    env = make_env()
    body = signup(env.client, email="eight@example.com", password="abcd1234")
    assert body["user"]["email"] == "eight@example.com"


# AC-016 (실패 경로): 8자 미만 비밀번호·이메일 형식 오류는 422 VALIDATION_ERROR이고 사용자 문서가 생기지 않는다
@pytest.mark.parametrize("email,password", [("short@example.com", "abc1234"), ("not-an-email", PASSWORD)],
                         ids=["short-password", "bad-email"])
def test_ac_016_signup_validation_error(make_env, mongo_db, check_error, email, password):
    env = make_env()
    users_before = mongo_db()["users"].count_documents({})
    res = env.client.post(f"{PREFIX}/auth/signup", json={"email": email, "password": password, "nickname": "하루"})
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")
    assert mongo_db()["users"].count_documents({}) == users_before
    # 거부된 요청이 아무것도 남기지 않았으므로 올바른 값으로는 바로 가입된다
    fixed_email = email if "@" in email else "fixed@example.com"
    signup(env.client, email=fixed_email, password=PASSWORD)
    assert mongo_db()["users"].count_documents({}) == users_before + 1


# AC-016 (실패 경로): 같은 이메일로 다시 가입하면 409 EMAIL_TAKEN, 사용자 문서는 1개, 기존 비밀번호 유지
def test_ac_016_duplicate_email_rejected(make_env, mongo_db, check_error):
    env = make_env()
    signup(env.client, email="dup@example.com")
    res = env.client.post(f"{PREFIX}/auth/signup",
                          json={"email": "dup@example.com", "password": "other-pass-99", "nickname": "별"})
    assert res.status_code == 409
    check_error(res.json(), "EMAIL_TAKEN")
    assert mongo_db()["users"].count_documents({"email": "dup@example.com"}) == 1
    assert login(env.client, "dup@example.com", PASSWORD).status_code == 200
    assert login(env.client, "dup@example.com", "other-pass-99").status_code == 401


# AC-016: 다른 이메일은 가입되고 서로 다른 ID를 받는다
def test_ac_016_different_email_ok(make_env):
    env = make_env()
    a = signup(env.client, email="a1@example.com")
    b = signup(env.client, email="b1@example.com")
    assert a["user"]["id"] != b["user"]["id"]


# AC-016: 맞는 비밀번호로 로그인하면 200과 토큰, 가입 때와 같은 사용자 정보
def test_ac_016_login_success(make_env):
    env = make_env()
    created = signup(env.client, email="me@example.com", nickname="하루")
    res = login(env.client, "me@example.com", PASSWORD)
    assert res.status_code == 200, res.text
    body = res.json()
    assert_tokens(body, "me@example.com", "하루")
    assert body["user"]["id"] == created["user"]["id"]
    assert env.client.get(f"{PREFIX}/rooms", headers=bearer(body["access_token"])).status_code == 200


# AC-016 (실패 경로): 틀린 비밀번호·가입하지 않은 이메일은 401 INVALID_CREDENTIALS
@pytest.mark.parametrize("email,password", [("me@example.com", "wrong-password"), ("nobody@example.com", PASSWORD)],
                         ids=["wrong-password", "unknown-email"])
def test_ac_016_login_invalid_credentials(make_env, check_error, email, password):
    env = make_env()
    signup(env.client, email="me@example.com")
    res = login(env.client, email, password)
    assert res.status_code == 401
    check_error(res.json(), "INVALID_CREDENTIALS")
    assert "access_token" not in res.text


# AC-016 (실패 경로): 위조·변조·JWT 아님·refresh 토큰·헤더 없음은 401 UNAUTHORIZED
def test_ac_016_invalid_access_tokens_rejected(make_env, check_error):
    import jwt

    env = make_env()
    tokens = signup(env.client)
    now = int(env.clock().timestamp())
    forged = jwt.encode({"sub": tokens["user"]["id"], "type": "access", "iat": now, "exp": now + 1800},
                        "attacker-secret-0123456789abcdef-xyz", algorithm="HS256")
    head, payload, sig = tokens["access_token"].split(".")
    tampered = ".".join([head, payload, ("A" if sig[0] != "A" else "B") + sig[1:]])
    for value in (forged, tampered, "test-token", tokens["refresh_token"]):
        res = env.client.get(f"{PREFIX}/rooms", headers=bearer(value))
        assert res.status_code == 401, value
        check_error(res.json(), "UNAUTHORIZED")
    res = env.client.get(f"{PREFIX}/rooms")
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")
    assert env.client.get(f"{PREFIX}/rooms", headers=bearer(tokens["access_token"])).status_code == 200


# AC-016 (실패 경로): sub가 ObjectId 형식이 아니거나 없는 사용자인 토큰은 401 UNAUTHORIZED
def test_ac_016_token_with_bad_subject_rejected(make_env, check_error):
    import jwt

    from bson import ObjectId

    env = make_env()
    signup(env.client)
    now = int(env.clock().timestamp())
    for sub in ("123", "not-an-id", str(ObjectId())):
        token = jwt.encode({"sub": sub, "type": "access", "iat": now, "exp": now + 1800},
                           env.settings.JWT_SECRET, algorithm="HS256")
        res = env.client.get(f"{PREFIX}/rooms", headers=bearer(token))
        assert res.status_code == 401, (sub, res.text)
        check_error(res.json(), "UNAUTHORIZED")


# AC-016 (경계값): 발급 29분 뒤에는 통과하고, 31분 뒤(30분 만료)에는 401 TOKEN_EXPIRED
def test_ac_016_access_token_expiry(make_env, check_error):
    env = make_env()
    token = signup(env.client)["access_token"]
    env.clock.advance(minutes=29)
    assert env.client.get(f"{PREFIX}/rooms", headers=bearer(token)).status_code == 200
    env.clock.advance(minutes=2)
    res = env.client.get(f"{PREFIX}/rooms", headers=bearer(token))
    assert res.status_code == 401
    check_error(res.json(), "TOKEN_EXPIRED")


# AC-016: refresh로 새 토큰 쌍을 받고, 새 refresh 토큰은 한 번 더 쓸 수 있다
def test_ac_016_refresh_rotates(make_env):
    env = make_env()
    signup(env.client, email="me@example.com", nickname="하루")
    old = login(env.client).json()
    first = refresh(env.client, old["refresh_token"])
    assert first.status_code == 200, first.text
    new = first.json()
    assert_tokens(new, "me@example.com", "하루")
    assert env.client.get(f"{PREFIX}/rooms", headers=bearer(new["access_token"])).status_code == 200
    assert refresh(env.client, new["refresh_token"]).status_code == 200


# AC-016 (실패 경로): 발급한 적 없는 refresh 토큰은 401 INVALID_REFRESH_TOKEN
def test_ac_016_unknown_refresh_token(make_env, check_error):
    env = make_env()
    signup(env.client)
    res = refresh(env.client, "never-issued-refresh-token")
    assert res.status_code == 401
    check_error(res.json(), "INVALID_REFRESH_TOKEN")


# AC-016 (경계값): 14일이 조금 안 지난 refresh 토큰은 쓸 수 있고, 14일이 지나면 401 INVALID_REFRESH_TOKEN
def test_ac_016_refresh_14_day_boundary(make_env, check_error):
    env = make_env()
    a = signup(env.client, email="r1@example.com")
    b = signup(env.client, email="r2@example.com")
    env.clock.advance(days=13, hours=23)
    assert refresh(env.client, a["refresh_token"]).status_code == 200
    env.clock.advance(hours=1, minutes=1)  # 발급 후 14일 1분
    res = refresh(env.client, b["refresh_token"])
    assert res.status_code == 401
    check_error(res.json(), "INVALID_REFRESH_TOKEN")


# AC-016: 로그아웃은 204(빈 본문), 이후 그 refresh 토큰은 401, 이미 무효인 토큰으로 다시 로그아웃해도 204
def test_ac_016_logout_revokes_refresh(make_env, check_error):
    env = make_env()
    tokens = signup(env.client)
    res = logout(env.client, tokens["access_token"], tokens["refresh_token"])
    assert res.status_code == 204, res.text
    assert res.content == b""
    after = refresh(env.client, tokens["refresh_token"])
    assert after.status_code == 401
    check_error(after.json(), "INVALID_REFRESH_TOKEN")
    assert logout(env.client, tokens["access_token"], tokens["refresh_token"]).status_code == 204


# AC-016 (실패 경로): 남의 refresh 토큰을 보내도 폐기되지 않고, access 토큰 없는 로그아웃은 401
def test_ac_016_logout_others_token_and_no_auth(make_env, check_error):
    env = make_env()
    a = signup(env.client, email="a2@example.com")
    b = signup(env.client, email="b2@example.com")
    assert logout(env.client, a["access_token"], b["refresh_token"]).status_code == 204
    res = env.client.post(f"{PREFIX}/auth/logout", json={"refresh_token": a["refresh_token"]})
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")
    assert refresh(env.client, b["refresh_token"]).status_code == 200
    assert refresh(env.client, a["refresh_token"]).status_code == 200


# AC-016 (실패 경로): 탈퇴 후 이전 access 토큰·refresh 토큰·로그인이 모두 거부된다
def test_ac_016_old_tokens_rejected_after_delete(make_env, check_error):
    env = make_env()
    me = signup(env.client, email="me@example.com")
    h = bearer(me["access_token"])
    assert env.client.delete(f"{PREFIX}/users/me", headers=h).status_code == 204
    res = env.client.get(f"{PREFIX}/rooms", headers=h)
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")
    assert env.client.delete(f"{PREFIX}/users/me", headers=h).status_code == 401
    r = refresh(env.client, me["refresh_token"])
    assert r.status_code == 401
    check_error(r.json(), "INVALID_REFRESH_TOKEN")
    lg = login(env.client, "me@example.com")
    assert lg.status_code == 401
    check_error(lg.json(), "INVALID_CREDENTIALS")


# AC-016: 탈퇴한 이메일로 다시 가입할 수 있고, 새 사용자는 다른 ID이며 예전 access 토큰으로는 들어갈 수 없다
def test_ac_016_can_signup_again_after_delete(make_env, check_error):
    env = make_env()
    me = signup(env.client, email="me@example.com")
    assert env.client.delete(f"{PREFIX}/users/me", headers=bearer(me["access_token"])).status_code == 204
    again = signup(env.client, email="me@example.com")
    assert again["user"]["email"] == "me@example.com"
    assert again["user"]["id"] != me["user"]["id"]
    res = env.client.get(f"{PREFIX}/rooms", headers=bearer(me["access_token"]))
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")

