"""F-003 설문·방: 방 ID 문자열과 잘못된 ID 404(AC-007), 설문 저장·재제출(AC-012), 동시 제출(AC-013),
탈퇴 뒤 늦게 온 요청(AC-022), F-002 설문·인격 생성·재생성 동작(AC-016).

앱은 conftest의 make_env(가짜 LLM 응답 목록·가변 시계·테스트 임시 DB)로 만든다.
백그라운드 인격 생성은 TestClient 안에서 응답 전에 끝난다(Starlette BackgroundTasks).
DB 확인·조작은 동기 pymongo 클라이언트(mongo_db)로 한다.
"""

import asyncio
import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

PREFIX = "/api/v1"
PASSWORD = "password123"
OBJECT_ID_RE = re.compile(r"^[0-9a-f]{24}$")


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


def make_profile(tag="A"):
    """가짜 LLM이 돌려줄 올바른 Profile JSON. 근거·사건이 채워져 있어 설문 방 중립화를 확인할 수 있다."""
    return {
        "기본_성향": {
            "말투": {"설명": f"{tag}말투: 반말로 짧게 말하고 ㅋㅋ를 자주 쓴다", "자주_쓰는_표현": ["ㅋㅋ", "진짜"],
                     "근거_문장": ["오늘 진짜 좋았다 ㅋㅋ"]},
            "관심사": {"설명": f"{tag}관심사: 산책과 동네 빵집", "근거_문장": ["빵집에 들러 소금빵을 샀다"]},
            "생각하는_방식": {"설명": f"{tag}생각: 걱정이 많지만 금방 털어낸다",
                         "근거_문장": ["뭐 어떻게든 되겠지"], "추정": False},
        },
        "감정_패턴": [
            {"감정": "기쁨", "빈도": "자주", "주요_원인": ["날씨"], "이_감정일_때_말투": "느낌표가 많아진다",
             "근거_문장": ["하늘이 맑아서 기분이 좋았다"]},
        ],
        "사건_기록": [
            {"날짜": "2026-01-15", "사건": "산책", "행동": "소금빵을 샀다", "감정": "기쁨", "함께한_사람": "친구"},
        ],
        "반복되는_고민_바람": ["과제를 미루지 않기"],
        "이_시기에_모르는_것": ["회사 생활"],
    }


def profile_json(tag="A"):
    return json.dumps(make_profile(tag), ensure_ascii=False)


def reply_json(reply, dates=()):
    return json.dumps({"reply": reply, "evidence_dates": list(dates)}, ensure_ascii=False)


def is_chat_call(call):
    return any(m.get("role") == "system" for m in call["messages"])


def build_calls(llm):
    """인격 생성 호출 (json_mode이고 system 메시지가 없는 요청)."""
    return [c for c in llm.calls if c["json_mode"] and not is_chat_call(c)]


def json_mode_calls(llm):
    return [c for c in llm.calls if c["json_mode"]]


def set_room_status(db, room_id, status):
    """준비 데이터: 방 상태를 직접 바꾼다."""
    result = db["rooms"].update_one({"_id": oid(room_id)}, {"$set": {"status": status}})
    assert result.matched_count == 1, f"방 문서 없음: {room_id}"


def get_persona_profile(db, room_id):
    persona = db["personas"].find_one({"room_id": oid(room_id)})
    return None if persona is None else (persona["profile"], persona["unmatched_evidence"])


def user_with_room(env, email="me@example.com", tag="A"):
    """가입하고 설문을 내서 설문 방을 만든다. (헤더, room_id, 답)"""
    tokens = signup(env.client, email=email)
    headers = bearer(tokens["access_token"])
    answers = make_answers(env.client, tag)
    room_id = submit_survey(env.client, headers, answers)
    return headers, room_id, answers


def chat(env, headers, room_id, message, mood="평온"):
    return env.client.post(f"{PREFIX}/rooms/{room_id}/chat", json={"message": message, "mood": mood},
                           headers=headers)


def get_room(env, headers, room_id):
    res = env.client.get(f"{PREFIX}/rooms/{room_id}", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


LETTER_ROOM_ID = "abcdef0123456789abcdef01"  # 영문자가 반드시 들어 있는 고정 ObjectId (대문자 경계 검사용)


def add_letter_room(env, db, headers, room_id, status="failed"):
    """본인 설문 방 문서를 복사해 영문자가 든 고정 _id의 본인 방을 하나 더 만든다. 소문자 ID로는 조회된다."""
    doc = db["rooms"].find_one({"_id": oid(room_id)})
    assert doc is not None
    doc.update({"_id": oid(LETTER_ROOM_ID), "seq": 99, "status": status})
    db["rooms"].insert_one(doc)
    assert LETTER_ROOM_ID.upper() != LETTER_ROOM_ID
    assert env.client.get(f"{PREFIX}/rooms/{LETTER_ROOM_ID}", headers=headers).status_code == 200  # 대조
    return LETTER_ROOM_ID.upper()


def user_id_of(headers, env):
    """헤더의 사용자 ID (로그인 응답 대신 /rooms 등을 거치지 않으려고 토큰의 sub를 읽는다)."""
    import jwt

    token = headers["Authorization"].split(" ", 1)[1]
    return jwt.decode(token, options={"verify_signature": False})["sub"]


# ---------------------------------------------------------------------------
# AC-007
# ---------------------------------------------------------------------------

# AC-007: PUT /survey의 room_id와 GET /rooms 목록의 id는 같은 24자 hex 문자열이다
def test_ac_007_room_ids_are_object_id_strings(make_env, mongo_db):
    env = make_env([profile_json("A")])
    headers, room_id, _ = user_with_room(env)
    assert isinstance(room_id, str) and OBJECT_ID_RE.match(room_id), room_id

    listed = env.client.get(f"{PREFIX}/rooms", headers=headers)
    assert listed.status_code == 200, listed.text
    assert [r["id"] for r in listed.json()] == [room_id]
    assert get_room(env, headers, room_id)["id"] == room_id
    assert env.client.get(f"{PREFIX}/survey", headers=headers).json()["room_id"] == room_id
    assert mongo_db()["rooms"].count_documents({"_id": oid(room_id), "kind": "survey", "seq": 1}) == 1


# AC-007 (실패 경로): 형식이 틀린 ID·없는 ObjectId·남의 방 ID로 GET /rooms/{id}를 부르면 404 NOT_FOUND
@pytest.mark.parametrize("kind", ["number", "not-an-id", "uppercase", "missing", "others"])
def test_ac_007_bad_room_id_not_found(make_env, mongo_db, check_error, kind):
    env = make_env()
    headers, my_room, _ = user_with_room(env, email="me@example.com")
    _, others_room, _ = user_with_room(env, email="other@example.com")
    if kind == "uppercase":
        target = add_letter_room(env, mongo_db(), headers, my_room)
    else:
        target = {"number": "123", "not-an-id": "not-an-id", "missing": new_oid_hex(), "others": others_room}[kind]
    res = env.client.get(f"{PREFIX}/rooms/{target}", headers=headers)
    assert res.status_code == 404, res.text
    check_error(res.json(), "NOT_FOUND")


# AC-007 (실패 경로): POST·GET·DELETE /rooms/{id}/chat, POST /rooms/{id}/build도 형식이 틀린 ID
#         (숫자·문자열·실제 본인 방 ID의 대문자)에 404 NOT_FOUND
@pytest.mark.parametrize("case", ["123", "not-an-id", "uppercase"])
def test_ac_007_bad_id_on_chat_and_build_paths(make_env, mongo_db, check_error, case):
    env = make_env()
    headers, room_id, _ = user_with_room(env)
    if case == "uppercase":
        # failed 상태라 대문자 ID가 통하면 build가 202가 된다
        bad_id = add_letter_room(env, mongo_db(), headers, room_id, status="failed")
    else:
        bad_id = case
    calls = [
        ("POST", f"/rooms/{bad_id}/chat", {"message": "안녕", "mood": "평온"}),
        ("GET", f"/rooms/{bad_id}/chat", None),
        ("DELETE", f"/rooms/{bad_id}/chat", None),
        ("POST", f"/rooms/{bad_id}/build", None),
    ]
    for method, path, body in calls:
        res = env.client.request(method, PREFIX + path, json=body, headers=headers)
        assert res.status_code == 404, (method, path, res.status_code, res.text)
        check_error(res.json(), "NOT_FOUND")


# ---------------------------------------------------------------------------
# AC-012
# ---------------------------------------------------------------------------

# AC-012: 설문 → 2턴 대화 → 다른 답으로 재제출하면 설문·방 문서는 1개씩, 같은 room_id, 새 프로필로 built,
#         personas 1개, chat_messages 0개
def test_ac_012_survey_documents_on_resubmit(make_env, mongo_db):
    env = make_env([profile_json("A"), reply_json("첫 번째 답"), reply_json("두 번째 답"), profile_json("B")])
    headers, room_id, answers_a = user_with_room(env, tag="A")
    user_id = oid(user_id_of(headers, env))
    assert chat(env, headers, room_id, "안녕").status_code == 200
    assert chat(env, headers, room_id, "뭐 해?").status_code == 200
    db = mongo_db()
    assert db["chat_messages"].count_documents({"room_id": oid(room_id)}) == 4

    answers_b = make_answers(env.client, "B")
    res = env.client.put(f"{PREFIX}/survey", json={"answers": answers_b}, headers=headers)
    assert res.status_code == 200, res.text
    assert res.json()["room_id"] == room_id

    surveys = list(db["surveys"].find({"user_id": user_id}))
    assert len(surveys) == 1
    assert surveys[0]["answers"] == answers_b
    assert db["rooms"].count_documents({"user_id": user_id, "kind": "survey", "seq": 1}) == 1
    assert db["rooms"].count_documents({"user_id": user_id}) == 1

    room = get_room(env, headers, room_id)
    assert room["status"] == "built"
    assert room["profile_summary"] == make_profile("B")["기본_성향"]["관심사"]["설명"]
    assert db["personas"].count_documents({"room_id": oid(room_id)}) == 1
    profile, _ = get_persona_profile(db, room_id)
    assert profile["기본_성향"]["말투"]["설명"] == make_profile("B")["기본_성향"]["말투"]["설명"]
    assert db["chat_messages"].count_documents({"room_id": oid(room_id)}) == 0


# AC-012: 설문 문서의 user_id는 ObjectId이고, 방의 기간은 "YYYY-MM-DD" 문자열(설문일, UTC)이다
def test_ac_012_survey_document_fields(make_env, mongo_db):
    from bson import ObjectId

    env = make_env([profile_json("A")])
    headers, room_id, answers = user_with_room(env)
    db = mongo_db()
    survey = db["surveys"].find_one({"user_id": oid(user_id_of(headers, env))})
    assert survey is not None
    assert isinstance(survey["user_id"], ObjectId)
    assert survey["answers"] == answers
    room = db["rooms"].find_one({"_id": oid(room_id)})
    day = env.clock().date().isoformat()
    assert room["period_start"] == room["period_end"] == day


# AC-012 (실패 경로): 재제출 중 대화 기록 삭제 단계가 실패하면 500이고, 설문·방·인격·대화가 재제출 전과 같다
def test_ac_012_resubmit_failure_rolls_back(monkeypatch, make_env, mongo_db, check_error):
    from pymongo.asynchronous.collection import AsyncCollection
    from pymongo.errors import OperationFailure

    env = make_env([profile_json("A"), reply_json("첫 번째 답"), reply_json("두 번째 답"), profile_json("B")],
                   raise_server_exceptions=False)
    headers, room_id, answers_a = user_with_room(env, tag="A")
    assert chat(env, headers, room_id, "안녕").status_code == 200
    assert chat(env, headers, room_id, "뭐 해?").status_code == 200
    db = mongo_db()
    user_id = oid(user_id_of(headers, env))

    def snapshot():
        return {
            "surveys": list(db["surveys"].find({"user_id": user_id})),
            "rooms": list(db["rooms"].find({"user_id": user_id})),
            "personas": list(db["personas"].find({"room_id": oid(room_id)})),
            "chat_messages": list(db["chat_messages"].find({"room_id": oid(room_id)}).sort("_id", 1)),
        }

    before = snapshot()
    assert len(before["chat_messages"]) == 4 and len(before["personas"]) == 1
    builds_before = len(build_calls(env.llm))

    originals = {name: getattr(AsyncCollection, name) for name in ("delete_many", "bulk_write")}
    injected = []

    def make_failing(name):
        async def failing(coll, *args, **kwargs):
            if coll.name == "chat_messages":  # 컬렉션 이름으로만 고른다 (구현 구조에 묶지 않음)
                injected.append((coll.name, name))
                raise OperationFailure("테스트: 대화 기록 삭제 실패 주입")
            return await originals[name](coll, *args, **kwargs)

        return failing

    for name in originals:
        monkeypatch.setattr(AsyncCollection, name, make_failing(name))
    res = env.client.put(f"{PREFIX}/survey", json={"answers": make_answers(env.client, "B")}, headers=headers)
    for name, original in originals.items():
        monkeypatch.setattr(AsyncCollection, name, original)

    assert injected, "재제출이 대화 기록 삭제 단계까지 가지 않음"
    assert res.status_code == 500, res.text
    check_error(res.json(), "INTERNAL_ERROR")
    assert snapshot() == before
    assert len(build_calls(env.llm)) == builds_before  # 인격 생성이 시작되지 않았다
    assert env.client.get(f"{PREFIX}/survey", headers=headers).json()["answers"] == answers_a
    assert get_room(env, headers, room_id)["status"] == "built"


# ---------------------------------------------------------------------------
# AC-013
# ---------------------------------------------------------------------------

# AC-013: 같은 토큰으로 PUT /survey를 동시에 2번 보내도(두 요청이 모두 설문 저장 서비스에 들어간 뒤 진행)
#         500이 아니고 같은 room_id, 그 ID가 DB의 유일한 설문 방 _id이며 설문·설문 방 문서는 1개씩
def test_ac_013_concurrent_survey_submit(monkeypatch, make_env, mongo_db):
    import app.routers.account as account_module  # 라우터를 먼저 불러 직접 참조 여부를 확인한다
    import app.services.survey as survey_module

    original = survey_module.submit_survey
    gate = {"entered": 0, "event": None, "timed_out": False}

    async def synchronized(*args, **kwargs):
        # 최초 진입 두 번만 맞춘다 (서비스 안의 트랜잭션 재시도는 다시 기다리지 않는다)
        if gate["event"] is None:
            gate["event"] = asyncio.Event()
        gate["entered"] += 1
        if gate["entered"] <= 2:
            if gate["entered"] == 2:
                gate["event"].set()
            try:
                await asyncio.wait_for(gate["event"].wait(), timeout=10)
            except TimeoutError:
                gate["timed_out"] = True
                raise
        # 요청 처리 자체도 앱 이벤트 루프 안에서 취소 가능한 제한을 둔다 (교착 시 요청이 끝나고 스레드도 정리된다)
        return await asyncio.wait_for(original(*args, **kwargs), timeout=60)

    monkeypatch.setattr(survey_module, "submit_survey", synchronized)
    if getattr(account_module, "submit_survey", None) is original:  # from ... import submit_survey 방식도 막는다
        monkeypatch.setattr(account_module, "submit_survey", synchronized)
    env = make_env(raise_server_exceptions=False)
    tokens = signup(env.client)
    headers = bearer(tokens["access_token"])
    answers = make_answers(env.client)

    def submit(_):
        return env.client.put(f"{PREFIX}/survey", json={"answers": answers}, headers=headers)

    pool = ThreadPoolExecutor(max_workers=2)
    try:
        futures = [pool.submit(submit, i) for i in range(2)]
        results = [f.result() for f in futures]  # 서비스 쪽 wait_for가 요청 시간을 제한한다
    finally:
        pool.shutdown(wait=True)  # 요청이 끝난 뒤에 fixture 정리가 시작되게 한다

    assert gate["entered"] == 2, f"설문 저장 서비스에 들어간 요청 수: {gate['entered']}"
    assert not gate["timed_out"], "두 요청이 동시에 서비스에 들어가지 않음"
    statuses = [r.status_code for r in results]
    assert all(s != 500 for s in statuses), [r.text for r in results]
    assert statuses == [200, 200], [r.text for r in results]
    room_ids = {r.json()["room_id"] for r in results}
    assert len(room_ids) == 1, room_ids

    db = mongo_db()
    user_id = oid(tokens["user"]["id"])
    assert db["surveys"].count_documents({"user_id": user_id}) == 1
    rooms = list(db["rooms"].find({"user_id": user_id, "kind": "survey"}))
    assert len(rooms) == 1
    assert room_ids == {str(rooms[0]["_id"])}


# ---------------------------------------------------------------------------
# AC-022
# ---------------------------------------------------------------------------

# AC-022: 인증을 통과한 뒤 탈퇴가 끝난 사용자(문서 삭제됨)의 PUT /survey는 401 UNAUTHORIZED이고 문서를 만들지 않는다
def test_ac_022_late_request_after_delete_creates_nothing(make_env, mongo_db, check_error):
    from app.deps import get_current_user

    env = make_env()
    tokens = signup(env.client, email="late@example.com")
    headers = bearer(tokens["access_token"])
    answers = make_answers(env.client)
    db = mongo_db()
    user_id = oid(tokens["user"]["id"])
    user_doc = db["users"].find_one({"_id": user_id})
    assert user_doc is not None

    def stale_user():  # 탈퇴 전에 읽어 둔 사용자 문서를 그대로 돌려준다
        return dict(user_doc)

    env.app.dependency_overrides[get_current_user] = stale_user
    assert db["users"].delete_one({"_id": user_id}).deleted_count == 1

    res = env.client.put(f"{PREFIX}/survey", json={"answers": answers}, headers=headers)
    assert res.status_code == 401, res.text
    check_error(res.json(), "UNAUTHORIZED")
    assert db["surveys"].count_documents({"user_id": user_id}) == 0
    assert db["rooms"].count_documents({"user_id": user_id}) == 0


# AC-022: 대조 — 같은 덮어쓰기 상태에서 사용자 문서가 남아 있으면 설문은 정상 저장된다
def test_ac_022_override_with_existing_user_still_works(make_env, mongo_db):
    from app.deps import get_current_user

    env = make_env()
    tokens = signup(env.client, email="alive@example.com")
    headers = bearer(tokens["access_token"])
    db = mongo_db()
    user_id = oid(tokens["user"]["id"])
    user_doc = db["users"].find_one({"_id": user_id})
    env.app.dependency_overrides[get_current_user] = lambda: dict(user_doc)
    res = env.client.put(f"{PREFIX}/survey", json={"answers": make_answers(env.client)}, headers=headers)
    assert res.status_code == 200, res.text
    assert db["surveys"].count_documents({"user_id": user_id}) == 1


# ---------------------------------------------------------------------------
# AC-016: F-002 설문·인격 생성·재생성 동작이 MongoDB에서 그대로 통과한다
# ---------------------------------------------------------------------------

# AC-016: 모든 문항에 답해 설문을 내면 200과 room_id, 방은 kind=survey·seq=1·status=built
def test_ac_016_submit_survey_builds_room(make_env):
    env = make_env([profile_json("A")])
    tokens = signup(env.client)
    headers = bearer(tokens["access_token"])
    answers = make_answers(env.client, "A")
    res = env.client.put(f"{PREFIX}/survey", json={"answers": answers}, headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["answers"] == answers
    assert OBJECT_ID_RE.match(body["room_id"])

    room = get_room(env, headers, body["room_id"])
    assert room["id"] == body["room_id"]
    assert room["kind"] == "survey"
    assert room["seq"] == 1
    assert room["status"] == "built"
    assert room["progress"] == {"count": 1, "required": 1}
    assert room["period_start"] == room["period_end"] == env.clock().date().isoformat()
    assert room["profile_summary"] == make_profile("A")["기본_성향"]["관심사"]["설명"]


# AC-016: 저장된 설문 방 프로필의 근거 문장·사건 기록은 빈 목록이고 생각하는_방식.추정은 true다
def test_ac_016_survey_profile_is_neutralized(make_env, mongo_db):
    env = make_env([profile_json("A")])
    _, room_id, _ = user_with_room(env)
    stored = get_persona_profile(mongo_db(), room_id)
    assert stored is not None, "personas 문서가 없음"
    profile, unmatched = stored
    base = profile["기본_성향"]
    assert base["말투"]["근거_문장"] == []
    assert base["관심사"]["근거_문장"] == []
    assert base["생각하는_방식"]["근거_문장"] == []
    assert base["생각하는_방식"]["추정"] is True
    assert profile["감정_패턴"], "감정 패턴 자체는 유지돼야 함"
    assert all(item["근거_문장"] == [] for item in profile["감정_패턴"])
    assert profile["사건_기록"] == []
    assert unmatched == []
    assert base["말투"]["설명"] == make_profile("A")["기본_성향"]["말투"]["설명"]


# AC-016: GET /survey는 저장한 답과 같은 room_id를 돌려주고, 낸 적 없으면 404 NOT_FOUND
def test_ac_016_get_survey(make_env, check_error):
    env = make_env([profile_json("A")])
    other = bearer(signup(env.client, email="none@example.com")["access_token"])
    res = env.client.get(f"{PREFIX}/survey", headers=other)
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")

    headers, room_id, answers = user_with_room(env)
    res = env.client.get(f"{PREFIX}/survey", headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["answers"] == answers
    assert body["room_id"] == room_id


# AC-016: 인격 생성 요청은 JSON 모드 1번이고, 프롬프트에 {{가 남지 않으며 문항과 답이 들어 있다
def test_ac_016_build_prompt_contains_answers(make_env):
    env = make_env([profile_json("A")])
    _, _, answers = user_with_room(env)
    calls = build_calls(env.llm)
    assert len(calls) == 1
    assert len(env.llm.calls) == 1
    text = "\n".join(m["content"] for m in calls[0]["messages"])
    assert "{{" not in text
    for q in env.client.get(f"{PREFIX}/meta").json()["survey_questions"]:
        assert q["text"] in text, q["id"]
        assert answers[q["id"]] in text, q["id"]


# AC-016: 가짜 LLM 기본 응답(응답 목록 없음)으로도 설문 방이 built가 된다
def test_ac_016_fake_llm_default_profile(make_env):
    env = make_env()
    headers, room_id, _ = user_with_room(env)
    assert get_room(env, headers, room_id)["status"] == "built"


# AC-016 (실패 경로): 설문은 로그인이 필요하다
def test_ac_016_survey_requires_auth(make_env, check_error):
    env = make_env()
    res = env.client.put(f"{PREFIX}/survey", json={"answers": make_answers(env.client)})
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")
    assert env.client.get(f"{PREFIX}/rooms", headers=bearer(signup(env.client)["access_token"])).json() == []


def _bad_answers(client, case):
    answers = make_answers(client)
    questions = client.get(f"{PREFIX}/meta").json()["survey_questions"]
    if case == "missing":
        answers.pop(questions[-1]["id"])
    elif case == "unknown-id":
        answers["없는_문항_id"] = "아무 답"
    elif case == "bad-choice":
        choice_q = next(q for q in questions if q["kind"] == "choice")
        answers[choice_q["id"]] = "선택지에 없는 값"
    elif case == "empty":
        answers = {}
    return answers


# AC-016 (실패 경로): 문항 누락·없는 문항 id·선택지 밖 값·빈 답은 422 VALIDATION_ERROR이고 설문·방 문서가 생기지 않는다
@pytest.mark.parametrize("case", ["missing", "unknown-id", "bad-choice", "empty"])
def test_ac_016_invalid_answers_rejected(make_env, mongo_db, check_error, case):
    env = make_env()
    headers = bearer(signup(env.client)["access_token"])
    res = env.client.put(f"{PREFIX}/survey", json={"answers": _bad_answers(env.client, case)}, headers=headers)
    assert res.status_code == 422, res.text
    check_error(res.json(), "VALIDATION_ERROR")
    assert env.client.get(f"{PREFIX}/rooms", headers=headers).json() == []
    db = mongo_db()
    assert db["rooms"].count_documents({}) == 0
    assert db["surveys"].count_documents({}) == 0
    assert env.llm.calls == []


# AC-016: 선택형 문항의 모든 선택지는 받아들인다 (거부가 과하지 않다)
def test_ac_016_every_choice_accepted(make_env):
    env = make_env()
    headers = bearer(signup(env.client)["access_token"])
    questions = env.client.get(f"{PREFIX}/meta").json()["survey_questions"]
    choice_q = next(q for q in questions if q["kind"] == "choice")
    for value in choice_q["choices"]:
        answers = make_answers(env.client)
        answers[choice_q["id"]] = value
        res = env.client.put(f"{PREFIX}/survey", json={"answers": answers}, headers=headers)
        assert res.status_code == 200, (value, res.text)


# AC-016 (실패 경로): 잘못된 재제출은 기존 설문과 방을 건드리지 않는다
def test_ac_016_invalid_resubmit_keeps_previous(make_env, check_error):
    env = make_env([profile_json("A")])
    headers, room_id, answers = user_with_room(env)
    res = env.client.put(f"{PREFIX}/survey", json={"answers": _bad_answers(env.client, "bad-choice")},
                         headers=headers)
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")
    assert env.client.get(f"{PREFIX}/survey", headers=headers).json()["answers"] == answers
    assert get_room(env, headers, room_id)["status"] == "built"
    assert len(build_calls(env.llm)) == 1


BAD_1 = "이건 JSON이 아니야"
BAD_2 = '{"잘못된": "형식"}'
BAD_3 = '{"기본_성향": {}}'


# AC-016: 처음 2번 형식이 틀리고 3번째가 올바르면 방은 built, LLM 호출은 정확히 3번
def test_ac_016_third_attempt_succeeds(make_env, mongo_db):
    env = make_env([BAD_1, BAD_2, profile_json("A")])
    headers, room_id, _ = user_with_room(env)
    assert get_room(env, headers, room_id)["status"] == "built"
    assert len(json_mode_calls(env.llm)) == 3
    assert get_persona_profile(mongo_db(), room_id) is not None


# AC-016: 3번 모두 틀리면 방은 failed, LLM 호출은 정확히 3번, personas 문서가 없다
def test_ac_016_three_failures_mark_failed(make_env, mongo_db):
    env = make_env([BAD_1, BAD_2, BAD_3])
    headers, room_id, _ = user_with_room(env)
    room = get_room(env, headers, room_id)
    assert room["status"] == "failed"
    assert room["profile_summary"] is None
    assert len(json_mode_calls(env.llm)) == 3
    assert get_persona_profile(mongo_db(), room_id) is None


# AC-016: failed 방에 POST /rooms/{id}/build는 202(building)이고 다시 생성해 built가 된다
def test_ac_016_rebuild_failed_room(make_env):
    env = make_env([BAD_1, BAD_2, BAD_3, profile_json("A")])
    headers, room_id, _ = user_with_room(env)
    assert get_room(env, headers, room_id)["status"] == "failed"
    res = env.client.post(f"{PREFIX}/rooms/{room_id}/build", headers=headers)
    assert res.status_code == 202, res.text
    body = res.json()
    assert body["id"] == room_id
    assert body["status"] == "building"
    room = get_room(env, headers, room_id)
    assert room["status"] == "built"
    assert room["profile_summary"] == make_profile("A")["기본_성향"]["관심사"]["설명"]
    assert len(json_mode_calls(env.llm)) == 4


# AC-016 (실패 경로): built·building 방에 build를 보내면 409 ROOM_NOT_BUILDABLE이고 LLM을 부르지 않는다
@pytest.mark.parametrize("status", ["built", "building"])
def test_ac_016_build_not_allowed(make_env, mongo_db, check_error, status):
    env = make_env([profile_json("A")])
    headers, room_id, _ = user_with_room(env)
    if status != "built":
        set_room_status(mongo_db(), room_id, status)
    before = len(env.llm.calls)
    res = env.client.post(f"{PREFIX}/rooms/{room_id}/build", headers=headers)
    assert res.status_code == 409
    check_error(res.json(), "ROOM_NOT_BUILDABLE")
    assert len(env.llm.calls) == before
    assert get_room(env, headers, room_id)["status"] == status


# AC-016 (실패 경로): 다른 사용자의 방이나 없는 방에 build를 보내면 404 NOT_FOUND
def test_ac_016_build_others_or_missing_room(make_env, check_error):
    env = make_env([BAD_1, BAD_2, BAD_3])
    _, room_id, _ = user_with_room(env, email="owner@example.com")
    other = bearer(signup(env.client, email="other@example.com")["access_token"])
    for target in (room_id, new_oid_hex()):
        res = env.client.post(f"{PREFIX}/rooms/{target}/build", headers=other)
        assert res.status_code == 404, target
        check_error(res.json(), "NOT_FOUND")
    assert len(json_mode_calls(env.llm)) == 3  # 소유자의 첫 생성 3번뿐


# AC-016 (실패 경로): LLM 호출 자체가 실패(LLMError)해도 응답 에러가 아니라 방 status=failed로 알린다
def test_ac_016_llm_error_marks_failed(make_env):
    from app.adapters.llm.base import LLMError

    env = make_env([LLMError("연결 실패")])
    headers = bearer(signup(env.client)["access_token"])
    res = env.client.put(f"{PREFIX}/survey", json={"answers": make_answers(env.client)}, headers=headers)
    assert res.status_code == 200, res.text
    assert get_room(env, headers, res.json()["room_id"])["status"] == "failed"


# AC-016: 설문을 다른 답으로 다시 내면 같은 room_id, 새 프로필로 built, 대화 기록은 빈 목록, 두 번째 프롬프트에 새 답
def test_ac_016_resubmit_rebuilds_and_clears_chat(make_env, mongo_db):
    env = make_env([profile_json("A"), reply_json("첫 번째 답"), reply_json("두 번째 답"), profile_json("B")])
    headers, room_id, _ = user_with_room(env, tag="A")
    assert chat(env, headers, room_id, "안녕").status_code == 200
    assert chat(env, headers, room_id, "뭐 해?").status_code == 200
    assert len(env.client.get(f"{PREFIX}/rooms/{room_id}/chat", headers=headers).json()) == 4

    questions = env.client.get(f"{PREFIX}/meta").json()["survey_questions"]
    answers_b = make_answers(env.client, "B")
    for q in questions:
        if q["kind"] == "choice":
            answers_b[q["id"]] = q["choices"][-1]
    res = env.client.put(f"{PREFIX}/survey", json={"answers": answers_b}, headers=headers)
    assert res.status_code == 200, res.text
    assert res.json()["room_id"] == room_id

    room = get_room(env, headers, room_id)
    assert room["status"] == "built"
    assert room["profile_summary"] == make_profile("B")["기본_성향"]["관심사"]["설명"]
    history = env.client.get(f"{PREFIX}/rooms/{room_id}/chat", headers=headers)
    assert history.status_code == 200
    assert history.json() == []
    assert mongo_db()["rooms"].count_documents({"kind": "survey"}) == 1
    assert env.client.get(f"{PREFIX}/survey", headers=headers).json()["answers"] == answers_b

    builds = build_calls(env.llm)
    assert len(builds) == 2
    text = "\n".join(m["content"] for m in builds[1]["messages"])
    for q in questions:
        if q["kind"] == "text":
            assert answers_b[q["id"]] in text


# AC-016: 다시 낸 설문의 생성이 실패하면 방은 failed가 되고 이전 대화는 남지 않는다
def test_ac_016_resubmit_failure_marks_failed(make_env, mongo_db):
    env = make_env([profile_json("A"), reply_json("답"), BAD_1, BAD_2, BAD_3])
    headers, room_id, _ = user_with_room(env)
    assert chat(env, headers, room_id, "안녕").status_code == 200
    res = env.client.put(f"{PREFIX}/survey", json={"answers": make_answers(env.client, "B")}, headers=headers)
    assert res.status_code == 200
    assert res.json()["room_id"] == room_id
    assert get_room(env, headers, room_id)["status"] == "failed"
    assert mongo_db()["chat_messages"].count_documents({"room_id": oid(room_id)}) == 0
