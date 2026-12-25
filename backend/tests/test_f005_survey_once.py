"""F-005: 임시 인격 설문은 계정당 한 번. 도중에 실패하거나 멈춘 계정은 복구할 수 있다.

DB 확인·조작은 동기 pymongo(mongo_db)로 한다. "생성이 끝나지 않는 방"은 run_build를 비워서 만든다.
"""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from bson import ObjectId

API = "/api/v1"
BAD = "이건 JSON이 아니야"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def signup(env, email="me@example.com"):
    res = env.client.post(f"{API}/auth/signup", json={"email": email, "password": "password123", "nickname": "하루"})
    assert res.status_code == 201, res.text
    return bearer(res.json()["access_token"])


def answers_of(env, text="산책하고 빵 사 먹기"):
    questions = env.client.get(f"{API}/meta").json()["survey_questions"]
    return {q["id"]: q["choices"][0] if q["kind"] == "choice" else text for q in questions}


def text_id(env):
    return next(q["id"] for q in env.client.get(f"{API}/meta").json()["survey_questions"] if q["kind"] == "text")


def put(env, headers, answers):
    return env.client.put(f"{API}/survey", json={"answers": answers}, headers=headers)


def submit(env, headers, answers=None):
    res = put(env, headers, answers or answers_of(env))
    assert res.status_code == 200, res.text
    return res.json()["room_id"]


def build(env, headers, room_id):
    return env.client.post(f"{API}/rooms/{room_id}/build", headers=headers)


def status_of(env, headers, room_id):
    res = env.client.get(f"{API}/rooms/{room_id}", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["status"]


def profile(speech="반말로 짧게", interest="산책"):
    from app.adapters.llm.fake import FakeLLM

    data = json.loads(FakeLLM.SAMPLE_PROFILE_JSON)
    data["기본_성향"]["말투"]["설명"] = speech
    data["기본_성향"]["관심사"]["설명"] = interest
    return json.dumps(data, ensure_ascii=False)


def snapshot(db):
    return {name: list(db[name].find().sort("_id", 1)) for name in ("surveys", "rooms", "personas", "chat_messages")}


def prompt_of(call):
    return "\n".join(m["content"] for m in call["messages"])


@pytest.fixture
def stuck(monkeypatch):
    """생성 작업이 시작만 되고 끝나지 않게 한다(서버 재시작 흉내). 돌려준 함수를 부르면 원래대로 돌린다."""
    from app.services import persona

    original = persona.run_build

    async def never_finishes(*args, **kwargs):
        return None

    monkeypatch.setattr(persona, "run_build", never_finishes)
    return lambda: monkeypatch.setattr(persona, "run_build", original)


def assert_already_submitted(res, check_error):
    assert res.status_code == 409, res.text
    check_error(res.json(), "SURVEY_ALREADY_SUBMITTED")


def test_ac_001_second_submit_is_rejected_and_changes_nothing(make_env, mongo_db, check_error):
    env = make_env()
    headers = signup(env)
    room_id = submit(env, headers)
    chat = env.client.post(f"{API}/rooms/{room_id}/chat", json={"message": "안녕", "mood": "평온"}, headers=headers)
    assert chat.status_code == 200
    before, calls = snapshot(mongo_db()), len(env.llm.calls)
    assert len(before["chat_messages"]) == 2 and len(before["personas"]) == 1

    assert_already_submitted(put(env, headers, answers_of(env, "다른 답")), check_error)
    assert snapshot(mongo_db()) == before
    assert len(env.llm.calls) == calls


def test_ac_002_kakao_account_submits_once(make_env, check_error):
    from app.adapters.kakao import KakaoUser

    class FakeKakao:
        async def login(self, code, redirect_uri):
            return KakaoUser(12345, "하루")

    uri = "http://localhost:8000/auth/kakao/callback"
    env = make_env(KAKAO_REST_API_KEY="rest", KAKAO_CLIENT_SECRET="secret", KAKAO_REDIRECT_URIS=uri)
    env.app.state.kakao = FakeKakao()

    def login():
        return env.client.post(f"{API}/auth/kakao", json={"code": "code", "redirect_uri": uri}).json()

    res = env.client.post(f"{API}/auth/kakao/signup",
                          json={"signup_token": login()["signup_token"], "nickname": "하루"})
    assert res.status_code == 201, res.text
    submit(env, bearer(res.json()["access_token"]))
    again = bearer(login()["access_token"])
    assert_already_submitted(put(env, again, answers_of(env)), check_error)


def test_ac_003_concurrent_submits_store_only_one(make_env, mongo_db, check_error):
    env = make_env(raise_server_exceptions=False)
    for i in range(5):  # 겹치는 순간이 매번 다르므로 여러 계정으로 되풀이한다
        headers = signup(env, f"user{i}@example.com")
        both = [answers_of(env, "첫째 답"), answers_of(env, "둘째 답")]
        calls = len(env.llm.calls)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(put, [env] * 2, [headers] * 2, both))
        assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
        winner = 0 if results[0].status_code == 200 else 1
        check_error(results[1 - winner].json(), "SURVEY_ALREADY_SUBMITTED")
        assert env.client.get(f"{API}/survey", headers=headers).json()["answers"] == both[winner]
        assert len(env.llm.calls) == calls + 1
        assert mongo_db().surveys.count_documents({}) == mongo_db().rooms.count_documents({}) == i + 1


def test_ac_004_failed_save_leaves_nothing_and_can_be_resubmitted(make_env, mongo_db, monkeypatch, check_error):
    from pymongo.asynchronous.collection import AsyncCollection
    from pymongo.errors import OperationFailure

    env = make_env(raise_server_exceptions=False)
    headers = signup(env)
    injected = []
    with monkeypatch.context() as m:
        for name in ("insert_one", "update_one", "find_one_and_update", "bulk_write"):
            original = getattr(AsyncCollection, name)

            def failing(coll, *args, _original=original, **kwargs):
                if coll.name == "rooms":
                    injected.append(coll.name)
                    raise OperationFailure("테스트: 방 저장 실패")
                return _original(coll, *args, **kwargs)

            m.setattr(AsyncCollection, name, failing)
        res = put(env, headers, answers_of(env))
    assert injected
    assert res.status_code == 500
    check_error(res.json(), "INTERNAL_ERROR")
    assert mongo_db().surveys.count_documents({}) == mongo_db().rooms.count_documents({}) == 0
    assert env.llm.calls == []
    assert status_of(env, headers, submit(env, headers)) == "built"


def test_ac_005_failed_persona_is_rebuilt_from_saved_answers(make_env, check_error):
    env = make_env([BAD, BAD, BAD, profile()])
    headers = signup(env)
    room_id = submit(env, headers, answers_of(env, "처음 저장한 답"))
    assert status_of(env, headers, room_id) == "failed"
    assert_already_submitted(put(env, headers, answers_of(env, "바꾼 답")), check_error)
    assert build(env, headers, room_id).status_code == 202
    assert status_of(env, headers, room_id) == "built"
    assert "처음 저장한 답" in prompt_of(env.llm.calls[-1])


def test_ac_006_can_submit_once_again_after_rejoining(make_env, check_error):
    env = make_env()
    headers = signup(env)
    submit(env, headers)
    assert env.client.delete(f"{API}/users/me", headers=headers).status_code == 204
    headers = signup(env)
    submit(env, headers)
    assert_already_submitted(put(env, headers, answers_of(env)), check_error)


def test_ac_007_invalid_answers_do_not_use_up_the_submission(make_env, mongo_db, check_error):
    env = make_env()
    headers = signup(env)
    bad = answers_of(env)
    bad.pop(text_id(env))
    for submitted in (False, True):
        before = snapshot(mongo_db())
        res = put(env, headers, bad)
        assert res.status_code == 422
        check_error(res.json(), "VALIDATION_ERROR")
        assert snapshot(mongo_db()) == before
        if not submitted:
            submit(env, headers)


def test_ac_008_oversized_list_answers_are_not_saved(make_env, mongo_db, check_error):
    env = make_env()
    headers = signup(env)
    answers, key = answers_of(env), text_id(env)
    for value in (["가"] * 11, ["가" * 251, "나" * 250]):
        res = put(env, headers, {**answers, key: value})
        assert res.status_code == 422, len(value)
        check_error(res.json(), "VALIDATION_ERROR")
        assert mongo_db().surveys.count_documents({}) == 0
    submit(env, headers, {**answers, key: ["가" * 50] * 10})


@pytest.mark.parametrize("text", ["오늘은 {{기분}}이야", "{{{", "{{시작날짜}}"])
def test_ac_009_braces_in_answers_do_not_block_the_persona(make_env, mongo_db, text):
    env = make_env()
    headers = signup(env)
    room_id = submit(env, headers, answers_of(env, text))
    assert status_of(env, headers, room_id) == "built"
    assert env.client.get(f"{API}/survey", headers=headers).json()["answers"][text_id(env)] == text
    # 고치기 전에 저장돼 failed가 된 방도 build로 살아난다
    mongo_db().rooms.update_one({"_id": ObjectId(room_id)}, {"$set": {"status": "failed"}})
    assert build(env, headers, room_id).status_code == 202
    assert status_of(env, headers, room_id) == "built"


def test_ac_009_braces_in_persona_do_not_block_chat(make_env):
    env = make_env([profile(speech="{{이모티콘}}과 {{{를 쓴다"), '{"reply": "안녕", "evidence_dates": []}'],
                   raise_server_exceptions=False)
    headers = signup(env)
    room_id = submit(env, headers)
    res = env.client.post(f"{API}/rooms/{room_id}/chat", json={"message": "안녕", "mood": "평온"}, headers=headers)
    assert res.status_code == 200, res.text


def test_ac_009_unfilled_template_is_still_an_error():
    from app.core.templates import TemplateError, render_template

    assert "{{" not in render_template("{{답}}", {"답": "{{{{답}}"})
    with pytest.raises(TemplateError):
        render_template("{{답}} {{빠진값}}", {"답": "{{"})


@pytest.mark.parametrize("listed", [False, True])
def test_ac_010_stuck_room_expires_after_five_minutes(make_env, mongo_db, stuck, listed):
    env = make_env()
    headers, other = signup(env), signup(env, "other@example.com")
    room_id, other_id = submit(env, headers), submit(env, other)

    def read():
        if listed:
            return [r["status"] for r in env.client.get(f"{API}/rooms", headers=headers).json()]
        return [status_of(env, headers, room_id)]

    env.clock.advance(minutes=4, seconds=59)
    assert read() == ["building"]
    env.clock.advance(seconds=1)
    assert read() == ["failed"]
    assert mongo_db().rooms.find_one({"_id": ObjectId(room_id)})["status"] == "failed"
    assert mongo_db().rooms.find_one({"_id": ObjectId(other_id)})["status"] == "building"


def test_ac_010_old_room_without_start_time_expires(make_env, mongo_db, stuck):
    env = make_env()
    headers = signup(env)
    room_id = submit(env, headers)
    mongo_db().rooms.update_one({"_id": ObjectId(room_id)}, {"$unset": {"build_started_at": ""}})
    assert status_of(env, headers, room_id) == "failed"


def test_ac_011_stuck_room_is_rebuilt_once(make_env, stuck, check_error):
    env = make_env()
    headers = signup(env)
    room_id = submit(env, headers)
    stuck()  # 이제부터 생성이 정상으로 끝난다
    res = build(env, headers, room_id)
    assert res.status_code == 409
    env.clock.advance(minutes=5)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: build(env, headers, room_id), range(2)))
    assert sorted(r.status_code for r in results) == [202, 409]
    check_error(next(r for r in results if r.status_code == 409).json(), "ROOM_NOT_BUILDABLE")
    assert status_of(env, headers, room_id) == "built"
    assert len(env.llm.calls) == 1


def test_ac_011_time_limit_restarts_with_new_build(make_env, stuck):
    env = make_env()
    headers = signup(env)
    room_id = submit(env, headers)
    env.clock.advance(minutes=5)
    assert build(env, headers, room_id).status_code == 202
    env.clock.advance(minutes=4, seconds=59)
    assert status_of(env, headers, room_id) == "building"
    env.clock.advance(seconds=1)
    assert status_of(env, headers, room_id) == "failed"


def test_ac_012_late_old_build_does_not_overwrite_new_result(make_env, mongo_db):
    class SlowFirst:
        """첫 생성이 답을 받기 전에 제한 시간이 지나고, 그 사이 새 생성이 끝난다."""

        calls = 0

        def complete(self, messages, *, json_mode=False):
            self.calls += 1
            if self.calls > 1:
                return profile(interest="새 결과")
            env.clock.advance(minutes=5)
            room = mongo_db().rooms.find_one()
            self.rebuild = build(env, headers, str(room["_id"])).status_code
            return profile(interest="옛 결과")

    llm = SlowFirst()
    env = make_env(llm=llm)
    headers = signup(env)
    room_id = submit(env, headers)
    assert llm.rebuild == 202 and llm.calls == 2
    room = env.client.get(f"{API}/rooms/{room_id}", headers=headers).json()
    assert (room["status"], room["profile_summary"]) == ("built", "새 결과")
    assert mongo_db().personas.count_documents({}) == 1


def test_ac_013_build_timeout_must_be_positive(monkeypatch):
    from pydantic import ValidationError

    from app.config import Settings

    monkeypatch.delenv("BUILD_TIMEOUT_SECONDS", raising=False)
    assert Settings(_env_file=None).BUILD_TIMEOUT_SECONDS == 300
    for value in (0, -1):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, BUILD_TIMEOUT_SECONDS=value)


def test_ac_014_docs_say_once(make_env):
    op = make_env().client.get("/openapi.json").json()["paths"][f"{API}/survey"]["put"]
    assert "409" in op["responses"]
    assert "SURVEY_ALREADY_SUBMITTED" in json.dumps(op, ensure_ascii=False)
    assert "다시 내면" not in op["description"]
