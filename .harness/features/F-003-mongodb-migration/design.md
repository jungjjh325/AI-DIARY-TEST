# 설계: TimeRoom 백엔드 MongoDB 전환 (카카오 지시서 1단계)

## 구조

```
backend/
  docker-compose.yml     # MySQL → MongoDB 8 단일 노드 replica set(rs0)
  .env.example           # DATABASE_URL 삭제, MONGODB_URI·MONGODB_DB 추가
  requirements.txt       # - sqlalchemy, alembic, pymysql, cryptography  + pymongo
  alembic.ini, alembic/  # 삭제
  ruff.toml              # alembic/versions 제외 줄 삭제
  README.md              # 실행·테스트 방법을 MongoDB 기준으로 고침
  app/
    config.py            # DATABASE_URL 삭제, MONGODB_URI·MONGODB_DB·MONGODB_TIMEOUT_MS 추가
    db.py                # (재작성) AsyncMongoClient 생성, 컬렉션 이름, 인덱스, 트랜잭션, ObjectId 변환, URI 가림
    main.py              # lifespan에서 클라이언트 생성·인덱스·종료, pymongo 로거 WARNING
    deps.py              # get_db(AsyncDatabase), async get_current_user(users 문서)
    models/__init__.py   # 삭제 (SQLAlchemy 모델)
    schemas/__init__.py  # User.id·RoomOut.id·SurveyOut.room_id·ChatMessageOut.id: int → str
    mock.py              # mock.user()/rooms()/chat_history()의 id를 24자 hex 문자열로
    routers/
      health.py          # async, MongoDB ping
      account.py         # async 라우트 (인증·탈퇴·설문)
      rooms.py           # async 라우트, 경로 id: str
      meta.py diaries.py couple.py   # 변경 없음 (get_current_user만 사용)
    services/
      auth.py            # async, users·refresh_tokens 컬렉션
      users.py           # (신규) 탈퇴: 트랜잭션으로 모든 컬렉션 삭제
      survey.py          # async, 설문 저장·재제출 트랜잭션
      persona.py         # async run_build, LLM은 스레드풀
      room.py            # async, ID 검증·조회·재생성 요청
      chat.py            # async, 대화 저장 트랜잭션, LLM은 스레드풀
    core/, adapters/     # 변경 없음
```

### 주요 결정

1. **드라이버**: `from pymongo import AsyncMongoClient` (PyMongo Async API). Motor 금지. 동기 `MongoClient`는 **테스트 코드에서만** DB를 직접 확인·조작할 때 쓴다.
2. **async 범위**: DB를 만지는 라우터·서비스·의존성은 모두 `async def`. `core/`, `adapters/llm`은 동기 그대로 두고, 서비스가 `starlette.concurrency.run_in_threadpool`로 호출한다(LLM 호출, argon2 해시·검증). 이벤트 루프를 막지 않는다.
3. **클라이언트 수명 = 앱 lifespan**: `create_app()`은 DB에 연결하지 않는다(모듈 수준 `app = create_app()`도 안전). lifespan 시작 때 `AsyncMongoClient`를 만들고 인덱스를 만든 뒤, 종료 때 `await client.close()`. 클라이언트가 그 루프에서 만들어지고 그 루프에서만 쓰이므로, TestClient를 `with`로(또는 `__enter__`로) 열면 lifespan·요청·백그라운드 작업이 모두 TestClient 포털의 같은 이벤트 루프에서 돈다. lifespan 없이 요청하면 `get_db`가 한국어 `RuntimeError` → 500.
4. **인덱스 실패 내성과 쓰기 차단**: lifespan에서 인덱스 생성이 실패해도(DB에 닿지 않음) 앱은 뜬다. 경고 로그(예외 종류와 가린 URI만)를 남기고 `app.state.indexes_ready=False`. 고유 인덱스 없이 문서가 저장되는 일을 막으려고, DB를 쓰는 모든 요청은 의존성 `get_db`에서 `indexes_ready`를 확인한다. 준비 전이면 `db.ensure_ready(app)`가 앱별 `asyncio.Lock` 안에서 인덱스 생성을 한 번 다시 시도하고, 그래도 실패하면 503 `DB_UNAVAILABLE`(공통 에러 형식, 한국어 메시지)을 준다. `/health`도 같은 `ensure_ready`를 쓰며 실패 시 503 `{"status":"degraded","db":"error"}`(AC-005, AC-021).
5. **타임아웃**: `serverSelectionTimeoutMS`·`connectTimeoutMS` = `MONGODB_TIMEOUT_MS`(기본 2000). 닿지 않는 DB의 `/health`는 약 2초 뒤 503(AC-005의 5초 이내).
6. **트랜잭션**: `db.run_transaction()` = `client.start_session()` + `session.with_transaction(fn)`. `with_transaction`이 `TransientTransactionError`(동시 쓰기 충돌 WriteConflict 등)를 자동 재시도한다. 트랜잭션 대상: 가입(users+refresh_tokens), 로그인 토큰 발급, refresh 교체, 설문 제출·재제출, 인격 생성 결과 저장, 대화 한 턴 저장, 대화 초기화, 탈퇴. LLM 호출 중에는 트랜잭션·세션을 열어 두지 않는다.
7. **ID**: 문서 `_id`는 ObjectId, API에는 `str(oid)`(24자 소문자 hex). 경로 id는 `str`로 받고 `parse_object_id()`가 정규식 `^[0-9a-f]{24}$`에 안 맞으면 None → 없는 ID와 같은 404 `NOT_FOUND`(422 아님). access 토큰 `sub`도 hex 문자열.
8. **시각**: 클라이언트를 `tz_aware=True, tzinfo=UTC`로 만들어 aware UTC datetime을 저장·조회한다(BSON은 밀리초 정밀도). 날짜(`period_start`·`period_end`)는 BSON에 date 타입이 없으므로 `"YYYY-MM-DD"` 문자열로 저장.
9. **인격 생성 백그라운드**: 지금처럼 FastAPI `BackgroundTasks`. `async def run_build(db, llm, room_id, build_id)`를 등록하면 응답 후 같은 이벤트 루프에서 실행되고, TestClient에서는 요청 함수가 돌아오기 전에 끝난다(F-002 테스트 전제 유지). 세션 팩토리 대신 `app.state.db`(AsyncDatabase)를 넘긴다.
10. **오래된 생성 결과 버리기**: 방 문서에 내부 필드 `build_id`(ObjectId)를 둔다. 설문 제출·`/build` 요청 때마다 새 값을 넣고, `run_build`는 결과 저장 시 `status="building"` 이고 `build_id`가 같을 때만 저장한다(F-002의 "설문 답·작성 시각 비교"를 대체). 대화 저장 때는 persona `_id`가 LLM 호출 전과 같은지 확인한다(F-002의 `built_at` 비교 대체). `build_id`는 응답에 나오지 않는다.
   MongoDB 트랜잭션은 **읽기만 한 문서**에 대해서는 충돌을 일으키지 않는다. 그래서 방의 상태를 바꾸거나 방에 딸린 문서를 만드는 트랜잭션(설문 재제출, `/build` 요청, 인격 결과 저장, 대화 한 턴 저장, 대화 초기화)은 모두 방 문서에 `{$inc: {rev: 1}}`를 조건부(`status`·`build_id` 일치)로 **실제로 쓴다**. 동시에 실행되면 둘 중 하나가 WriteConflict로 재시도되고, 재시도 때 조건이 안 맞으면 409 `ROOM_NOT_READY`(대화) 또는 아무것도 안 함(인격 결과)으로 끝난다. 그래서 재제출 직후 이전 인격의 답이 새 방에 저장되는 일이 없다.
   단, 쓰기 충돌은 두 트랜잭션이 **겹칠 때만** 난다. 대화 요청이 LLM을 기다리는 동안 초기화 트랜잭션이 이미 끝나 버리면 충돌이 없다. 그래서 방 문서에 내부 필드 `chat_gen`(정수)을 하나 더 둔다. 대화 초기화와 설문 재제출이 `chat_gen`을 1 올리고, 대화 저장은 **LLM 호출 전에 읽은 `chat_gen` 값**을 저장 조건에 넣는다(`{_id, status:"built", build_id, chat_gen: 처음_읽은_값}`). 트랜잭션이 재시도돼도 처음 읽은 값을 쓴다. 조건이 안 맞으면 409 `ROOM_NOT_READY`이고 아무것도 저장하지 않는다. `rev` 대신 `chat_gen`을 쓰는 이유는, 같은 방의 대화 요청 두 개가 서로를 409로 만들지 않게 하려는 것이다.
11. **로그**: 앱은 URI를 로그에 남길 때 `redact_uri()`만 쓴다. `create_app()`에서 `logging.getLogger("pymongo").setLevel(logging.WARNING)` — pymongo DEBUG 명령 로그에는 문서 내용(설문 답·대화·해시)이 담기므로 끈다(AC-020, 일기·LLM 응답 로그 금지 규칙).
   `PyMongoError`(특히 `DuplicateKeyError`의 `details`에는 이메일 같은 키 값이 들어 있음)는 traceback을 남기면 안 된다. Starlette는 `Exception` 처리기가 응답을 돌려준 뒤에도 예외를 다시 던지고 Uvicorn이 그것을 `exc_info`와 함께 기록하므로, `_unhandled_error`만 고쳐서는 막을 수 없다. 그래서 `app/errors.py`에 **`PyMongoError` 전용 처리기 `_mongo_error`**를 따로 등록한다(`ExceptionMiddleware`에서 처리되어 다시 던지지 않음). 이 처리기는 예외 종류와 요청 메서드·경로만 기록하고 500 `INTERNAL_ERROR`(공통 형식)를 준다. `redact_uri()`는 사용자 정보의 비밀번호뿐 아니라 쿼리 문자열 전체를 지운다(쿼리에 인증 값이 들어갈 수 있음).
12. **이메일 부분 고유 인덱스**: `users_email_unique`는 `email`이 문자열인 문서에만 적용한다(`partialFilterExpression={"email": {"$type": "string"}}`). 2단계에서 이메일 없는 카카오 사용자가 여러 명 생겨도 중복 키 오류가 나지 않게 하려는 것이다. 이메일이 없는 사용자는 `email` 필드를 **아예 두지 않는다**(`null`을 넣지 않음). 이메일이 있는 문서끼리는 지금처럼 중복을 막는다(AC-004 그대로). 로그인 조회는 `find_one({"email": <소문자 문자열>})`이므로 이 인덱스를 그대로 탄다. 새 DB에서 시작하므로 같은 이름의 기존 인덱스와 옵션이 충돌할 일은 없다.
13. **탈퇴와 동시 쓰기**: 사용자 문서에 내부 필드 `rev`(정수)를 둔다. 사용자 소유 문서를 새로 만드는 트랜잭션(토큰 발급, 설문 제출, 대화 저장)은 아래 순서표에 따라 사용자 문서에 실제 쓰기를 한다(가입은 `insert_one`, 나머지는 `users.update_one({_id: user_id}, {$inc: {rev: 1}}, session=s)`). `matched_count == 0`이면(그 사이 탈퇴함) 트랜잭션을 중단하고 401을 준다. 탈퇴 트랜잭션도 첫 단계로 같은 사용자 문서에 쓴다. 두 트랜잭션이 같은 문서에 쓰므로 하나는 WriteConflict로 재시도되고, 재시도 때 사용자가 없으면 아무것도 만들지 않는다. 작업별 순서:

   | 작업 | 트랜잭션 순서 |
   |---|---|
   | 가입 | users `insert_one(rev=0)`(이것이 실제 쓰기이므로 `rev` 증가 불필요) → refresh 토큰 insert |
   | 로그인 | (비밀번호 검증은 트랜잭션 밖) users `rev` 증가(0건이면 401 `INVALID_CREDENTIALS`) → refresh 토큰 insert |
   | refresh | 해시로 토큰 조회해 `user_id` 확인 → users `rev` 증가(0건이면 401 `INVALID_REFRESH_TOKEN`) → 토큰 `find_one_and_update({token_hash, revoked_at: None, expires_at: {$gt: now}}, {$set: {revoked_at: now}})`로 조건부 폐기(None이면 401 `INVALID_REFRESH_TOKEN`) → 새 토큰 insert |
   | 설문 제출 | users `rev` 증가(0건이면 401 `UNAUTHORIZED`) → 설문·방 upsert |
   | 대화 저장 | users `rev` 증가(0건이면 401 `UNAUTHORIZED`) → 방 조건부 `$inc` → 메시지 insert |
   | 탈퇴 | users `rev` 증가(0건이면 401 `UNAUTHORIZED`) → 관련 문서 삭제 → users 삭제 |
 인증을 통과한 뒤 탈퇴가 끝난 요청이 고아 문서를 남기지 않는다(AC-022). `rev`는 응답에 나오지 않는다.
14. **테스트 시계와 TTL**: MongoDB TTL은 주입한 시계가 아니라 **서버 시각**으로 문서를 지운다. F-002의 `FIXED_NOW = 2026-01-15`를 그대로 쓰면 방금 발급한 refresh 토큰이 서버 기준으로는 이미 만료라서 TTL 정리(약 60초 주기)에 따라 간헐적으로 사라진다. 그래서 F-003 conftest의 `FIXED_NOW`는 **테스트 세션 시작 때의 실제 UTC 시각(초 단위로 자름)**으로 정한다. 만료를 검사하는 테스트는 앱 시계만 미래로 옮긴다. AC-008의 만료 문서는 `expires_at = FIXED_NOW + 1일`로 넣고 앱 시계를 `FIXED_NOW + 1일 + 1초`로 둔다. 서버 기준으로는 아직 미래라 TTL이 지우지 않고, 앱 기준으로는 만료다. 테스트는 refresh 호출 직전에 그 문서가 DB에 남아 있는지 확인한다.
15. **트랜잭션 콜백 규칙과 중복 키 구분**: `with_transaction` 콜백은 여러 번 실행될 수 있다. 콜백 안에서는 DB 작업과 그 시도의 반환값 만들기만 하고, argon2 해시·LLM 호출은 콜백 밖에서 먼저 끝낸다. 토큰 응답과 백그라운드 작업 등록에는 **커밋에 성공한 마지막 시도의 반환값**만 쓴다. `DuplicateKeyError`는 `exc.details["keyPattern"]`으로 어느 인덱스인지 확인한다. `{"email": 1}`이면 409 `EMAIL_TAKEN`, 설문의 `user_id`나 방의 `(user_id, kind, seq)`이면 트랜잭션 전체를 한 번 더 실행하고, 그 밖의 경우는 다시 던진다(500).
16. **발급 시각 비교**: JWT `iat`는 정수 초이고 BSON 시각은 밀리초다. `get_current_user`는 지금처럼 `iat < int(user["created_at"].timestamp())`로 비교한다(가입 직후 발급한 토큰이 거부되지 않도록).
17. **후속 과제(이번 범위 밖)**: 서버 재시작으로 `building`에 멈춘 방을 다시 생성하게 하는 기능, 여러 프로세스가 같은 방에 동시에 대화를 저장할 때의 턴 번호. 지금은 단일 프로세스 순차 요청을 전제로 `(created_at, _id)` 정렬을 쓴다. 2단계에서 `kakao_id`·`phone` 고유 인덱스를 추가할 때도, 기존 이메일 가입자에게는 그 필드가 없으므로 같은 부분 인덱스(`$type: "string"`) 방식을 쓴다.

### 테스트 파일 계획 (tests.dir = backend/tests)

| 파일 | 처리 | 내용 |
|---|---|---|
| `conftest.py` | **재작성** (test_files) | MongoDB fixture(아래), 인프라 점검 테스트(AC-018, AC-019) |
| `test_f003_db.py` | **신규** (test_files) | 의존성·파일·import 검사(AC-001), 설정·.env.example·docker-compose(AC-002), 인덱스(AC-003, AC-004), /health(AC-005), 임시 DB 격리·정리(AC-018), 연결 실패 안내(AC-019) |
| `test_f003_auth.py` | **신규** (test_files), `test_f002_auth.py` 대체 | 가입·로그인 ID(AC-006), refresh 해시·TTL 전 만료(AC-008), 교체·재사용·로그아웃(AC-009), 탈퇴(AC-010), 탈퇴 롤백(AC-011), 로그 비밀값(AC-020), F-002 AC-001~007 동작(AC-016) |
| `test_f003_survey.py` | **신규** (test_files), `test_f002_survey.py` 대체 | 방 ID·잘못된 ID 404(AC-007), 설문 저장·재제출(AC-012), 동시 제출(AC-013), F-002 AC-009~012 동작(AC-016) |
| `test_f003_chat.py` | **신규** (test_files), `test_f002_chat.py` 대체 | 최근 10턴·순서(AC-014), 기록 안 남는 경우(AC-015), F-002 AC-013~017 동작(AC-016) |
| (추가) | | AC-021(인덱스 미준비 쓰기 차단·복구)은 `test_f003_db.py`, AC-022(탈퇴 후 늦은 쓰기)는 `test_f003_survey.py`, 초기화 뒤 늦게 온 LLM 답 미저장(AC-015 확장)은 `test_f003_chat.py`, `PyMongoError` 로그(AC-020 확장)는 `test_f003_auth.py` |
| `test_f003_flow.py` | **신규** (test_files), `test_f002_flow.py` 대체 | 가입→설문→대화 흐름·X-Mock(AC-017), F-002 AC-018 동작(AC-016) |
| `test_f002_auth.py`, `test_f002_survey.py`, `test_f002_chat.py`, `test_f002_flow.py`, `test_migrations.py` | **삭제** | SQLAlchemy·Alembic 직접 사용. 위 F-003 파일로 대체(questions.md 라운드 1 답변 2) |
| `test_f002_core.py` | 그대로 | DB 없음. core 규칙(AC-016 일부)을 계속 검증 |
| `test_meta.py` | 그대로 | DB 직접 접근 없음 (`make_client`만 사용) |
| `test_cors.py` | 최소 수정 | `Settings(_env_file=None, DATABASE_URL=db_url)` → 테스트 MongoDB 값(`MONGODB_URI`·`MONGODB_DB`)으로, `db_url` fixture 인자도 `test_db_name`으로 바꾼다. 그대로 두면 `DATABASE_URL`이 무시되고 기본 DB `timeroom`을 써서 격리가 깨진다. 환경변수 기반 CORS 검사는 유지 |
| `test_health_config.py` | 최소 수정 | 닿지 않는 DB 앱을 SQLite 경로 대신 `MONGODB_URI="mongodb://127.0.0.1:1/?directConnection=true"`, `MONGODB_TIMEOUT_MS=500`으로 |
| `test_mock_api.py` | 최소 수정 | `_set_room_status`를 SQLAlchemy 대신 동기 `MongoClient`로(`client.app.state.settings`의 URI·DB 사용, `_id=ObjectId(room_id)`). 응답 형식 검증기 자체 테스트는 유효한 방 응답에서 `id`만 정수로 바꿔 문자열 계약 위반을 잡는지 확인 |
| `test_errors_auth.py` | 최소 수정 | `test_ac_004_non_integer_id`: `/rooms/abc`가 422 → 404 `NOT_FOUND`(F-003 AC-007이 바꾼 계약). 잘못된 mood 검증(422)은 실제로 존재하는 본인 방 ID로 호출해 ID 오류와 본문 오류가 섞이지 않게 한다. 나머지는 conftest 변경으로 그대로 통과 |

최소 수정 4개 파일은 F-001 AC 번호를 쓰므로 F-003 `test_files`에 넣지 않는다(넣으면 F-001 AC-011 같은 번호가 F-003 AC로 잘못 추적됨). F-002 때와 같이 테스트 단계에서 함께 고치고 게이트②에서 같이 검토한다. 이 4개 파일과 conftest.py는 끝난 피처 F-001·F-002의 `lock.json`에 해시가 있지만, 하네스는 **현재 피처의 lock.json만** 검사하므로 F-003 tests 단계에서 고칠 수 있다(F-002 때 F-001 테스트를 고친 것과 같은 방식). 게이트② 승인 후 F-003 lock.json에 새 해시가 기록되며, 그 뒤 build 단계에서는 고치지 않는다.

AC-018·AC-019 점검 테스트는 conftest.py에 둔다. `backend/pytest.ini`의 `python_files = test_*.py conftest.py` 설정 때문에 conftest.py 안의 테스트도 수집된다(F-001 AC-001과 같은 방식).

### conftest.py 인터페이스 (테스트 작성자·구현자 공용)

```python
TEST_MONGODB_URI_DEFAULT = "mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true"
TEST_DB_PREFIX = "timeroom_test_"           # 임시 DB 이름 = f"{TEST_DB_PREFIX}{run_id}_{uuid4().hex[:8]}"
TEST_USER_ID = "000000000000000000000001"   # make_client가 넣는 고정 사용자 (_id=ObjectId(TEST_USER_ID))
SETTINGS_ENV_VARS                           # DATABASE_URL 대신 MONGODB_URI, MONGODB_DB, MONGODB_TIMEOUT_MS
```
- `test_mongo_uri()`: 환경변수 `TEST_MONGODB_URI` 또는 기본값.
- `require_mongo(uri) -> pymongo.MongoClient`: 동기 클라이언트로 `hello`(타임아웃 3초). 응답에 `setName`이 없으면(standalone) "트랜잭션에는 replica set이 필요합니다"라고 알리고, `isWritablePrimary`가 거짓이면 primary 선출을 최대 10초 기다린 뒤 실패시킨다. 실패하면 **skip이 아니라** `pytest.fail("MongoDB에 연결할 수 없습니다(<가린 URI>). TEST_MONGODB_URI가 replica set MongoDB를 가리키는지 확인하세요 ...")`. URI는 `app.db.redact_uri()`로 가린다. 원래 예외는 `from None`으로 끊어서 출력에 URI 원문이 담긴 예외 체인이 나오지 않게 한다. 세션 안에서 성공한 URI는 캐시한다. fixture `mongo_check`로 테스트에 넘긴다(AC-019 테스트용).
- `test_db_name` fixture: 테스트마다 고유한 이름(연결하지 않음). 한 테스트 안의 여러 `make_settings()` 호출은 같은 이름을 쓴다.
- `make_settings(**overrides)`: 호출 시 `require_mongo()` → `Settings(_env_file=None, MONGODB_URI=<테스트 URI>, MONGODB_DB=<test_db_name>, JWT_SECRET=..., LLM_PROVIDER="fake", CORS_ORIGINS=[])`. 연결 확인을 팩토리 호출(테스트 함수 안)에서 하므로 실패가 setup error가 아닌 failed로 잡힌다.
- `mongo_db()` fixture(팩토리): 테스트 DB의 동기 `pymongo.database.Database`. 테스트는 앱의 `AsyncMongoClient`를 직접 쓰지 않는다(다른 이벤트 루프 문제).
- `FIXED_NOW`: 테스트 세션 시작 때의 실제 UTC 시각(초 단위로 자름). 주요 결정 14 참고.
- 정리 순서: 그 테스트에서 만든 모든 TestClient를 `contextlib.ExitStack`으로 닫고(`__exit__`로 lifespan 종료) → 그 테스트의 DB를 `drop_database` → 동기 클라이언트 종료. 예외가 나도 이 순서를 지킨다. 만든 DB 이름은 목록에 기록해 두고, 세션 종료 때 그 목록과 `TEST_DB_PREFIX + run_id`로 시작하는 남은 DB를 모두 지운다. `run_id`는 8자 hex라 DB 이름은 최대 31자다(MongoDB 한도 63자 이내).
- `make_client(settings=None, **overrides)`: `create_app(settings, llm=FakeLLM(), clock=lambda: FIXED_NOW)` → `TestClient.__enter__()`(lifespan 실행, 인덱스 생성) → 동기 클라이언트로 고정 사용자 문서를 `update_one({_id}, {$setOnInsert: ...}, upsert=True)`로 넣는다(한 테스트에서 여러 번 불러도 중복 없음). 닿지 않는 URI 앱이면 삽입을 건너뛴다. `raise_server_exceptions` 인자를 넘길 수 있게 한다(AC-011은 `False`로 500 응답을 받는다).
- `auth_headers`: `create_access_token(TEST_USER_ID, make_settings(), FIXED_NOW)`.

## 모듈

| 모듈 | 책임 |
|---|---|
| `config` | `MONGODB_URI`·`MONGODB_DB`·`MONGODB_TIMEOUT_MS` 읽기, 로컬 기본값 |
| `db` | 클라이언트 생성, 컬렉션 이름 상수, `ensure_indexes`, `run_transaction`, `parse_object_id`, `redact_uri`, `get_db` |
| `main` | 앱 팩토리, lifespan(클라이언트·인덱스·종료), pymongo 로거 수준 |
| `deps` | `get_db`, `get_now`, `get_llm`, `get_settings_dep`, `get_current_user`(users 문서) |
| `routers.health` | ping → 200/503, 인덱스 미준비 시 재시도 |
| `services.auth` | 해시(스레드풀), JWT(sub=hex), 가입·로그인·refresh 교체·로그아웃 |
| `services.users` | 탈퇴: 한 트랜잭션으로 6개 컬렉션 삭제 |
| `services.survey` | 답 검증(그대로), 설문 upsert + 설문 방 upsert + 재제출 시 persona·대화 삭제(트랜잭션) |
| `services.persona` | 프롬프트·LLM 요청·검증(그대로), `run_build`(async, LLM은 스레드풀, 결과 저장은 트랜잭션) |
| `services.room` | ID 검증·본인 방 조회·목록·응답 변환·재생성 요청(조건부 갱신) |
| `services.chat` | 대화 전송(LLM 스레드풀, 두 메시지 한 트랜잭션), 기록 조회, 초기화 |

## 인터페이스

```python
# app/config.py
class Settings(BaseSettings):
    MONGODB_URI: str = "mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true"
    MONGODB_DB: str = "timeroom"
    MONGODB_TIMEOUT_MS: int = 2000
    # DATABASE_URL 필드 없음. 나머지 필드는 그대로

# app/db.py
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.asynchronous.client_session import AsyncClientSession

USERS = "users"; REFRESH_TOKENS = "refresh_tokens"; SURVEYS = "surveys"
ROOMS = "rooms"; PERSONAS = "personas"; CHAT_MESSAGES = "chat_messages"

def make_mongo_client(settings) -> AsyncMongoClient
    # AsyncMongoClient(uri, tz_aware=True, tzinfo=UTC, serverSelectionTimeoutMS=..., connectTimeoutMS=..., appname="timeroom")
async def ensure_indexes(db: AsyncDatabase) -> None          # 멱등 (create_index, 같은 이름·같은 키)
    # users_email_unique: unique=True, partialFilterExpression={"email": {"$type": "string"}}
async def run_transaction(db: AsyncDatabase, fn: Callable[[AsyncClientSession], Awaitable[T]]) -> T
    # async with db.client.start_session() as s: return await s.with_transaction(fn)
    # fn은 재시도될 수 있으므로 ObjectId 생성 등은 fn 안에서 한다. fn 안의 모든 연산에 session=s를 넘긴다
def parse_object_id(value: str) -> ObjectId | None            # ^[0-9a-f]{24}$ 아니면 None
def redact_uri(uri: str) -> str                              # "mongodb://user:***@host/" (비밀번호는 ***, 쿼리 문자열 전체 삭제), 파싱 실패 시 "<가린 URI>"
async def ensure_ready(app) -> bool                          # indexes_ready면 True, 아니면 app별 asyncio.Lock 안에서 ensure_indexes 재시도
async def get_db(request: Request) -> AsyncDatabase           # app.state.db, 없으면 RuntimeError(한국어). ensure_ready 실패면 503 DB_UNAVAILABLE
    # get_db는 여기에만 정의하고 deps.py는 다시 내보내기만 한다

# app/main.py
def create_app(settings: Settings | None = None, *, llm: LLMClient | None = None,
               clock: Callable[[], datetime] | None = None) -> FastAPI      # 시그니처 그대로
@asynccontextmanager
async def lifespan(app) -> AsyncIterator[None]
    # app.state.mongo = make_mongo_client(settings); app.state.db = mongo[settings.MONGODB_DB]
    # app.state.indexes_ready = await _try_ensure_indexes(app.state.db)   # PyMongoError면 False + 경고
    # yield; finally: await app.state.mongo.close()

# app/deps.py
async def get_current_user(request, credentials=Depends(bearer_scheme), db=Depends(get_db)) -> dict
    # sub(hex) → parse_object_id → users.find_one; 없거나 iat < created_at이면 401 UNAUTHORIZED

# app/routers/health.py
@router.get("/health")
async def health(request: Request)   # ping 성공 → {"status":"ok","db":"ok"}; 실패 → 503 {"status":"degraded","db":"error"}

# app/services/auth.py
def hash_password(pw: str) -> str;  def verify_password(hash: str, pw: str) -> bool   # 동기, 서비스가 run_in_threadpool로 호출
def create_access_token(user_id: str, settings, now: datetime) -> str
def decode_access_token(token: str, settings, now: datetime) -> str
def decode_access_payload(token: str, settings, now: datetime) -> tuple[str, int]    # (user_id hex, iat)
def user_out(user: dict) -> s.User                                                   # id=str(user["_id"])
async def issue_tokens(db, user: dict, settings, now, *, session=None) -> s.TokenPair
async def signup(db, body: s.SignupIn, settings, now) -> s.TokenPair     # 트랜잭션, DuplicateKeyError → 409 EMAIL_TAKEN
async def login(db, body: s.LoginIn, settings, now) -> s.TokenPair
async def rotate_refresh(db, raw: str, settings, now) -> s.TokenPair
    # 트랜잭션(주요 결정 13 순서표): token_hash로 토큰 조회해 user_id 확인 → users rev 증가(0건이면 401)
    #   → find_one_and_update({token_hash, revoked_at: None, expires_at: {$gt: now}}, {$set: {revoked_at: now}})
    #   None이면 401 INVALID_REFRESH_TOKEN (TTL이 아직 안 지운 만료 문서도 여기서 거부) → 새 토큰 insert
async def revoke_refresh(db, user: dict, raw: str, now) -> None
    # update_one({token_hash, user_id, revoked_at: None}, {$set: {revoked_at: now}})

# app/services/users.py (신규)
DELETE_ORDER: tuple[str, ...] = ("chat_messages", "personas", "rooms", "surveys", "refresh_tokens", "users")
async def delete_account(db, user_id: ObjectId) -> None
    # 트랜잭션: users rev 증가(사용자 문서를 먼저 확보, 없으면 401) → 사용자 방 _id 목록 조회 → DELETE_ORDER 순서로 _delete_step 호출
async def _delete_step(db, session, collection: str, flt: dict) -> None
    # 테스트(AC-011)가 monkeypatch로 collection == "users"일 때 예외를 내게 바꾸는 지점

# app/services/survey.py
SURVEY_ROOM_SEQ = 1; MAX_ANSWER_CHARS = 500
def validate_answers(answers: dict, questions: list[dict]) -> None                  # 그대로
async def get_survey(db, user: dict) -> dict | None
async def survey_room(db, user: dict) -> dict | None
async def submit_survey(db, user: dict, answers: dict, now) -> tuple[dict, dict]    # (survey 문서, room 문서)
    # 트랜잭션: users rev 증가(없으면 401) → surveys upsert({user_id}) → rooms find_one_and_update({user_id, kind:"survey", seq:1},
    #   {$setOnInsert:{created_at}, $set:{status:"building", period_start, period_end, build_id: ObjectId()}, $inc:{rev:1, chat_gen:1}},
    #   upsert=True, return_document=AFTER) → personas·chat_messages delete_many({room_id})
    # 동시 제출: WriteConflict는 with_transaction이 재시도, 그래도 DuplicateKeyError(surveys.user_id·rooms 키)면 트랜잭션 전체를 한 번 더 실행
def survey_out(survey: dict, room: dict) -> s.SurveyOut                              # room_id=str(room["_id"])

# app/services/persona.py
MAX_ATTEMPTS = 3
def request_profile(prompt: str, llm) -> Profile                    # 동기 그대로
def find_missing_evidence(...); def survey_prompt(...); def neutralize_survey_profile(...)   # 그대로
def diary_prompt(snapshots: list[tuple[str, str]]) -> str           # (날짜, 본문) 목록. 4단계용
async def run_build(db, llm, room_id: ObjectId, build_id: ObjectId) -> None
    # 1) 읽기: 방(status=building, build_id 일치)·설문 → 프롬프트. 아니면 종료
    # 2) profile = await run_in_threadpool(request_profile, prompt, llm)   # 세션·트랜잭션 없음
    # 3) _finish: 트랜잭션에서 rooms.update_one({_id, status:"building", build_id}, {$set:{status}, $inc:{rev:1}}) 이
    #    1건일 때만 personas delete_many + insert_one. 0건이면 그 사이 재제출·삭제된 것이므로 아무것도 안 함
    # 예외를 밖으로 내보내지 않는다. 실패는 status="failed"

# app/services/room.py
def not_found() -> AppError
async def get_room(db, user: dict, room_id: str) -> dict             # 형식 틀림·없음·남의 방 → 404 NOT_FOUND
async def list_rooms(db, user: dict) -> list[dict]                   # sort [("kind",-1),("seq",1)]
async def room_out(db, room: dict, settings) -> s.RoomOut
async def request_build(db, user: dict, room_id: str) -> dict
    # 형식 틀린 id → 404 NOT_FOUND
    # find_one_and_update({_id, user_id, status:{$in:["ready","failed"]}}, {$set:{status:"building", build_id: ObjectId()}, $inc:{rev:1}},
    #                     return_document=ReturnDocument.AFTER)   # 새 build_id를 백그라운드 작업에 넘기려고 AFTER
    # None이면 {_id, user_id}로 다시 조회: 본인 방이 있으면 409 ROOM_NOT_BUILDABLE, 없으면(남의 방 포함) 404 NOT_FOUND

# app/services/chat.py
async def send_message(db, llm, user: dict, room_id: str, message: str, mood: str, now) -> s.ChatReply
    # 방·persona 확인(409 ROOM_NOT_READY) → system + 최근 10턴 + 새 메시지
    # raw = await run_in_threadpool(llm.complete, messages, json_mode=True)   # LLMError → 502 LLM_ERROR, 저장 없음
    # 트랜잭션: users rev 증가(없으면 401) → rooms.update_one({_id, status:"built", build_id}, {$inc:{rev:1}}) 1건 확인
    #          (방 조건에 LLM 호출 전에 읽은 chat_gen 포함, 주요 결정 10) → persona _id 동일 확인(아니면 409 ROOM_NOT_READY) → insert_many([user, assistant], ordered=True)
async def history(db, user: dict, room_id: str) -> list[s.ChatMessageOut]    # sort [("created_at",1),("_id",1)]
async def reset(db, user: dict, room_id: str) -> None                         # 트랜잭션: 방 rev·chat_gen 증가 + chat_messages delete_many

# app/routers/*.py — 경로·응답 코드·response_model 그대로, 함수만 async, 경로 변수 id: str
@protected.put("/survey")   # survey_doc, room = await survey.submit_survey(...)   # 반환 순서 (survey, room)
                            # background.add_task(persona.run_build, request.app.state.db, llm, room["_id"], room["build_id"])
@protected.delete("/users/me", status_code=204)   # await users.delete_account(db, user["_id"])
```

API 계약 변경(프론트 공유 필요): `user.id`, `room_id`, 방 `id`, 대화 메시지 `id`가 정수 → 24자 hex 문자열. 일기·미디어·공유 등 목 응답의 id는 그대로 정수(해당 단계에서 설계).

## 데이터 모델

모든 시각은 aware UTC datetime(BSON 밀리초). 날짜는 `"YYYY-MM-DD"` 문자열.

| 컬렉션 | 문서 | 인덱스 |
|---|---|---|
| `users` | `_id`, `email`(소문자, 이메일 가입 사용자만), `password_hash`(argon2), `nickname`, `created_at`, `rev`(내부, 정수 0부터) | `email` 부분 고유 (`users_email_unique`, `partialFilterExpression={"email": {"$type": "string"}}`) |
| `refresh_tokens` | `_id`, `user_id`(ObjectId), `token_hash`(sha256 hex), `expires_at`, `revoked_at`(null 또는 시각) | `token_hash` 고유, `expires_at` TTL `expireAfterSeconds=0`, `user_id` |
| `surveys` | `_id`, `user_id`, `answers`(dict), `created_at` | `user_id` 고유 |
| `rooms` | `_id`, `user_id`, `kind`(survey·diary), `seq`, `status`, `period_start`, `period_end`, `created_at`, `build_id`(내부, ObjectId 또는 null), `rev`·`chat_gen`(내부, 정수 0부터) | `(user_id, kind, seq)` 고유 |
| `personas` | `_id`, `room_id`, `profile`(Profile JSON dict, 한글 키), `unmatched_evidence`(list[str]), `built_at` | `room_id` 고유 |
| `chat_messages` | `_id`, `room_id`, `role`(user·assistant), `content`, `mood`, `evidence_dates`(list[str]), `created_at` | `(room_id, created_at, _id)` |

- `phone_verifications`·`sms_send_logs` 컬렉션과 인덱스, users의 `kakao_id`·`phone`·`role`·`status`는 만들지 않는다(2·3단계).
- 대화 순서: `created_at` 다음 `_id`. 한 턴의 두 메시지는 같은 `created_at`이고 `insert_many(ordered=True)`에서 클라이언트가 순서대로 만든 ObjectId로 구분한다(같은 프로세스 안에서 ObjectId 카운터는 증가).
- 일기 방(`kind=diary`)의 진행도 `count`는 일기 컬렉션이 생기기 전까지 0. `room_diaries` 컬렉션은 이번 단계에서 만들지 않는다.
- 기존 MySQL·SQLite 데이터는 옮기지 않는다.

로컬 MongoDB (`docker-compose.yml`):
```yaml
services:
  mongo:
    image: mongo:8.0
    command: ["--replSet", "rs0", "--bind_ip_all"]
    ports: ["127.0.0.1:27017:27017"]   # 인증 없는 로컬 전용 DB이므로 이 PC에서만 접속
    volumes: [mongo-data:/data/db]
    healthcheck:   # 처음 한 번 rs.initiate (호스트 127.0.0.1:27017 → 앱은 directConnection=true로 접속)
      # 쓰기 가능한 primary가 선출될 때까지 healthy가 되지 않는다
      test: ["CMD", "mongosh", "--quiet", "--eval", "try { rs.status() } catch (e) { rs.initiate({_id: 'rs0', members: [{_id: 0, host: '127.0.0.1:27017'}]}) }; quit(db.hello().isWritablePrimary ? 0 : 1)"]
      interval: 5s
      retries: 20
volumes:
  mongo-data:
```

## 에러 처리

- 응답 규칙·에러 코드는 F-002와 같다(`EMAIL_TAKEN`, `INVALID_CREDENTIALS`, `TOKEN_EXPIRED`, `UNAUTHORIZED`, `INVALID_REFRESH_TOKEN`, `ROOM_NOT_READY`, `ROOM_NOT_BUILDABLE`, `LLM_ERROR`, `VALIDATION_ERROR`, `NOT_FOUND`, `SERVER_MISCONFIGURED`).
- 바뀌는 점: 방 경로의 숫자가 아닌 id(`/rooms/abc`)는 422가 아니라 404 `NOT_FOUND`(AC-007). 새 에러 코드 `DB_UNAVAILABLE`(503, 인덱스 미준비·DB 연결 불가, AC-021).
- `DuplicateKeyError`: `keyPattern`으로 구분(주요 결정 15). `{"email": 1}` → 409 `EMAIL_TAKEN`. 설문 `user_id`·방 `(user_id, kind, seq)` → 트랜잭션 한 번 더 실행(그래도 실패면 500). 그 밖 → 500.
- `PyMongoError`: 전용 처리기 `_mongo_error`가 500 `INTERNAL_ERROR`(traceback 없이 예외 종류·경로만 기록).
- 트랜잭션 안에서 예외가 나면 `with_transaction`이 중단(abort)하고 예외를 다시 던진다 → 아무것도 바뀌지 않음. 단, 커밋 단계의 네트워크 오류처럼 결과가 불확실한 경우(`UnknownTransactionCommitResult`)는 드라이버가 커밋을 재시도하며, 끝내 실패하면 커밋됐는지 알 수 없는 상태로 500을 준다. 그 밖의 처리되지 않은 예외는 기존 전역 핸들러가 500 `INTERNAL_ERROR`(공통 형식).
- `/health`: ping·인덱스 재시도에서 나는 모든 예외 → 503 `{"status":"degraded","db":"error"}`.
- 인격 생성 실패는 응답 에러가 아니라 방 `status=failed`(그대로). 대화 LLM 실패 시 메시지 둘 다 저장 안 함.
- 로그: URI는 `redact_uri()`로만, 실패 로그는 방 id·예외 종류만. 토큰·비밀번호·`JWT_SECRET`·프롬프트·LLM 응답·일기 본문은 로그에 없다. pymongo 로거는 WARNING.

## 의존성

- 추가: `pymongo>=4.13,<5` — PyMongo Async API(`AsyncMongoClient`, 4.13부터 정식). 지시서 §1·spec 가정·questions.md 라운드 1에서 확정된 드라이버. `mongodb+srv://`(Atlas)에 필요한 `dnspython`은 pymongo 필수 의존성으로 함께 설치된다. **현재 개발 환경에는 pymongo가 설치되어 있지 않다.** 테스트를 쓰고 red를 확인하려면 pymongo가 필요하므로, 테스트 단계 시작 전에 `pip install "pymongo>=4.13,<5"`를 실행한다(사용자 확인 필요). `requirements.txt` 정리(pymongo 추가, SQLAlchemy 등 제거)는 T-008에서 한다. 그 전까지는 위의 수동 설치로 테스트와 구현을 진행한다. `db.ensure_ready`·`get_db`(인덱스 준비 확인)는 T-002의 db.py에서, PyMongoError 처리기는 T-003의 errors.py에서 만든다. AC-004의 가입 API 검증과 AC-021의 복구 후 가입·설문 성공은 각각 T-004, T-005가 끝나야 통과하므로 그 작업에 배정했다. 전환 중에도 테스트 수집이 깨지지 않도록 테스트는 앱 모듈을 지연 import한다(F-002 방식 유지).
- 제거: `sqlalchemy`, `alembic`, `pymysql`, `cryptography`(MySQL 8 인증 전용이었다. argon2-cffi·PyJWT(HS256)·pymongo는 필요로 하지 않음).
- 테스트용 새 패키지 없음(pytest-asyncio 쓰지 않음. 인덱스 테스트는 `asyncio.run`, 나머지는 TestClient + 동기 `MongoClient`).
- 외부 실행 환경: replica set MongoDB(로컬 docker `rs0`, 운영 Atlas).
- 참고(사용자 확인 필요): `backend/AGENTS.md`의 기술 규칙(SQLAlchemy·Alembic·MySQL, `TEST_DATABASE_URL`)도 MongoDB 기준으로 고쳐야 하지만 규칙 파일이므로 이번 작업 목록에 넣지 않고 사람 확인 후 고친다.
