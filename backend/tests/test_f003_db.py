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


def normalize_port(entry):
    """compose ports 항목(짧은 형식 문자열·긴 형식 dict)을 (host_ip, published, target, protocol)로 맞춘다.

    host_ip가 비어 있으면 모든 주소에 연다는 뜻이다. protocol을 적지 않으면 tcp다.
    """
    if isinstance(entry, dict):
        return (str(entry.get("host_ip", "")), str(entry.get("published", "")), str(entry.get("target", "")),
                str(entry.get("protocol", "tcp")).lower())
    value, _, protocol = str(entry).partition("/")
    protocol = (protocol or "tcp").lower()
    parts = value.rsplit(":", 2)
    if len(parts) == 3:
        return (*parts, protocol)
    if len(parts) == 2:
        return ("", parts[0], parts[1], protocol)
    return ("", "", parts[0], protocol)


def image_of(svc):
    return str((svc or {}).get("image", "")).lower()


def is_mongo_image(image):
    """레지스트리 경로·태그·다이제스트를 떼고 저장소 이름이 정확히 mongo인지 본다 (mongo-express 제외)."""
    repository = image.split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0]
    return repository == "mongo"


def mongo_services(text):
    """docker-compose.yml을 읽어 MongoDB 이미지를 쓰는 서비스들을 {이름: 정의}로 돌려준다.

    yaml(PyYAML)은 requirements의 uvicorn[standard]가 함께 설치하는 패키지다.
    """
    import yaml

    data = yaml.safe_load(text) or {}
    services = data.get("services") or {}
    mongos = {name: svc for name, svc in services.items() if is_mongo_image(image_of(svc))}
    return mongos, services


# AC-002: docker-compose.yml은 MySQL 대신 replica set MongoDB 서비스를 정의하고,
#         그 서비스의 포트는 127.0.0.1:27017:27017 하나만 연다
def test_ac_002_docker_compose_mongo_replica_set():
    # 정규화 자체 점검: 짧은 형식·긴 형식은 같은 값, 모든 주소에 여는 매핑은 구분된다
    ok = ("127.0.0.1", "27017", "27017", "tcp")
    assert normalize_port("127.0.0.1:27017:27017") == ok
    assert normalize_port("127.0.0.1:27017:27017/tcp") == ok
    assert normalize_port({"target": 27017, "published": "27017", "host_ip": "127.0.0.1"}) == ok
    assert normalize_port("27017:27017") == ("", "27017", "27017", "tcp")
    assert normalize_port("0.0.0.0:27017:27017") == ("0.0.0.0", "27017", "27017", "tcp")
    # UDP만 여는 매핑은 구분된다
    assert normalize_port("127.0.0.1:27017:27017/udp") != ok
    assert normalize_port({"target": 27017, "published": "27017", "host_ip": "127.0.0.1", "protocol": "udp"}) != ok
    # 이미지 판별: 레지스트리를 적은 mongo는 맞고, mongo-express는 아니다
    assert is_mongo_image("mongo:8.0") and is_mongo_image("docker.io/library/mongo:8.0")
    assert is_mongo_image("mongo@sha256:abc")
    assert not is_mongo_image("mongo-express:1") and not is_mongo_image("mongodb/mongodb-community-server:8.0")

    text = (BACKEND_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    mongos, services = mongo_services(text)
    assert not any("mysql" in image_of(svc) for svc in services.values()), "MySQL 서비스가 남음"
    assert len(mongos) == 1, f"MongoDB 서비스가 하나가 아님: {list(mongos)}"
    svc = next(iter(mongos.values()))
    command = svc.get("command", "")
    command_text = " ".join(map(str, command)) if isinstance(command, list) else str(command)
    assert "--replSet" in command_text, "MongoDB 서비스가 replica set 옵션으로 실행되지 않음"
    ports = [normalize_port(p) for p in svc.get("ports") or []]
    assert ports == [ok], ports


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
