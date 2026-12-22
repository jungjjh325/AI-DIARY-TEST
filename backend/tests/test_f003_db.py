"""F-003 DB 계층: 의존성·파일(AC-001), 설정(AC-002), 인덱스(AC-003·AC-004), /health(AC-005),
인덱스 준비 전 쓰기 차단과 복구(AC-021).

DB 확인은 동기 pymongo.MongoClient(mongo_db fixture)로 한다. 인덱스 생성 함수는 asyncio.run 안에서
앱의 make_mongo_client로 만든 클라이언트로 부른다(그 루프에서 만들고 그 루프에서 닫는다).
"""

import ast
import asyncio
import re
import time
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
PREFIX = "/api/v1"
PASSWORD = "password123"

FORBIDDEN_PACKAGES = ("sqlalchemy", "alembic", "pymysql", "motor")
UNREACHABLE_URI = "mongodb://127.0.0.1:1/?directConnection=true"


# ---------------------------------------------------------------------------
# 공용 도우미
# ---------------------------------------------------------------------------

def run_ensure_indexes(settings, times=1):
    """앱의 ensure_indexes를 times번 연달아 실행한다."""
    from app.db import ensure_indexes, make_mongo_client

    async def _run():
        client = make_mongo_client(settings)
        try:
            db = client[settings.MONGODB_DB]
            for _ in range(times):
                await ensure_indexes(db)
        finally:
            await client.close()

    asyncio.run(_run())


def indexes_by_key(collection):
    """{(("필드", 방향), ...): 인덱스 정보}."""
    out = {}
    for info in collection.index_information().values():
        key = tuple((field, int(direction)) for field, direction in info["key"])
        out[key] = info
    return out


def assert_required_indexes(db):
    """AC-003의 인덱스가 모두 있다."""
    users = indexes_by_key(db["users"])
    email = users.get((("email", 1),))
    assert email is not None, f"users.email 인덱스 없음: {list(users)}"
    assert email.get("unique") is True
    assert dict(email.get("partialFilterExpression") or {}) == {"email": {"$type": "string"}}

    tokens = indexes_by_key(db["refresh_tokens"])
    token_hash = tokens.get((("token_hash", 1),))
    assert token_hash is not None and token_hash.get("unique") is True, list(tokens)
    ttl = tokens.get((("expires_at", 1),))
    assert ttl is not None, f"refresh_tokens.expires_at TTL 인덱스 없음: {list(tokens)}"
    assert ttl.get("expireAfterSeconds") == 0

    surveys = indexes_by_key(db["surveys"])
    user_id = surveys.get((("user_id", 1),))
    assert user_id is not None and user_id.get("unique") is True, list(surveys)

    rooms = indexes_by_key(db["rooms"])
    room_key = rooms.get((("user_id", 1), ("kind", 1), ("seq", 1)))
    assert room_key is not None and room_key.get("unique") is True, list(rooms)


def imported_modules(path):
    """파일이 import하는 최상위 모듈 이름들."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def requirement_names(path):
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        names.add(re.split(r"[\s\[<>=!~;]", line, maxsplit=1)[0].lower())
    return names


def signup(client, email, password=PASSWORD, nickname="하루"):
    return client.post(f"{PREFIX}/auth/signup", json={"email": email, "password": password, "nickname": nickname})


# ---------------------------------------------------------------------------
# AC-001
# ---------------------------------------------------------------------------

# AC-001: requirements*.txt에 sqlalchemy·alembic·pymysql·motor가 없고 pymongo가 있다
def test_ac_001_requirements_use_pymongo():
    files = sorted(BACKEND_DIR.glob("requirements*.txt"))
    assert files, "requirements*.txt가 없음"
    for path in files:
        names = requirement_names(path)
        for bad in FORBIDDEN_PACKAGES:
            assert bad not in names, f"{path.name}에 {bad}가 남아 있음"
    assert "pymongo" in requirement_names(BACKEND_DIR / "requirements.txt")


# AC-001: backend/alembic/ 폴더와 alembic.ini가 없다
def test_ac_001_alembic_files_removed():
    assert not (BACKEND_DIR / "alembic").exists(), "backend/alembic/ 폴더가 남아 있음"
    assert not (BACKEND_DIR / "alembic.ini").exists(), "backend/alembic.ini가 남아 있음"


# AC-001: app·tests의 어떤 Python 파일도 sqlalchemy·alembic·pymysql·motor를 import하지 않는다
def test_ac_001_no_forbidden_imports():
    offenders = []
    for folder in ("app", "tests"):
        for path in sorted((BACKEND_DIR / folder).rglob("*.py")):
            bad = imported_modules(path) & set(FORBIDDEN_PACKAGES)
            if bad:
                offenders.append(f"{path.relative_to(BACKEND_DIR)}: {sorted(bad)}")
    assert offenders == [], "금지된 패키지를 import하는 파일: " + ", ".join(offenders)
    # SQLAlchemy 모델 패키지도 없어야 한다
    assert not (BACKEND_DIR / "app" / "models" / "__init__.py").exists()


# AC-001: DB 접근 코드는 pymongo의 AsyncMongoClient를 쓴다 (클라이언트 팩토리와 실행 중인 앱 모두)
def test_ac_001_db_client_is_async_mongo_client(make_settings, make_client):
    from pymongo import AsyncMongoClient

    from app.db import make_mongo_client

    settings = make_settings()
    client = make_mongo_client(settings)
    try:
        assert isinstance(client, AsyncMongoClient)
    finally:
        asyncio.run(client.close())
    app_client = make_client(settings)
    assert isinstance(app_client.app.state.mongo, AsyncMongoClient)


# ---------------------------------------------------------------------------
# AC-002
# ---------------------------------------------------------------------------

# AC-002: 환경변수 MONGODB_URI·MONGODB_DB를 주면 그 값이 그대로 들어간다
def test_ac_002_settings_read_mongodb_env(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("MONGODB_URI", "mongodb://db.example:27017/?replicaSet=rs9")
    monkeypatch.setenv("MONGODB_DB", "timeroom_custom")
    s = Settings(_env_file=None)
    assert s.MONGODB_URI == "mongodb://db.example:27017/?replicaSet=rs9"
    assert s.MONGODB_DB == "timeroom_custom"


# AC-002: 환경변수가 없으면 설계의 로컬 기본값이 들어가고, DATABASE_URL 필드는 없다
def test_ac_002_settings_defaults_and_no_database_url(monkeypatch):
    from app.config import Settings

    s = Settings(_env_file=None)
    assert s.MONGODB_URI == "mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true"
    assert s.MONGODB_DB == "timeroom"
    assert s.MONGODB_TIMEOUT_MS == 2000
    assert "DATABASE_URL" not in Settings.model_fields
    # 예전 환경변수를 줘도 필드가 생기지 않는다
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./old.db")
    assert not hasattr(Settings(_env_file=None), "DATABASE_URL")


# AC-002: .env.example에 MONGODB_URI·MONGODB_DB가 있고 DATABASE_URL은 없다
def test_ac_002_env_example_keys():
    text = (BACKEND_DIR / ".env.example").read_text(encoding="utf-8")
    keys = {line.split("=", 1)[0].strip() for line in text.splitlines()
            if "=" in line and not line.lstrip().startswith("#")}
    assert "MONGODB_URI" in keys
    assert "MONGODB_DB" in keys
    assert "DATABASE_URL" not in text


def compose_port_mappings(text):
    """docker-compose.yml의 ports 항목 값만 뽑는다 (주석 무시, 인라인 목록과 블록 목록 모두)."""
    mappings = []
    lines = [line.split(" #", 1)[0].rstrip() for line in text.splitlines()]
    lines = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)ports:\s*(.*)$", line)
        if not m:
            continue
        indent, rest = len(m.group(1)), m.group(2).strip()
        if rest:  # ports: ["a", "b"]
            assert rest.startswith("[") and rest.endswith("]"), f"알 수 없는 ports 형식: {rest}"
            mappings += [v.strip().strip("'\"") for v in rest[1:-1].split(",") if v.strip()]
            continue
        for item in lines[i + 1:]:
            item_indent = len(item) - len(item.lstrip())
            if item_indent <= indent and not item.lstrip().startswith("-"):
                break
            if item_indent < indent:
                break
            entry = item.strip()
            if not entry.startswith("-"):
                break
            value = entry[1:].strip()
            assert not value.startswith(("target", "published")), "긴 형식 ports는 쓰지 않는다"
            mappings.append(value.strip("'\""))
    return mappings


# AC-002: docker-compose.yml은 MySQL 대신 replica set MongoDB를 정의하고, 포트는 127.0.0.1:27017:27017 하나만 연다
def test_ac_002_docker_compose_mongo_replica_set():
    # 파서 자체 점검: 모든 주소에 여는 매핑은 따로 잡히고, 주석 속 값은 무시된다
    sample = (
        "services:\n  mongo:\n    image: mongo:8.0\n    # ports: [\"127.0.0.1:27017:27017\"]\n"
        "    ports:\n      - \"127.0.0.1:27017:27017\"\n      - \"0.0.0.0:27017:27017\"  # 공개\n"
        "    volumes: [mongo-data:/data/db]\n"
    )
    assert compose_port_mappings(sample) == ["127.0.0.1:27017:27017", "0.0.0.0:27017:27017"]
    assert compose_port_mappings('services:\n  m:\n    ports: ["27017:27017"]\n') == ["27017:27017"]

    text = (BACKEND_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    code = "\n".join(line.split(" #", 1)[0] for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "mysql" not in code.lower()
    assert re.search(r"image:\s*['\"]?mongo", code), "MongoDB 이미지가 없음"
    assert "--replSet" in code
    assert compose_port_mappings(text) == ["127.0.0.1:27017:27017"]


# ---------------------------------------------------------------------------
# AC-003
# ---------------------------------------------------------------------------

# AC-003: 빈 DB에서 인덱스 생성 함수를 두 번 연달아 실행해도 오류가 없고 필요한 인덱스가 모두 있다
def test_ac_003_ensure_indexes_idempotent(make_settings, mongo_db):
    settings = make_settings()
    db = mongo_db()
    assert db.list_collection_names() == []  # 비어 있는 임시 DB
    run_ensure_indexes(settings, times=2)
    assert_required_indexes(db)


# AC-003: phone_verifications·sms_send_logs 컬렉션의 인덱스는 만들지 않는다 (2단계 범위)
def test_ac_003_no_phase2_collections(make_settings, mongo_db):
    settings = make_settings()
    run_ensure_indexes(settings)
    names = set(mongo_db().list_collection_names())
    assert {"users", "refresh_tokens", "surveys", "rooms"} <= names
    assert "phone_verifications" not in names
    assert "sms_send_logs" not in names


# AC-003: 앱 시작(lifespan) 때도 인덱스가 만들어진다
def test_ac_003_app_startup_creates_indexes(make_client, mongo_db):
    make_client()
    assert_required_indexes(mongo_db())


# ---------------------------------------------------------------------------
# AC-004
# ---------------------------------------------------------------------------

def _dup_docs():
    from datetime import UTC, datetime, timedelta

    from bson import ObjectId

    uid = ObjectId()
    now = datetime.now(UTC)
    return {
        "users": {"email": "dup@example.com", "password_hash": "$argon2id$x", "nickname": "하루",
                  "created_at": now, "rev": 0},
        "refresh_tokens": {"user_id": uid, "token_hash": "a" * 64, "expires_at": now + timedelta(days=365),
                           "revoked_at": None},
        "surveys": {"user_id": uid, "answers": {"q": "a"}, "created_at": now},
        "rooms": {"user_id": uid, "kind": "survey", "seq": 1, "status": "building", "created_at": now},
    }


# AC-004: 같은 email·token_hash·user_id·(user_id, kind, seq) 문서의 두 번째 삽입은 중복 키 오류이고 1개만 남는다
@pytest.mark.parametrize("collection", ["users", "refresh_tokens", "surveys", "rooms"])
def test_ac_004_unique_index_blocks_duplicate(make_settings, mongo_db, collection):
    from pymongo.errors import DuplicateKeyError

    settings = make_settings()
    run_ensure_indexes(settings)
    db = mongo_db()
    doc = _dup_docs()[collection]
    db[collection].insert_one(dict(doc))
    with pytest.raises(DuplicateKeyError):
        db[collection].insert_one(dict(doc))
    assert db[collection].count_documents({}) == 1


# AC-004: email 필드가 없는 users 문서 두 개는 둘 다 들어간다 (부분 고유 인덱스)
def test_ac_004_users_without_email_allowed(make_settings, mongo_db):
    from datetime import UTC, datetime

    settings = make_settings()
    run_ensure_indexes(settings)
    users = mongo_db()["users"]
    now = datetime.now(UTC)
    users.insert_one({"nickname": "카카오1", "created_at": now, "rev": 0})
    users.insert_one({"nickname": "카카오2", "created_at": now, "rev": 0})
    assert users.count_documents({"email": {"$exists": False}}) == 2


# AC-004: 대소문자만 다른 이메일로 두 번 가입하면 두 번째는 409 EMAIL_TAKEN이고 사용자 문서는 1개다
def test_ac_004_signup_case_insensitive_duplicate(make_client, mongo_db, check_error):
    client = make_client()
    first = signup(client, "Case@Example.com")
    assert first.status_code == 201, first.text
    second = signup(client, "case@example.COM", password="other-pass-99")
    assert second.status_code == 409, second.text
    check_error(second.json(), "EMAIL_TAKEN")
    assert mongo_db()["users"].count_documents({"email": "case@example.com"}) == 1


# ---------------------------------------------------------------------------
# AC-005
# ---------------------------------------------------------------------------

# AC-005: 연결된 앱은 200 {"status":"ok","db":"ok"}, 닿지 않는 앱은 5초 안에 503 {"status":"degraded","db":"error"}
def test_ac_005_health_reports_mongo_ping(make_client, make_settings):
    ok = make_client()
    res = ok.get("/health")
    assert res.status_code == 200, res.text
    assert res.json() == {"status": "ok", "db": "ok"}

    bad = make_client(make_settings(MONGODB_URI=UNREACHABLE_URI))
    started = time.monotonic()
    res = bad.get("/health")
    elapsed = time.monotonic() - started
    assert res.status_code == 503, res.text
    assert res.json() == {"status": "degraded", "db": "error"}
    assert elapsed < 5, f"닿지 않는 DB의 /health가 {elapsed:.1f}초 걸림"


# AC-005: /health는 인증 없이 루트에 있고 /api/v1/health는 404다 (닿지 않는 앱도 같은 경로 규칙)
def test_ac_005_health_root_only(make_client, make_settings):
    bad = make_client(make_settings(MONGODB_URI=UNREACHABLE_URI))
    assert bad.get("/api/v1/health").status_code == 404
    res = bad.get("/health")
    assert res.status_code == 503
    assert res.json() == {"status": "degraded", "db": "error"}


# AC-005: 정상 시작한 앱에서 MongoDB ping만 실패하면 503, 다시 성공하면 200이고 /health마다 ping을 보낸다
def test_ac_005_health_follows_ping_after_startup(monkeypatch, make_client):
    from pymongo.asynchronous.database import AsyncDatabase
    from pymongo.errors import ConnectionFailure

    original = AsyncDatabase.command
    state = {"fail": False, "pings": 0}

    async def command(self, command, *args, **kwargs):
        name = command if isinstance(command, str) else next(iter(command), None)
        if name == "ping":
            state["pings"] += 1
            if state["fail"]:
                raise ConnectionFailure("테스트: ping 실패 주입")
        return await original(self, command, *args, **kwargs)

    monkeypatch.setattr(AsyncDatabase, "command", command)
    client = make_client()

    res = client.get("/health")
    assert (res.status_code, res.json()) == (200, {"status": "ok", "db": "ok"})
    pings = state["pings"]
    assert pings >= 1, "/health가 MongoDB ping을 보내지 않음"

    state["fail"] = True
    res = client.get("/health")
    assert res.status_code == 503, res.text
    assert res.json() == {"status": "degraded", "db": "error"}
    assert state["pings"] > pings
    pings = state["pings"]

    state["fail"] = False
    res = client.get("/health")
    assert (res.status_code, res.json()) == (200, {"status": "ok", "db": "ok"})
    assert state["pings"] > pings


# ---------------------------------------------------------------------------
# AC-021
# ---------------------------------------------------------------------------

# AC-021: 인덱스 생성이 실패한 앱은 DB를 쓰는 요청에 503 DB_UNAVAILABLE을 주고, 되돌리면 정상 동작한다
def test_ac_021_requests_blocked_until_indexes_ready(monkeypatch, make_client, mongo_db, auth_headers,
                                                     valid_survey_answers, check_error):
    import app.db as db_module
    import app.main as main_module
    from pymongo.errors import ServerSelectionTimeoutError

    original = db_module.ensure_indexes

    async def broken(*args, **kwargs):
        raise ServerSelectionTimeoutError("테스트: 인덱스 생성 실패")

    monkeypatch.setattr(db_module, "ensure_indexes", broken)
    if hasattr(main_module, "ensure_indexes"):  # main이 이름을 직접 가져다 쓰는 경우도 막는다
        monkeypatch.setattr(main_module, "ensure_indexes", broken)

    client = make_client()
    db = mongo_db()
    users_before = db["users"].count_documents({})
    answers = valid_survey_answers(client)  # /meta는 DB를 쓰지 않는다

    res = client.put(f"{PREFIX}/survey", json={"answers": answers}, headers=auth_headers)
    assert res.status_code == 503, res.text
    check_error(res.json(), "DB_UNAVAILABLE")

    res = signup(client, "blocked@example.com")
    assert res.status_code == 503, res.text
    check_error(res.json(), "DB_UNAVAILABLE")

    assert db["surveys"].count_documents({}) == 0
    assert db["users"].count_documents({"email": "blocked@example.com"}) == 0
    assert db["users"].count_documents({}) == users_before

    # 인덱스 생성이 다시 성공하도록 되돌린다
    monkeypatch.setattr(db_module, "ensure_indexes", original)
    if hasattr(main_module, "ensure_indexes"):
        monkeypatch.setattr(main_module, "ensure_indexes", original)

    res = client.put(f"{PREFIX}/survey", json={"answers": answers}, headers=auth_headers)
    assert res.status_code == 200, res.text
    res = signup(client, "blocked@example.com")
    assert res.status_code == 201, res.text
    assert_required_indexes(db)
