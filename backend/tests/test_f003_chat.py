"""F-003 대화: 최근 10턴·순서(AC-014), 기록이 남지 않는 경우(AC-015),
F-002 대화·10턴 제한·응답 파싱·에러·기록 삭제 동작(AC-016).

프롬프트 문구(chat_output_instruction.txt 등)는 바뀔 수 있으므로 문구에 의존하지 않고
파일 내용이 그대로 들어갔는지, 자리표시자가 모두 채워졌는지만 본다.
DB 확인·조작은 동기 pymongo 클라이언트(mongo_db)로 한다.
"""

import json
import re
from datetime import timedelta
from pathlib import Path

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



def chat_calls(llm):
    """대화 호출 (system 메시지가 있는 요청)."""
    return [c for c in llm.calls if is_chat_call(c)]


REPO_ROOT = Path(__file__).resolve().parents[2]
CHAT_PROMPT_PATH = REPO_ROOT / "prompts" / "chat_prompt.txt"  # 원문 (core/prompts 사본과 같아야 함)
OUTPUT_INSTRUCTION_PATH = REPO_ROOT / "backend" / "app" / "core" / "prompts" / "chat_output_instruction.txt"


def rendered_prompt_pattern(template):
    """chat_prompt.txt의 고정 문구는 그대로, 자리표시자는 아무 값이나 받는 정규식.

    같은 자리표시자가 두 번 나오면 같은 값이어야 한다.
    """
    parts = re.split(r"\{\{([^{}]+)\}\}", template)
    pattern = "^"
    seen = set()
    for i, part in enumerate(parts):
        if i % 2 == 0:
            pattern += re.escape(part)
        elif part in seen:
            pattern += f"(?P={part})"
        else:
            seen.add(part)
            pattern += f"(?P<{part}>.*?)"
    return re.compile(pattern, re.DOTALL)


def history_of(env, headers, room_id):
    res = env.client.get(f"{PREFIX}/rooms/{room_id}/chat", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def message_count(db, room_id=None):
    flt = {} if room_id is None else {"room_id": oid(room_id)}
    return db["chat_messages"].count_documents(flt)


# ---------------------------------------------------------------------------
# AC-014
# ---------------------------------------------------------------------------

# AC-014: 12턴 뒤 13번째 메시지에는 system 1 + 최근 10턴(20) + 새 메시지 1 = 22개를 저장 순서대로 보내고,
#         기록 조회는 26개를 보낸 순서대로(사용자·답 번갈아) 돌려준다
def test_ac_014_last_10_turns_in_order(make_env, mongo_db):
    replies = [reply_json(f"답{i}") for i in range(1, 14)]
    env = make_env([profile_json("A"), *replies])
    headers, room_id, _ = user_with_room(env)
    for i in range(1, 14):
        res = chat(env, headers, room_id, f"질문{i}")
        assert res.status_code == 200, (i, res.text)
        assert res.json()["reply"] == f"답{i}"

    calls = chat_calls(env.llm)
    assert len(calls) == 13
    assert [m["role"] for m in calls[0]["messages"]] == ["system", "user"]
    last = calls[12]["messages"]
    assert len(last) == 22
    assert last[0]["role"] == "system"
    expected = []
    for i in range(3, 13):  # 3~12턴
        expected += [("user", f"질문{i}"), ("assistant", f"답{i}")]
    assert [(m["role"], m["content"]) for m in last[1:21]] == expected
    assert (last[21]["role"], last[21]["content"]) == ("user", "질문13")

    history = history_of(env, headers, room_id)
    assert len(history) == 26
    full = []
    for i in range(1, 14):
        full += [("user", f"질문{i}"), ("assistant", f"답{i}")]
    assert [(m["role"], m["content"]) for m in history] == full
    assert all(isinstance(m["id"], str) and OBJECT_ID_RE.match(m["id"]) for m in history)
    assert len({m["id"] for m in history}) == 26
    assert message_count(mongo_db(), room_id) == 26


# AC-014 (경계값): 정확히 10턴 뒤(11번째)도 22개, 9턴 뒤(10번째)는 20개다
def test_ac_014_boundary_at_10_turns(make_env):
    replies = [reply_json(f"답{i}") for i in range(1, 12)]
    env = make_env([profile_json("A"), *replies])
    headers, room_id, _ = user_with_room(env)
    for i in range(1, 12):
        assert chat(env, headers, room_id, f"질문{i}").status_code == 200
    calls = chat_calls(env.llm)
    assert len(calls[9]["messages"]) == 20
    assert len(calls[10]["messages"]) == 22
    assert calls[10]["messages"][1]["content"] == "질문1"


# AC-014: 한 턴의 두 메시지는 chat_messages 문서 2개(user 다음 assistant)로 저장되고 room_id는 ObjectId다
def test_ac_014_turn_saved_as_two_documents(make_env, mongo_db):
    from bson import ObjectId

    env = make_env([profile_json("A"), reply_json("응 좋아")])
    headers, room_id, _ = user_with_room(env)
    assert chat(env, headers, room_id, "기분 어때?", mood="기쁨").status_code == 200
    docs = list(mongo_db()["chat_messages"].find({"room_id": oid(room_id)}).sort([("created_at", 1), ("_id", 1)]))
    assert [(d["role"], d["content"]) for d in docs] == [("user", "기분 어때?"), ("assistant", "응 좋아")]
    assert all(isinstance(d["room_id"], ObjectId) for d in docs)
    assert docs[0]["mood"] == "기쁨"


# ---------------------------------------------------------------------------
# AC-015
# ---------------------------------------------------------------------------

# AC-015 (실패 경로): built가 아닌 방은 409 ROOM_NOT_READY이고 chat_messages 문서 수가 그대로다
@pytest.mark.parametrize("status", ["failed", "building"])
def test_ac_015_room_not_ready_saves_nothing(make_env, mongo_db, check_error, status):
    env = make_env([profile_json("A")])
    headers, room_id, _ = user_with_room(env)
    db = mongo_db()
    set_room_status(db, room_id, status)
    before = message_count(db)
    res = chat(env, headers, room_id, "안녕")
    assert res.status_code == 409
    check_error(res.json(), "ROOM_NOT_READY")
    assert message_count(db) == before
    assert chat_calls(env.llm) == []


# AC-015 (실패 경로): 다른 사용자의 방은 404 NOT_FOUND이고 chat_messages 문서 수가 그대로다
def test_ac_015_others_room_saves_nothing(make_env, mongo_db, check_error):
    env = make_env([profile_json("A"), reply_json("주인의 답")])
    owner, room_id, _ = user_with_room(env, email="owner@example.com")
    assert chat(env, owner, room_id, "주인의 질문").status_code == 200
    other = bearer(signup(env.client, email="other@example.com")["access_token"])
    db = mongo_db()
    before = message_count(db)
    res = chat(env, other, room_id, "남의 방에 말 걸기")
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")
    assert message_count(db) == before == 2


# AC-015 (실패 경로): LLM 호출이 실패하면 502 LLM_ERROR이고 chat_messages 문서 수가 그대로다
def test_ac_015_llm_error_saves_nothing(make_env, mongo_db, check_error):
    from app.adapters.llm.base import LLMError

    env = make_env([profile_json("A"), LLMError("호출 실패")])
    headers, room_id, _ = user_with_room(env)
    db = mongo_db()
    before = message_count(db)
    res = chat(env, headers, room_id, "비밀스러운 질문 내용")
    assert res.status_code == 502
    check_error(res.json(), "LLM_ERROR")
    assert "비밀스러운 질문 내용" not in res.text
    assert len(chat_calls(env.llm)) == 1
    assert message_count(db) == before == 0


# AC-015: 가짜 LLM이 답을 돌려주기 직전에 같은 방 대화를 초기화하면, 그 대화 요청은 409 ROOM_NOT_READY이고
#         초기화 뒤 chat_messages 문서가 0개다 (초기화 뒤 늦게 온 답이 저장되지 않는다)
def test_ac_015_reset_during_llm_call_saves_nothing(make_env, mongo_db, check_error):
    from app.adapters.llm.fake import FakeLLM

    class ResetDuringReply(FakeLLM):
        """대화 호출 안에서 DELETE /rooms/{id}/chat을 실행한 뒤 답을 돌려주는 가짜 LLM."""

        def __init__(self, responses):
            super().__init__(responses)
            self.client = None
            self.target = None
            self.reset_status = None

        def complete(self, messages, *, json_mode=False):
            value = super().complete(messages, json_mode=json_mode)
            if self.target is not None and any(m.get("role") == "system" for m in messages):
                room_id, headers = self.target
                self.target = None
                self.reset_status = self.client.delete(f"{PREFIX}/rooms/{room_id}/chat", headers=headers).status_code
            return value

    llm = ResetDuringReply([profile_json("A"), reply_json("첫 답"), reply_json("초기화 뒤 늦게 온 답")])
    env = make_env(llm=llm)
    llm.client = env.client
    headers, room_id, _ = user_with_room(env)
    assert chat(env, headers, room_id, "첫 질문").status_code == 200
    db = mongo_db()
    assert message_count(db, room_id) == 2

    llm.target = (room_id, headers)
    res = chat(env, headers, room_id, "초기화와 겹치는 질문")
    assert llm.reset_status == 204, "LLM 호출 안의 대화 초기화가 성공하지 않음"
    assert res.status_code == 409, res.text
    check_error(res.json(), "ROOM_NOT_READY")
    assert message_count(db, room_id) == 0
    assert history_of(env, headers, room_id) == []
    # 방은 그대로 built이고 다음 대화는 정상 저장된다
    assert env.client.get(f"{PREFIX}/rooms/{room_id}", headers=headers).json()["status"] == "built"
    assert chat(env, headers, room_id, "다시 시작").status_code == 200
    assert message_count(db, room_id) == 2


# ---------------------------------------------------------------------------
# AC-016: F-002 대화·응답 파싱·에러·기록 삭제 동작이 MongoDB에서 그대로 통과한다
# ---------------------------------------------------------------------------

# AC-016: built 설문 방에 메시지를 보내면 200과 {reply, evidence: []}, 기록에 사용자 메시지와 답이 순서대로 남는다
def test_ac_016_chat_reply_and_history(make_env):
    env = make_env([profile_json("A"), reply_json("응 그날 진짜 좋았어 ㅋㅋ")])
    headers, room_id, _ = user_with_room(env)
    res = chat(env, headers, room_id, "그때 뭐 했어?", mood="기쁨")
    assert res.status_code == 200, res.text
    assert res.json() == {"reply": "응 그날 진짜 좋았어 ㅋㅋ", "evidence": []}
    history = history_of(env, headers, room_id)
    assert [(m["role"], m["content"]) for m in history] == [
        ("user", "그때 뭐 했어?"),
        ("assistant", "응 그날 진짜 좋았어 ㅋㅋ"),
    ]
    assert history[0]["mood"] == "기쁨"
    assert all(m["evidence"] == [] for m in history)
    assert history[0]["id"] != history[1]["id"]
    assert all(OBJECT_ID_RE.match(m["id"]) for m in history)


# AC-016: system 메시지는 채운 chat_prompt.txt로 시작, {{ 없음, chat_output_instruction.txt 내용 그대로 포함
def test_ac_016_system_prompt_composition(make_env):
    env = make_env([profile_json("A"), reply_json("응")])
    survey_day = env.clock().date()
    tokens = signup(env.client)
    headers = bearer(tokens["access_token"])
    room_id = submit_survey(env.client, headers, make_answers(env.client))

    # 설문 다음 날 대화한다. access 토큰이 만료되므로 다시 로그인한다.
    env.clock.advance(days=1)
    res = env.client.post(f"{PREFIX}/auth/login", json={"email": "me@example.com", "password": PASSWORD})
    assert res.status_code == 200, res.text
    headers = bearer(res.json()["access_token"])
    assert chat(env, headers, room_id, "오늘 기분 어때?", mood="불안").status_code == 200

    calls = chat_calls(env.llm)
    assert len(calls) == 1
    messages = calls[0]["messages"]
    assert messages[0]["role"] == "system"
    assert sum(1 for m in messages if m["role"] == "system") == 1
    assert messages[-1] == {"role": "user", "content": "오늘 기분 어때?"}
    system = messages[0]["content"]
    assert "{{" not in system

    match = rendered_prompt_pattern(CHAT_PROMPT_PATH.read_text(encoding="utf-8")).match(system)
    assert match, "system 메시지가 채운 chat_prompt.txt로 시작하지 않음"
    assert match.group("시작날짜") == survey_day.isoformat()
    assert match.group("끝날짜") == survey_day.isoformat()
    assert (survey_day + timedelta(days=1)).isoformat() in match.group("현재날짜")
    assert match.group("선택한_감정") == "불안"
    assert make_profile("A")["기본_성향"]["말투"]["설명"] in match.group("프로필_기본_성향")
    instruction = OUTPUT_INSTRUCTION_PATH.read_text(encoding="utf-8").strip()
    assert instruction, "chat_output_instruction.txt가 비어 있음"
    assert instruction in system[match.end():]


# AC-016: 대화 중 기분을 바꾸면 그 메시지의 system 프롬프트에 새 기분이 들어간다
def test_ac_016_mood_per_message(make_env):
    env = make_env([profile_json("A"), reply_json("하나"), reply_json("둘")])
    headers, room_id, _ = user_with_room(env)
    assert chat(env, headers, room_id, "첫 질문", mood="기쁨").status_code == 200
    assert chat(env, headers, room_id, "두 번째 질문", mood="슬픔").status_code == 200
    pattern = rendered_prompt_pattern(CHAT_PROMPT_PATH.read_text(encoding="utf-8"))
    moods = [pattern.match(c["messages"][0]["content"]).group("선택한_감정") for c in chat_calls(env.llm)]
    assert moods == ["기쁨", "슬픔"]
    assert [m["mood"] for m in history_of(env, headers, room_id) if m["role"] == "user"] == ["기쁨", "슬픔"]


# AC-016 (실패 경로): 감정 목록 밖의 mood나 빈 메시지는 422이고 기록이 남지 않는다
@pytest.mark.parametrize("body", [{"message": "안녕", "mood": "신남"}, {"message": "", "mood": "평온"}])
def test_ac_016_invalid_chat_body(make_env, mongo_db, check_error, body):
    env = make_env([profile_json("A")])
    headers, room_id, _ = user_with_room(env)
    res = env.client.post(f"{PREFIX}/rooms/{room_id}/chat", json=body, headers=headers)
    assert res.status_code == 422
    check_error(res.json(), "VALIDATION_ERROR")
    assert history_of(env, headers, room_id) == []
    assert message_count(mongo_db(), room_id) == 0
    assert chat_calls(env.llm) == []


# AC-016: LLM 응답이 JSON이 아니면 응답 전체(앞뒤 공백 제거)가 reply이고 근거는 빈 목록
def test_ac_016_non_json_reply(make_env):
    env = make_env([profile_json("A"), "  그냥 평범한 문장으로 답할게 ㅋㅋ \n"])
    headers, room_id, _ = user_with_room(env)
    res = chat(env, headers, room_id, "안녕")
    assert res.status_code == 200, res.text
    assert res.json() == {"reply": "그냥 평범한 문장으로 답할게 ㅋㅋ", "evidence": []}
    history = history_of(env, headers, room_id)
    assert history[-1]["role"] == "assistant"
    assert history[-1]["content"] == "그냥 평범한 문장으로 답할게 ㅋㅋ"
    assert history[-1]["evidence"] == []


# AC-016: 방에 없는 날짜는 버려진다 (설문 방에는 일기가 없으므로 설문일이어도 근거가 없다)
def test_ac_016_unknown_dates_dropped(make_env):
    env = make_env([profile_json("A")])
    survey_day = env.clock().date().isoformat()
    env.llm.responses.append(reply_json("그날 기억나", [survey_day, "2025-12-25", "날짜아님"]))
    headers, room_id, _ = user_with_room(env)
    res = chat(env, headers, room_id, "크리스마스 기억나?")
    assert res.status_code == 200, res.text
    assert res.json() == {"reply": "그날 기억나", "evidence": []}
    assert history_of(env, headers, room_id)[-1]["evidence"] == []


# AC-016: parse_reply는 JSON이면 방에 있는 날짜만 순서를 지켜 중복 없이 남긴다
def test_ac_016_parse_reply_filters_dates():
    from app.core.chat import parse_reply

    raw = json.dumps({"reply": "응", "evidence_dates": ["2026-01-09", "2026-01-02", "2025-01-01", "2026-01-09"]})
    assert parse_reply(raw, {"2026-01-02", "2026-01-09"}) == ("응", ["2026-01-09", "2026-01-02"])
    assert parse_reply(raw, set()) == ("응", [])


# AC-016 (실패 경로): JSON이 아니거나 reply가 문자열이 아니면 (원문 strip, [])
@pytest.mark.parametrize(
    "raw",
    ["  그냥 글 \n", '{"reply": 123, "evidence_dates": ["2026-01-02"]}', '["2026-01-02"]', '{"evidence_dates": []}'],
    ids=["text", "reply-not-str", "array", "no-reply"],
)
def test_ac_016_parse_reply_fallback(raw):
    from app.core.chat import parse_reply

    assert parse_reply(raw, {"2026-01-02"}) == (raw.strip(), [])


# AC-016: evidence_dates가 목록이 아니어도 실패하지 않고 근거는 빈 목록
def test_ac_016_parse_reply_bad_dates_field():
    from app.core.chat import parse_reply

    raw = json.dumps({"reply": "응", "evidence_dates": "2026-01-02"})
    reply, dates = parse_reply(raw, {"2026-01-02"})
    assert reply == "응"
    assert dates == []


# AC-016 (실패 경로): 생성이 실패한 방(failed)은 409 ROOM_NOT_READY이고 기록이 남지 않는다
def test_ac_016_failed_build_room_not_ready(make_env, mongo_db, check_error):
    env = make_env(["JSON 아님"])
    headers, room_id, _ = user_with_room(env)
    res = chat(env, headers, room_id, "안녕")
    assert res.status_code == 409
    check_error(res.json(), "ROOM_NOT_READY")
    assert message_count(mongo_db(), room_id) == 0


# AC-016 (실패 경로): 다른 사용자의 방은 대화·기록 조회·삭제·방 조회 모두 404 NOT_FOUND이고 목록에도 없다
def test_ac_016_others_room_not_found(make_env, mongo_db, check_error):
    env = make_env([profile_json("A")])
    owner, room_id, _ = user_with_room(env, email="owner@example.com")
    other = bearer(signup(env.client, email="other@example.com")["access_token"])
    res = chat(env, other, room_id, "남의 방에 말 걸기")
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")
    for method in ("GET", "DELETE"):
        r = env.client.request(method, f"{PREFIX}/rooms/{room_id}/chat", headers=other)
        assert r.status_code == 404, method
        check_error(r.json(), "NOT_FOUND")
    assert env.client.get(f"{PREFIX}/rooms/{room_id}", headers=other).status_code == 404
    assert env.client.get(f"{PREFIX}/rooms", headers=other).json() == []
    assert message_count(mongo_db()) == 0
    assert history_of(env, owner, room_id) == []
    assert chat_calls(env.llm) == []


# AC-016 (실패 경로): 없는 방(형식은 맞는 ObjectId)은 404 NOT_FOUND
def test_ac_016_missing_room_not_found(make_env, mongo_db, check_error):
    env = make_env([profile_json("A")])
    headers, _, _ = user_with_room(env)
    res = chat(env, headers, new_oid_hex(), "안녕")
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")
    assert message_count(mongo_db()) == 0


# AC-016: LLM 실패 뒤 다시 성공하면 그 대화만 기록되고, 실패한 질문은 이력으로 보내지 않는다
def test_ac_016_llm_error_then_success(make_env):
    from app.adapters.llm.base import LLMError

    env = make_env([profile_json("A"), LLMError("호출 실패"), reply_json("이번엔 됐다")])
    headers, room_id, _ = user_with_room(env)
    assert chat(env, headers, room_id, "실패할 질문").status_code == 502
    assert env.client.get(f"{PREFIX}/rooms/{room_id}", headers=headers).json()["status"] == "built"
    assert chat(env, headers, room_id, "성공할 질문").status_code == 200
    history = history_of(env, headers, room_id)
    assert [(m["role"], m["content"]) for m in history] == [("user", "성공할 질문"), ("assistant", "이번엔 됐다")]
    assert [m["content"] for m in chat_calls(env.llm)[1]["messages"][1:]] == ["성공할 질문"]


# AC-016: DELETE /rooms/{id}/chat은 204, 이후 기록은 빈 목록이고 방과 프로필은 그대로, 다음 대화에 이전 턴이 안 간다
def test_ac_016_reset_chat(make_env, mongo_db):
    env = make_env([profile_json("A"), reply_json("하나"), reply_json("둘"), reply_json("셋")])
    headers, room_id, _ = user_with_room(env)
    assert chat(env, headers, room_id, "첫 질문").status_code == 200
    assert chat(env, headers, room_id, "둘째 질문").status_code == 200
    db = mongo_db()
    room_before = env.client.get(f"{PREFIX}/rooms/{room_id}", headers=headers).json()
    profile_before = get_persona_profile(db, room_id)

    res = env.client.delete(f"{PREFIX}/rooms/{room_id}/chat", headers=headers)
    assert res.status_code == 204, res.text
    assert res.content == b""
    assert history_of(env, headers, room_id) == []
    assert message_count(db, room_id) == 0
    assert env.client.get(f"{PREFIX}/rooms/{room_id}", headers=headers).json() == room_before
    assert get_persona_profile(db, room_id) == profile_before

    assert chat(env, headers, room_id, "새 질문").status_code == 200
    assert [m["role"] for m in chat_calls(env.llm)[-1]["messages"]] == ["system", "user"]


# AC-016 (실패 경로): 다른 사용자는 기록을 지울 수 없고 소유자의 기록은 그대로다
def test_ac_016_reset_others_room_forbidden(make_env, check_error):
    env = make_env([profile_json("A"), reply_json("하나")])
    owner, room_id, _ = user_with_room(env, email="owner@example.com")
    assert chat(env, owner, room_id, "질문").status_code == 200
    other = bearer(signup(env.client, email="other@example.com")["access_token"])
    res = env.client.delete(f"{PREFIX}/rooms/{room_id}/chat", headers=other)
    assert res.status_code == 404
    check_error(res.json(), "NOT_FOUND")
    assert len(history_of(env, owner, room_id)) == 2


# AC-016: 기록이 없어도 지우기는 204다
def test_ac_016_reset_empty_history(make_env):
    env = make_env([profile_json("A")])
    headers, room_id, _ = user_with_room(env)
    assert env.client.delete(f"{PREFIX}/rooms/{room_id}/chat", headers=headers).status_code == 204
    assert history_of(env, headers, room_id) == []
