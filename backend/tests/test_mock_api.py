"""AC-006(OpenAPI 노출), AC-007(목 응답 스키마·상태 코드·X-Mock), AC-008(핵심 응답 모양).

2단계(F-002) 갱신: auth·users·survey·rooms·meta가 실제 구현으로 바뀌었다.
- 실제 구현 경로는 X-Mock 헤더가 없어야 하고, 목으로 남은 경로(일기·미디어·커플·공유)만 X-Mock: true다.
  상태 코드·응답 스키마 검증은 모든 경로에서 그대로 한다.
- 실제 데이터가 필요한 경로는 준비 데이터를 만든다: 설문을 내서 방을 만들고(rooms/{id}, survey),
  refresh·logout은 로그인해서 받은 실제 refresh 토큰을, signup은 고정 사용자와 다른 이메일을 쓴다.
  build(202)는 ready·failed 방에서만 되므로 방을 failed로 바꾼 뒤 호출한다.
- 설문 방의 근거는 항상 빈 목록(F-002 spec)이라 대화 응답의 "근거 예시가 비어 있지 않다"는 기대는
  OpenAPI의 Evidence 모양 검증으로 바꿨다.
"""

import re
from datetime import date, datetime

import pytest

PREFIX = "/api/v1"

# §5 (design.md 표)의 /api/v1 경로 29개 + 루트 /health = 30개
API_ROUTES = [
    ("POST", "/auth/signup"),
    ("POST", "/auth/login"),
    ("POST", "/auth/refresh"),
    ("POST", "/auth/logout"),
    ("DELETE", "/users/me"),
    ("GET", "/meta"),
    ("PUT", "/survey"),
    ("GET", "/survey"),
    ("PUT", "/diaries/{date}"),
    ("GET", "/diaries"),
    ("GET", "/diaries/{date}"),
    ("DELETE", "/diaries/{date}"),
    ("POST", "/media"),
    ("GET", "/media/{id}"),
    ("POST", "/media/{id}/transcribe"),
    ("GET", "/rooms"),
    ("GET", "/rooms/{id}"),
    ("POST", "/rooms/{id}/build"),
    ("POST", "/rooms/{id}/chat"),
    ("GET", "/rooms/{id}/chat"),
    ("DELETE", "/rooms/{id}/chat"),
    ("POST", "/couple/invites"),
    ("POST", "/couple/accept"),
    ("GET", "/couple"),
    ("DELETE", "/couple"),
    ("PUT", "/diaries/{date}/share"),
    ("DELETE", "/diaries/{date}/share"),
    ("GET", "/shares/inbox"),
    ("GET", "/shares/mine"),
]

ALL_ROUTES = [("GET", "/health")] + [(m, PREFIX + p) for m, p in API_ROUTES]

DIARY_BODY = {
    "content": "오늘은 아침 일찍 일어나 산책을 했다.",
    "emotion": "기쁨",
    "emotion_reason": "날씨",
    "source": "text",
    "media_ids": [],
}
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f"
    b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)

# (메서드, OpenAPI 경로, 실제 호출 경로, 요청 인자, 기대 상태, 본문 종류)
# 본문 종류: json = 응답 스키마 검증, empty = 본문 없음, png = image/png 바이트
# 2단계: 요청 인자가 REFRESH/SURVEY이면 테스트 안에서 실제 refresh 토큰·올바른 설문 답으로 만든다.
#        실제 호출 경로의 {room_id}는 미리 만든 설문 방 id로 채운다.
REFRESH = "REFRESH"
SURVEY = "SURVEY"
CASES = [
    ("POST", "/auth/signup", "/auth/signup",
     {"json": {"email": "new@example.com", "password": "password123", "nickname": "하루"}}, 201, "json"),
    ("POST", "/auth/login", "/auth/login",
     {"json": {"email": "a@example.com", "password": "password123"}}, 200, "json"),
    ("POST", "/auth/refresh", "/auth/refresh", REFRESH, 200, "json"),
    ("POST", "/auth/logout", "/auth/logout", REFRESH, 204, "empty"),
    ("DELETE", "/users/me", "/users/me", {}, 204, "empty"),
    ("GET", "/meta", "/meta", {}, 200, "json"),
    ("PUT", "/survey", "/survey", SURVEY, 200, "json"),
    ("GET", "/survey", "/survey", {}, 200, "json"),
    ("PUT", "/diaries/{date}", "/diaries/2026-01-15", {"json": DIARY_BODY}, 200, "json"),
    ("GET", "/diaries", "/diaries", {"params": {"from": "2026-01-01", "to": "2026-01-31"}}, 200, "json"),
    ("GET", "/diaries/{date}", "/diaries/2026-01-15", {}, 200, "json"),
    ("DELETE", "/diaries/{date}", "/diaries/2026-01-15", {}, 204, "empty"),
    ("POST", "/media", "/media",
     {"files": {"file": ("a.png", PNG_BYTES, "image/png")}, "data": {"kind": "photo"}}, 201, "json"),
    ("GET", "/media/{id}", "/media/1", {}, 200, "png"),
    ("POST", "/media/{id}/transcribe", "/media/1/transcribe", {}, 200, "json"),
    ("GET", "/rooms", "/rooms", {}, 200, "json"),
    ("GET", "/rooms/{id}", "/rooms/{room_id}", {}, 200, "json"),
    ("POST", "/rooms/{id}/build", "/rooms/{room_id}/build", {}, 202, "json"),
    ("POST", "/rooms/{id}/chat", "/rooms/{room_id}/chat",
     {"json": {"message": "요즘 어때?", "mood": "평온"}}, 200, "json"),
    ("GET", "/rooms/{id}/chat", "/rooms/{room_id}/chat", {}, 200, "json"),
    ("DELETE", "/rooms/{id}/chat", "/rooms/{room_id}/chat", {}, 204, "empty"),
    ("POST", "/couple/invites", "/couple/invites", {}, 201, "json"),
    ("POST", "/couple/accept", "/couple/accept", {"json": {"code": "ABCD1234"}}, 200, "json"),
    ("GET", "/couple", "/couple", {}, 200, "json"),
    ("DELETE", "/couple", "/couple", {}, 204, "empty"),
    ("PUT", "/diaries/{date}/share", "/diaries/2026-01-15/share", {"json": {"media_ids": [1]}}, 200, "json"),
    ("DELETE", "/diaries/{date}/share", "/diaries/2026-01-15/share", {}, 204, "empty"),
    ("GET", "/shares/inbox", "/shares/inbox", {}, 200, "json"),
    ("GET", "/shares/mine", "/shares/mine", {}, 200, "json"),
]

ROOM_STATUSES = {"collecting", "ready", "building", "built", "failed"}

# 2단계: 실제 구현으로 바뀐 경로 (X-Mock 없음). 나머지(일기·미디어·커플·공유)는 목으로 남는다.
REAL_PATH_PREFIXES = ("/auth/", "/users/", "/meta", "/survey", "/rooms")


def _is_real(oapi_path):
    return oapi_path.startswith(REAL_PATH_PREFIXES)


def _set_room_status(client, room_id, status):
    """준비 데이터: 방 상태를 직접 바꾼다 (build 202는 ready·failed 방에서만 가능).

    F-003: 앱 설정의 MongoDB URI·DB에 동기 MongoClient로 접속해 방 문서를 바꾼다.
    """
    from bson import ObjectId
    from pymongo import MongoClient

    settings = client.app.state.settings
    mongo = MongoClient(settings.MONGODB_URI, serverSelectionTimeoutMS=3000)
    try:
        rooms = mongo[settings.MONGODB_DB]["rooms"]
        result = rooms.update_one({"_id": ObjectId(room_id)}, {"$set": {"status": status}})
        assert result.matched_count == 1, f"방 문서 없음: {room_id}"
    finally:
        mongo.close()
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------------------
# OpenAPI 스키마 간이 검증기 (jsonschema 없이 $ref/type/required/properties/items/enum/anyOf/nullable)
# ---------------------------------------------------------------------------

def _resolve(spec, schema):
    while isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        assert ref.startswith("#/"), f"외부 $ref는 지원하지 않음: {ref}"
        node = spec
        for part in ref[2:].split("/"):
            node = node[part]
        schema = node
    return schema


def _type_ok(value, t):
    if t == "null":
        return value is None
    if t == "boolean":
        return isinstance(value, bool)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "string":
        return isinstance(value, str)
    if t == "array":
        return isinstance(value, list)
    if t == "object":
        return isinstance(value, dict)
    return True


def _format_ok(value, fmt):
    if not isinstance(value, str):
        return True
    try:
        if fmt == "date":
            date.fromisoformat(value)
        elif fmt == "date-time":
            datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def validate(spec, schema, value, path="$"):
    """value가 schema를 따르지 않으면 AssertionError."""
    schema = _resolve(spec, schema)
    if not schema:
        return
    if schema.get("nullable") and value is None:
        return
    for key in ("anyOf", "oneOf"):
        if key in schema:
            errors = []
            for sub in schema[key]:
                try:
                    validate(spec, sub, value, path)
                    break
                except AssertionError as e:
                    errors.append(str(e))
            else:
                raise AssertionError(f"{path}: {key} 어느 것도 맞지 않음: {errors}")
    for sub in schema.get("allOf", []):
        validate(spec, sub, value, path)
    if "const" in schema:
        assert value == schema["const"], f"{path}: const {schema['const']!r} != {value!r}"
    if "enum" in schema:
        assert value in schema["enum"], f"{path}: {value!r} not in {schema['enum']}"
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        assert any(_type_ok(value, x) for x in types), f"{path}: 타입 {types} 아님: {value!r}"
    if "format" in schema:
        assert _format_ok(value, schema["format"]), f"{path}: 형식 {schema['format']} 아님: {value!r}"
    if isinstance(value, dict):
        for req in schema.get("required", []):
            assert req in value, f"{path}: 필수 필드 {req} 없음"
        for name, sub in schema.get("properties", {}).items():
            if name in value:
                validate(spec, sub, value[name], f"{path}.{name}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            validate(spec, schema["items"], item, f"{path}[{i}]")


def _operation(spec, method, path):
    paths = spec.get("paths", {})
    assert path in paths, f"OpenAPI에 경로 없음: {path}"
    op = paths[path].get(method.lower())
    assert op is not None, f"OpenAPI에 {method} {path} 없음"
    return op


def _response_schema(spec, op, status):
    responses = op.get("responses", {})
    assert str(status) in responses, f"문서화된 응답에 {status} 없음: {list(responses)}"
    content = responses[str(status)].get("content", {})
    assert "application/json" in content, f"{status} 응답에 application/json 스키마 없음"
    schema = content["application/json"].get("schema") or {}
    # 응답 모델이 선언돼 있어야 한다 (빈 스키마 {} 는 계약이 아니다)
    assert any(k in schema for k in ("$ref", "type", "anyOf", "oneOf", "allOf")), (
        f"응답 스키마가 선언되지 않음: {schema}"
    )
    return schema


# ---------------------------------------------------------------------------
# AC-006
# ---------------------------------------------------------------------------

# AC-006: 목록이 design.md §5 표와 같은 30개 (메서드, 경로) 조합이다 (테스트 자체 점검)
def test_ac_006_route_list_has_30_entries(make_client):
    assert len(ALL_ROUTES) == 30
    assert len(set(ALL_ROUTES)) == 30
    # AC-007 호출 표도 같은 29개 /api/v1 경로를 빠짐없이 덮는다
    assert {(c[0], c[1]) for c in CASES} == set(API_ROUTES)
    client = make_client()
    assert client.get("/openapi.json").status_code == 200


# AC-006: /docs는 200이다
def test_ac_006_docs_page(make_client):
    client = make_client()
    res = client.get("/docs")
    assert res.status_code == 200
    assert "text/html" in res.headers.get("content-type", "")


# AC-006: OpenAPI에 §5의 모든 (메서드, 경로)가 /api/v1 접두사로 있다
@pytest.mark.parametrize("method,path", API_ROUTES, ids=[f"{m} {p}" for m, p in API_ROUTES])
def test_ac_006_route_in_openapi(make_client, method, path):
    client = make_client()
    spec = client.get("/openapi.json").json()
    full = PREFIX + path
    assert full in spec.get("paths", {}), f"OpenAPI에 {full} 없음"
    assert method.lower() in spec["paths"][full], f"OpenAPI에 {method} {full} 없음"


# AC-006 (실패 경로): 접두사 없는 경로로는 노출하지 않는다
def test_ac_006_no_unprefixed_duplicates(make_client):
    client = make_client()
    spec = client.get("/openapi.json").json()
    paths = spec.get("paths", {})
    assert paths, "OpenAPI paths가 비어 있음"
    for _, path in API_ROUTES:
        assert path not in paths, f"/api/v1 없이 노출됨: {path}"


# ---------------------------------------------------------------------------
# AC-007
# ---------------------------------------------------------------------------

# AC-007: 각 경로가 문서화된 성공 상태 코드와 선언된 응답 스키마를 따르는 본문을 돌려준다.
#         2단계: 목으로 남은 경로만 X-Mock: true이고, 실제 구현 경로에는 X-Mock이 없다.
@pytest.mark.parametrize(
    "method,oapi_path,real_path,kwargs,status,kind",
    CASES,
    ids=[f"{c[0]} {c[1]}" for c in CASES],
)
def test_ac_007_mock_response_contract(
    make_client, auth_headers, make_survey_room, login_tokens, valid_survey_answers,
    method, oapi_path, real_path, kwargs, status, kind
):
    client = make_client()
    spec = client.get("/openapi.json").json()
    op = _operation(spec, method, PREFIX + oapi_path)

    # 2단계 준비 데이터: 설문 방을 만들고, 실제 refresh 토큰·올바른 설문 답을 쓴다
    # F-005: 설문은 한 번만 낼 수 있으므로 설문 제출 사례는 방을 미리 만들지 않는다
    room_id = None if kwargs == SURVEY else make_survey_room(client, auth_headers)
    if kwargs == REFRESH:
        kwargs = {"json": {"refresh_token": login_tokens(client)["refresh_token"]}}
    elif kwargs == SURVEY:
        kwargs = {"json": {"answers": valid_survey_answers(client)}}
    if oapi_path == "/rooms/{id}/build":
        _set_room_status(client, room_id, "failed")

    res = client.request(method, PREFIX + real_path.format(room_id=room_id), headers=auth_headers, **kwargs)
    assert res.status_code == status, res.text
    assert str(status) in op.get("responses", {}), "성공 상태 코드가 OpenAPI에 문서화되지 않음"
    if _is_real(oapi_path):
        assert "X-Mock" not in res.headers, "실제 구현 경로에 X-Mock이 붙음"
    else:
        assert res.headers.get("X-Mock") == "true"

    if kind == "empty":
        assert res.content == b""
    elif kind == "png":
        assert res.headers.get("content-type", "").startswith("image/png")
        assert res.content.startswith(b"\x89PNG")
    else:
        schema = _response_schema(spec, op, status)
        validate(spec, schema, res.json())


# AC-007: /health는 목이 아니므로 X-Mock 헤더가 없다 (design.md)
def test_ac_007_health_is_not_mock(make_client):
    client = make_client()
    res = client.get("/health")
    assert res.status_code == 200
    assert "X-Mock" not in res.headers


# AC-007 (실패 경로): 에러 응답에는 X-Mock 헤더를 붙이지 않는다 (design.md)
def test_ac_007_error_response_has_no_mock_header(make_client):
    client = make_client()
    res = client.get("/api/v1/rooms")  # 헤더 없음 → 401
    assert res.status_code == 401
    assert "X-Mock" not in res.headers


# AC-007: 검증기 자체 점검 — 스키마를 어기는 본문은 거부한다
#         F-003: 방 id가 문자열 계약이 되었으므로, 유효한 방 응답에서 id만 정수로 바꿔 위반을 잡는지 본다
def test_ac_007_validator_rejects_wrong_body(make_client, auth_headers, make_survey_room):
    client = make_client()
    spec = client.get("/openapi.json").json()
    op = _operation(spec, "GET", PREFIX + "/rooms/{id}")
    schema = _response_schema(spec, op, 200)
    room_id = make_survey_room(client, auth_headers)
    res = client.get(f"{PREFIX}/rooms/{room_id}", headers=auth_headers)
    assert res.status_code == 200, res.text
    room = res.json()
    validate(spec, schema, room)  # 유효한 응답은 통과한다
    with pytest.raises(AssertionError):
        validate(spec, schema, dict(room, id=123))


# ---------------------------------------------------------------------------
# AC-008
# ---------------------------------------------------------------------------

# AC-008: 방 목록의 각 항목에 status(5종 중 하나)와 progress {count, required}가 있다
def test_ac_008_rooms_list_shape(make_client, auth_headers, make_survey_room):
    client = make_client()
    make_survey_room(client, auth_headers)  # 2단계: 방 목록은 실제 데이터 (설문 방 1개)
    res = client.get("/api/v1/rooms", headers=auth_headers)
    assert res.status_code == 200
    rooms = res.json()
    assert isinstance(rooms, list) and rooms, "방 목록 예시가 비어 있음"
    for room in rooms:
        assert room["status"] in ROOM_STATUSES
        progress = room["progress"]
        assert set(progress.keys()) >= {"count", "required"}
        assert isinstance(progress["count"], int) and not isinstance(progress["count"], bool)
        assert isinstance(progress["required"], int) and not isinstance(progress["required"], bool)
        assert 0 <= progress["count"]
        assert progress["required"] > 0


# AC-008: 대화 응답은 {reply, evidence: [{date, snippet}]}
def test_ac_008_chat_reply_shape(make_client, auth_headers, make_survey_room):
    client = make_client()
    room_id = make_survey_room(client, auth_headers)  # 2단계: 실제로 대화할 수 있는 설문 방
    res = client.post(
        f"/api/v1/rooms/{room_id}/chat", json={"message": "그때 무슨 일 있었어?", "mood": "슬픔"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert set(body.keys()) == {"reply", "evidence"}
    assert isinstance(body["reply"], str) and body["reply"].strip()
    # 2단계: 설문 방은 일기가 없어 근거가 항상 빈 목록이다 (F-002 spec). 그래서 "근거 예시가 비어 있지 않다"
    # 대신 계약(OpenAPI)의 근거 항목 모양이 {date(날짜), snippet} 필수인지 확인한다.
    assert isinstance(body["evidence"], list)
    spec = client.get("/openapi.json").json()
    reply_schema = _resolve(spec, _response_schema(spec, _operation(spec, "POST", PREFIX + "/rooms/{id}/chat"), 200))
    ev_schema = _resolve(spec, reply_schema["properties"]["evidence"]["items"])
    assert set(ev_schema.get("required", [])) >= {"date", "snippet"}
    assert ev_schema["properties"]["date"].get("format") == "date"
    validate(spec, ev_schema, {"date": "2026-01-15", "snippet": "소금빵"})
    with pytest.raises(AssertionError):
        validate(spec, ev_schema, {"date": "2026-01-15"})
    for ev in body["evidence"]:
        assert set(ev.keys()) == {"date", "snippet"}
        assert DATE_RE.match(ev["date"]), ev["date"]
        date.fromisoformat(ev["date"])
        assert isinstance(ev["snippet"], str) and ev["snippet"].strip()


# AC-008: 받은 공유 항목에 shared_at·expires_at이 있고 만료가 공유 시작보다 뒤다
def test_ac_008_shares_inbox_shape(make_client, auth_headers):
    client = make_client()
    res = client.get("/api/v1/shares/inbox", headers=auth_headers)
    assert res.status_code == 200
    items = res.json()
    assert isinstance(items, list) and items, "받은 공유 예시가 비어 있음"
    for item in items:
        assert "shared_at" in item and "expires_at" in item
        shared = datetime.fromisoformat(item["shared_at"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(item["expires_at"].replace("Z", "+00:00"))
        assert expires > shared


# AC-008 (실패 경로): 헤더 없이 핵심 경로를 부르면 모양 대신 401 에러 형식이다
@pytest.mark.parametrize(
    "method,path,body",
    [
        ("GET", "/api/v1/rooms", None),
        ("POST", "/api/v1/rooms/1/chat", {"message": "안녕", "mood": "기쁨"}),
        ("GET", "/api/v1/shares/inbox", None),
    ],
)
def test_ac_008_core_paths_require_bearer(make_client, check_error, method, path, body):
    client = make_client()
    res = client.request(method, path, json=body)
    assert res.status_code == 401
    check_error(res.json(), "UNAUTHORIZED")
