"""백엔드 테스트 공용 fixture (F-003: MongoDB 전환).

F-003에서 바뀐 점:
- DB는 TEST_MONGODB_URI가 가리키는 실제 MongoDB(replica set)를 쓴다. 테스트마다 이름이 겹치지 않는
  임시 DB(TEST_DB_PREFIX + run_id + 무작위)를 만들고, 테스트가 끝나면 지운다.
- MongoDB에 연결할 수 없으면 건너뛰지(skip) 않고 실패(fail)시키며, 이유를 한국어로 알린다.
  안내에 나오는 URI는 app.db.redact_uri로 가린다.
- FIXED_NOW는 테스트 세션 시작 때의 실제 UTC 시각(초 단위로 자름)이다. MongoDB TTL은 주입한 시계가 아니라
  서버 시각으로 문서를 지우므로, 과거 고정값을 쓰면 방금 발급한 refresh 토큰이 서버 기준으로 이미 만료가 된다.
- 테스트는 앱의 AsyncMongoClient를 직접 쓰지 않는다. DB를 확인·조작할 때는 동기 pymongo.MongoClient를 쓴다.
- 고정 테스트 사용자의 ID는 ObjectId 문자열 TEST_USER_ID다.

앱 생성(create_app)과 DB 연결 확인은 fixture 안에서 바로 하지 않고, 테스트 함수 안에서 호출하는
팩토리(make_settings / make_app / make_client / make_env)로 제공한다. 그래야 구현이 없거나 MongoDB에
닿지 않을 때 생기는 예외가 수집·setup 오류(error)가 아니라 테스트 실패(failed)로 잡힌다.
앱 모듈(app.*)은 전환 중에도 수집이 깨지지 않도록 함수 안에서 지연 import한다.
"""

import contextlib
import os
import re
import sys
import time
import types
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]

TEST_MONGODB_URI_DEFAULT = "mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true"
TEST_DB_PREFIX = "timeroom_test_"

# 테스트 결과에 영향을 주는 환경변수 (실행 환경 값이 새어 들어오지 않게 지운다)
SETTINGS_ENV_VARS = [
    "MONGODB_URI",
    "MONGODB_DB",
    "MONGODB_TIMEOUT_MS",
    "ROOM_SIZE",
    "MIN_CHARS_PER_DIARY",
    "MIN_TOTAL_CHARS",
    "AUTO_BUILD",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "JWT_SECRET",
    "CORS_ORIGINS",
    "LLM_PROVIDER",
    "ACCESS_TOKEN_MINUTES",
    "REFRESH_TOKEN_DAYS",
]

# 형식만 맞는 값. 실제로 발급한 토큰이 아니므로 401이어야 한다 (거부 테스트에서 사용)
VALID_TOKEN = "test-token"

TEST_JWT_SECRET = "test-jwt-secret-for-pytest-only-0123456789"
TEST_USER_ID = "000000000000000000000001"  # make_client가 넣는 고정 사용자 (_id=ObjectId(TEST_USER_ID))
TEST_EMAIL = "a@example.com"
TEST_PASSWORD = "password123"

HANGUL_RE = re.compile(r"[가-힣]")


# ---------------------------------------------------------------------------
# 세션 공용 상태
# pytest.ini가 conftest.py도 테스트 파일로 수집하므로 이 모듈은 두 번 import될 수 있다.
# run_id·FIXED_NOW·만든 DB 목록이 둘로 갈라지지 않게 sys.modules에 하나만 둔다.
# ---------------------------------------------------------------------------

_STATE_KEY = "_timeroom_f003_test_state"
_state = sys.modules.get(_STATE_KEY)
if _state is None:
    _state = types.ModuleType(_STATE_KEY)
    _state.run_id = uuid.uuid4().hex[:8]
    _state.fixed_now = datetime.now(UTC).replace(microsecond=0)
    _state.created_dbs = []      # 이 세션에서 만든 임시 DB 이름 (만든 순서)
    _state.ok_uris = set()       # 연결 확인에 성공한 URI (세션 안 캐시)
    _state.fixed_user_hash = None
    sys.modules[_STATE_KEY] = _state

RUN_ID = _state.run_id
FIXED_NOW = _state.fixed_now


# AC-018·AC-019 인프라 (테스트가 아님. __test__ = False로 수집에서 뺀다)
def test_mongo_uri():
    """테스트 MongoDB URI: 환경변수 TEST_MONGODB_URI, 없으면 로컬 기본값."""
    return os.environ.get("TEST_MONGODB_URI") or TEST_MONGODB_URI_DEFAULT


test_mongo_uri.__test__ = False  # 이름이 test_로 시작하지만 테스트가 아니다


def _redacted(uri):
    """안내 메시지용으로 URI를 가린다. 구현(app.db.redact_uri)이 없으면 통째로 가린다."""
    try:
        from app.db import redact_uri

        return redact_uri(uri)
    except Exception:
        return "<가린 URI>"


def require_mongo(uri=None):
    """동기 클라이언트로 hello를 보내 replica set primary에 닿는지 확인하고 클라이언트를 돌려준다.

    닿지 않으면 skip이 아니라 pytest.fail로 실패시킨다. 원래 예외는 끊어서(from None)
    URI 원문이 담긴 예외 체인이 출력에 나오지 않게 한다. 성공한 URI는 세션 안에서 캐시한다.
    """
    from pymongo import MongoClient

    uri = uri or test_mongo_uri()
    problem = None
    client = None
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000, tz_aware=True, tzinfo=UTC)
        if uri not in _state.ok_uris:
            hello = client.admin.command("hello")
            if not hello.get("setName"):
                problem = "replica set이 아닌 단독(standalone) 서버입니다. 트랜잭션에는 replica set이 필요합니다"
            else:
                deadline = time.monotonic() + 10
                while not hello.get("isWritablePrimary"):
                    if time.monotonic() > deadline:
                        problem = "10초를 기다려도 쓰기 가능한 primary가 없습니다"
                        break
                    time.sleep(0.5)
                    hello = client.admin.command("hello")
    except Exception as exc:  # 예외 메시지에 URI가 담길 수 있어 종류만 쓴다
        problem = f"연결 실패({type(exc).__name__})"
    if problem is not None:
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()
        message = (
            f"MongoDB에 연결할 수 없습니다({_redacted(uri)}): {problem}. "
            f"TEST_MONGODB_URI가 replica set MongoDB를 가리키는지 확인하세요 "
            f"(로컬은 backend에서 docker compose up -d 후 기본값 {TEST_MONGODB_URI_DEFAULT})."
        )
        raise pytest.fail.Exception(message, pytrace=False) from None
    _state.ok_uris.add(uri)
    return client


class _MongoTestEnv:
    """한 테스트의 임시 DB 이름, 동기 클라이언트, 정리할 TestClient 목록."""

    def __init__(self, db_name):
        self.db_name = db_name
        self.stack = contextlib.ExitStack()
        self.client = None

    def sync_client(self):
        if self.client is None:
            self.client = require_mongo(test_mongo_uri())
            if self.db_name in _state.created_dbs:
                raise pytest.fail.Exception(f"임시 DB 이름이 다른 테스트와 겹칩니다: {self.db_name}", pytrace=False)
            _state.created_dbs.append(self.db_name)
        return self.client


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """설정 관련 환경변수를 지우고, 작업 디렉터리를 tmp로 옮겨 .env 파일 영향을 막는다."""
    for name in SETTINGS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def _mongo_env():
    """테스트별 임시 DB. 정리 순서: TestClient 닫기(lifespan 종료) → drop_database → 동기 클라이언트 종료."""
    env = _MongoTestEnv(f"{TEST_DB_PREFIX}{RUN_ID}_{uuid.uuid4().hex[:8]}")
    yield env
    # 순서를 지키고(앞 단계가 실패해도 다음 단계를 한다), 생긴 정리 실패는 모아서 teardown 실패로 알린다
    problems = []
    try:
        env.stack.close()
    except Exception as exc:
        problems.append(f"TestClient 종료(lifespan) 실패: {type(exc).__name__}")
    finally:
        if env.client is not None:
            try:
                env.client.drop_database(env.db_name)
                if env.db_name in env.client.list_database_names():
                    problems.append(f"임시 DB가 지워지지 않음: {env.db_name}")
            except Exception as exc:
                problems.append(f"임시 DB 삭제 실패({env.db_name}): {type(exc).__name__}")
            try:
                env.client.close()
            except Exception as exc:
                problems.append(f"동기 클라이언트 종료 실패: {type(exc).__name__}")
    if problems:
        pytest.fail("테스트 정리 실패: " + "; ".join(problems), pytrace=False)


# AC-018 인프라 (fixture이며 테스트가 아님)
@pytest.fixture
def test_db_name(_mongo_env):
    """이 테스트의 임시 DB 이름 (연결하지 않음). 한 테스트 안에서는 늘 같은 이름이다."""
    return _mongo_env.db_name


@pytest.fixture
def mongo_check():
    """require_mongo를 테스트에 넘긴다 (AC-019 점검용)."""
    return require_mongo


@pytest.fixture
def mongo_db(_mongo_env):
    """테스트 DB의 동기 pymongo Database를 돌려주는 팩토리. 호출은 테스트 안에서 한다."""

    def _get():
        return _mongo_env.sync_client()[_mongo_env.db_name]

    return _get


@pytest.fixture
def make_settings(_mongo_env):
    """Settings 팩토리. .env 파일은 읽지 않는다. 호출 시 MongoDB 연결을 확인한다(실패하면 테스트 실패)."""

    def _make(**overrides):
        from app.config import Settings

        _mongo_env.sync_client()
        values = {
            "MONGODB_URI": test_mongo_uri(),
            "MONGODB_DB": _mongo_env.db_name,
            "JWT_SECRET": TEST_JWT_SECRET,
            "LLM_PROVIDER": "fake",
            "CORS_ORIGINS": [],
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    return _make


def _fixed_user_hash():
    if _state.fixed_user_hash is None:
        from app.services.auth import hash_password

        _state.fixed_user_hash = hash_password(TEST_PASSWORD)
    return _state.fixed_user_hash


def _reachable(uri):
    """설정 URI가 테스트 URI와 다를 때(닿지 않는 주소 테스트 등) 짧게 닿는지 확인한다."""
    from pymongo import MongoClient

    client = None
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=1000, connectTimeoutMS=1000)
        client.admin.command("ping")
        return True
    except Exception:
        return False
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()


def _insert_fixed_user(app, env):
    """고정 테스트 사용자를 넣는다. 한 테스트에서 여러 번 불러도 하나만 생긴다($setOnInsert upsert)."""
    from bson import ObjectId

    settings = app.state.settings
    uri = getattr(settings, "MONGODB_URI", None) or test_mongo_uri()
    db_name = getattr(settings, "MONGODB_DB", None) or env.db_name
    if uri != test_mongo_uri() and not _reachable(uri):
        return  # 닿지 않는 DB를 쓰는 앱(/health 503 테스트)은 건너뛴다
    env.sync_client()[db_name]["users"].update_one(
        {"_id": ObjectId(TEST_USER_ID)},
        {"$setOnInsert": {"email": TEST_EMAIL, "password_hash": _fixed_user_hash(), "nickname": "하루",
                          "created_at": FIXED_NOW, "rev": 0}},
        upsert=True,
    )


@pytest.fixture
def open_client(_mongo_env):
    """앱으로 TestClient를 열고(lifespan 실행) 고정 사용자를 넣는다. 테스트가 끝나면 DB를 지우기 전에 닫는다."""

    def _open(app, *, raise_server_exceptions=True, insert_fixed_user=True):
        from fastapi.testclient import TestClient

        client = TestClient(app, raise_server_exceptions=raise_server_exceptions)
        client.__enter__()
        _mongo_env.stack.callback(client.__exit__, None, None, None)
        if insert_fixed_user:  # 고정 사용자가 필요 없는 테스트는 끄면 별도 DB 접속도 하지 않는다
            _insert_fixed_user(app, _mongo_env)
        return client

    return _open


@pytest.fixture
def make_app(make_settings):
    """create_app 팩토리. settings를 주지 않으면 테스트 DB 설정으로 만든다. 가짜 LLM과 고정 시계(FIXED_NOW)."""

    def _make(settings=None, **overrides):
        from app.adapters.llm.fake import FakeLLM
        from app.main import create_app

        if settings is None:
            settings = make_settings(**overrides)
        return create_app(settings, llm=FakeLLM(), clock=lambda: FIXED_NOW)

    return _make


@pytest.fixture
def make_client(make_app, open_client):
    """TestClient 팩토리. raise_server_exceptions=False면 서버 예외를 500 응답으로 받는다."""

    def _make(settings=None, *, raise_server_exceptions=True, insert_fixed_user=True, **overrides):
        return open_client(make_app(settings, **overrides), raise_server_exceptions=raise_server_exceptions,
                           insert_fixed_user=insert_fixed_user)

    return _make


class Clock:
    """주입용 가변 시계. advance()로 시간을 앞으로 돌리고 set()으로 바꾼다."""

    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now = self.now + timedelta(**kwargs)

    def set(self, now):
        self.now = now


@pytest.fixture
def make_env(make_settings, open_client):
    """가짜 LLM(응답 목록)·가변 시계를 주입한 앱과 TestClient 팩토리 (호출은 테스트 안에서).

    llm을 직접 넘기면 그것을 쓴다. insert_fixed_user=False면 고정 사용자를 넣지 않는다.
    나머지 키워드는 Settings 값으로 넘긴다.
    """

    def _make(responses=None, *, now=None, llm=None, raise_server_exceptions=True, insert_fixed_user=True,
              **overrides):
        from app.adapters.llm.fake import FakeLLM
        from app.main import create_app

        llm = llm if llm is not None else FakeLLM(responses)
        clock = Clock(now or FIXED_NOW)
        settings = make_settings(**overrides)
        app = create_app(settings, llm=llm, clock=clock)
        client = open_client(app, raise_server_exceptions=raise_server_exceptions,
                             insert_fixed_user=insert_fixed_user)
        return SimpleNamespace(client=client, app=app, llm=llm, clock=clock, settings=settings)

    return _make


@pytest.fixture
def auth_headers():
    """고정 테스트 사용자의 실제 access 토큰 헤더 (같은 JWT_SECRET·FIXED_NOW). DB에는 연결하지 않는다."""
    try:
        from app.config import Settings
        from app.services.auth import create_access_token

        settings = Settings(_env_file=None, JWT_SECRET=TEST_JWT_SECRET, LLM_PROVIDER="fake", CORS_ORIGINS=[])
        token = create_access_token(TEST_USER_ID, settings, FIXED_NOW)
    except Exception:  # 구현 전에는 setup 오류 대신 테스트 실패(401)로 드러나게 한다
        token = "token-unavailable"
    return {"Authorization": f"Bearer {token}"}


def survey_answers(client):
    """/meta의 모든 문항에 답한 올바른 설문 답."""
    questions = client.get("/api/v1/meta").json()["survey_questions"]
    return {q["id"]: (q["choices"][0] if q["kind"] == "choice" else "산책하고 빵 사 먹는 게 낙이야") for q in questions}


@pytest.fixture
def valid_survey_answers():
    """survey_answers 함수를 테스트에 넘긴다 (conftest는 import 대상이 아니므로 fixture로 제공)."""
    return survey_answers


@pytest.fixture
def make_survey_room():
    """설문을 내서 설문 방을 만들고 room_id(24자 hex 문자열)를 돌려준다."""

    def _make(client, headers):
        res = client.put("/api/v1/survey", json={"answers": survey_answers(client)}, headers=headers)
        assert res.status_code == 200, res.text
        return res.json()["room_id"]

    return _make


@pytest.fixture
def login_tokens():
    """고정 사용자로 로그인해 실제 토큰 쌍을 받는다."""

    def _login(client):
        res = client.post("/api/v1/auth/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})
        assert res.status_code == 200, res.text
        return res.json()

    return _login


def assert_error_body(body, code):
    """공통 에러 형식 {"error": {"code", "message"}} 확인. message는 비어 있지 않은 한국어."""
    assert isinstance(body, dict), body
    assert set(body.keys()) == {"error"}, body
    err = body["error"]
    assert isinstance(err, dict), body
    assert err.get("code") == code, body
    message = err.get("message")
    assert isinstance(message, str) and message.strip(), body
    assert HANGUL_RE.search(message), f"한국어 메시지가 아님: {message!r}"


@pytest.fixture
def check_error():
    """테스트에서 공통 에러 형식 검사기를 쓰기 위한 fixture."""
    return assert_error_body


def pytest_sessionfinish(session, exitstatus):
    """세션 종료 때 이 실행(run_id)의 임시 DB가 남아 있으면 지우고, 다시 조회해 남았거나 확인에 실패하면
    pytest 종료 코드를 실패로 바꾼다."""
    if not _state.ok_uris:
        return
    from pymongo import MongoClient

    prefix = f"{TEST_DB_PREFIX}{RUN_ID}_"
    problems = []
    for uri in list(_state.ok_uris):
        client = None
        try:
            client = MongoClient(uri, serverSelectionTimeoutMS=3000)
            leftover = [n for n in client.list_database_names() if n.startswith(prefix) or n in _state.created_dbs]
            for name in leftover:
                client.drop_database(name)
            remaining = [n for n in client.list_database_names() if n.startswith(prefix)]
            if leftover:
                problems.append(f"끝난 테스트의 임시 DB가 남아 있었음: {len(leftover)}개")
            if remaining:
                problems.append(f"임시 DB를 지우지 못함: {remaining}")
        except Exception as exc:
            problems.append(f"세션 종료 정리 확인 실패: {type(exc).__name__}")
        finally:
            if client is not None:
                with contextlib.suppress(Exception):
                    client.close()
    if problems:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line("[테스트 DB 정리] " + "; ".join(problems), red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


# ---------------------------------------------------------------------------
# 테스트 인프라 자체 점검 (pytest.ini의 python_files에 conftest.py를 넣어 수집된다)
# ---------------------------------------------------------------------------

ISOLATION_EMAIL = "isolation@example.com"


def _signup_isolation_user(client):
    res = client.post("/api/v1/auth/signup",
                      json={"email": ISOLATION_EMAIL, "password": TEST_PASSWORD, "nickname": "격리"})
    assert res.status_code == 201, res.text
    return res.json()


# AC-018: 테스트마다 고유한 임시 DB를 쓰고, 앱이 쓴 문서는 그 DB에 있다. 앞선 테스트들의 DB는 이미 지워져 있다
def test_ac_018_each_test_uses_own_temp_database(make_settings, make_client, mongo_db, test_db_name):
    assert "OPENAI_API_KEY" not in os.environ  # LLM 키 없이 돈다
    assert test_db_name.startswith(f"{TEST_DB_PREFIX}{RUN_ID}_")
    assert len(test_db_name) <= 63
    # 한 테스트 안의 여러 설정은 같은 DB 이름을 쓴다
    assert make_settings().MONGODB_DB == test_db_name
    assert make_settings(ROOM_SIZE=5).MONGODB_DB == test_db_name

    client = make_client()
    body = _signup_isolation_user(client)
    db = mongo_db()
    assert db.name == test_db_name
    from bson import ObjectId

    assert db["users"].count_documents({"_id": ObjectId(body["user"]["id"]), "email": ISOLATION_EMAIL}) == 1

    existing = set(db.client.list_database_names())
    assert test_db_name in existing
    assert _state.created_dbs.count(test_db_name) == 1, "다른 테스트와 같은 DB 이름을 씀"
    assert len(_state.created_dbs) == len(set(_state.created_dbs))
    earlier = [name for name in _state.created_dbs if name != test_db_name]
    left = [name for name in earlier if name in existing]
    assert left == [], f"끝난 테스트의 임시 DB가 남아 있음: {left}"


# AC-018: 다른 테스트가 같은 이메일로 가입해도 이 테스트의 DB에는 보이지 않는다 (같은 이메일 가입이 201)
def test_ac_018_documents_do_not_leak_between_tests(make_client, mongo_db):
    client = make_client()
    db = mongo_db()
    assert db["users"].count_documents({"email": ISOLATION_EMAIL}) == 0
    _signup_isolation_user(client)
    assert db["users"].count_documents({}) == 2  # 고정 사용자 + 방금 가입한 사용자


# AC-019: 닿지 않는 TEST_MONGODB_URI면 skip이 아니라 실패하고, 한국어 안내에 비밀번호 대신 가린 URI가 나온다
def test_ac_019_unreachable_mongo_fails_with_korean_guide(mongo_check):
    from app.db import redact_uri

    secret = "TopSecretPw-f003"
    bad = f"mongodb://tester:{secret}@127.0.0.1:1/?replicaSet=rs0&directConnection=true"
    started = time.monotonic()
    with pytest.raises(pytest.fail.Exception) as excinfo:
        mongo_check(bad)
    assert time.monotonic() - started < 15
    assert not isinstance(excinfo.value, pytest.skip.Exception)
    message = str(excinfo.value)
    # 의미 중심: MongoDB 연결 문제라는 것, 확인할 환경변수, 한국어 안내, 비밀번호 대신 가린 URI
    assert "MongoDB" in message and "TEST_MONGODB_URI" in message
    assert HANGUL_RE.search(message)
    assert secret not in message
    assert redact_uri(bad) in message
    # 출력에 함께 나오는 예외 체인에도 비밀번호가 없다
    exc = excinfo.value
    while exc is not None:
        assert secret not in str(exc)
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)


# AC-019: 환경변수 TEST_MONGODB_URI를 닿지 않는 주소로 주면 DB가 필요한 팩토리 호출이 실패로 끝난다
def test_ac_019_db_factory_fails_when_env_uri_unreachable(monkeypatch, make_settings):
    from app.db import redact_uri

    secret = "EnvSecretPw-f003"
    bad = f"mongodb://tester:{secret}@127.0.0.1:1/?replicaSet=rs0&directConnection=true"
    monkeypatch.setenv("TEST_MONGODB_URI", bad)
    with pytest.raises(pytest.fail.Exception) as excinfo:
        make_settings()
    message = str(excinfo.value)
    assert HANGUL_RE.search(message)
    assert "TEST_MONGODB_URI" in message
    assert secret not in message
    assert redact_uri(bad) in message
    assert bad not in _state.ok_uris
