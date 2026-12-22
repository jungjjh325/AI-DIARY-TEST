# TimeRoom 백엔드: MySQL에서 MongoDB로 전환 (카카오 지시서 1단계)

## 배경/목표
작업 지시서 `docs/TimeRoom_kakao_login.md` §6 1단계. DB를 MongoDB로 바꾸고 SQLAlchemy·Alembic·MySQL(PyMySQL)을 걷어 낸다. 다음 단계(카카오 로그인·전화번호 인증·관리자)는 MongoDB 위에서 만든다.
통과 조건은 F-002에서 만든 "가입 → 설문 → 대화" 흐름이 MongoDB 위에서 그대로 동작하는 것이다. 테스트는 LLM 키 없이 가짜 LLM으로 통과해야 한다.

가정 (questions.md 라운드 1 답변 포함):
- 드라이버는 PyMongo Async API(`AsyncMongoClient`)다. Motor는 쓰지 않는다.
- 접속 설정은 환경변수 `MONGODB_URI`, `MONGODB_DB`로 받는다. `DATABASE_URL`은 없앤다. 로컬 기본값(docker 단일 노드 replica set)은 설계에서 정한다. 계정·비밀번호가 들어간 운영 URI(Atlas)는 환경변수로만 받는다.
- MongoDB는 트랜잭션을 쓰려고 replica set으로 돌린다. 로컬은 docker 단일 노드 replica set, 운영은 Atlas.
- 여러 컬렉션을 함께 바꾸는 작업(refresh 토큰 교체, 설문 재제출로 인격 교체와 대화 기록 삭제, 탈퇴)은 트랜잭션 안에서 처리한다.
- 테스트는 `TEST_MONGODB_URI`가 가리키는 실제 MongoDB를 쓴다. 기본값은 설계에서 정하며 `mongodb://127.0.0.1:27017/?replicaSet=rs0` 같은 로컬 값이다. 테스트마다 이름이 겹치지 않는 임시 DB를 만들고 끝나면 지운다. MongoDB에 연결할 수 없으면 테스트를 건너뛰지 않고 실패시키며 이유를 한국어로 알린다.
- 사용자 ID와 방 ID는 ObjectId를 24자 소문자 hex 문자열로 바꿔 쓴다. API 계약에서 `user.id`·`room_id`·`id`가 정수에서 문자열로 바뀐다. ObjectId 형식이 아닌 경로 ID는 없는 ID와 똑같이 404 `NOT_FOUND`로 처리한다.
- users 문서는 1단계에서 기존 필드(`email`, `password_hash`, `nickname`, `created_at`)와 응답에 나오지 않는 내부 필드 `rev`만 둔다. 지시서 §2의 `kakao_id`·`phone`·`phone_verified_at`는 2단계, `role`·`status`는 3단계(관리자)에서 추가한다. 이메일·비밀번호 가입과 로그인은 1단계에서 유지하고 2단계에서 카카오로 바꿀 때 없앤다.
- surveys·rooms·personas·chat_messages는 F-002(v2 지시서 §4)의 필드를 그대로 문서로 옮긴다. 시각은 UTC로 저장한다.
- MySQL에 있던 데이터는 옮기지 않는다. 운영 데이터가 없으므로 새 DB에서 시작한다.
- F-002에서 잠근 테스트(`test_f002_*.py`, `conftest.py`, `test_migrations.py`)는 SQLAlchemy를 직접 쓴다. 이 테스트들은 F-003 테스트로 다시 쓰되, 검증하는 동작은 그대로 두고 DB 접근만 MongoDB로 바꾼다. Alembic 마이그레이션 테스트는 인덱스 생성 테스트로 바꾼다.
- 일기·미디어·커플·공유 경로는 목(mock)으로 그대로 둔다. 해당 컬렉션은 그 단계에서 설계한다.

## 범위 밖 (Non-goals)
- 카카오 로그인, 전화번호 인증, `phone_verifications`·`sms_send_logs` 컬렉션 (2단계)
- users의 `kakao_id`·`phone`·`phone_verified_at` 필드와 그 고유 인덱스 (2단계)
- users의 `role`·`status` 필드, 관리자 API, `scripts.set_admin` (3단계)
- 이메일·비밀번호 가입과 로그인 제거 (2단계에서 카카오로 바꿀 때 제거)
- 일기·미디어·커플·공유 컬렉션 설계와 실제 동작 (목으로 유지)
- 기존 MySQL·SQLite 데이터를 MongoDB로 옮기는 마이그레이션 스크립트
- Atlas 클러스터 만들기와 운영 배포
- 실제 OpenAI API 호출 테스트 (가짜 LLM만 사용)
- MongoDB 없이 돌아가는 인메모리 가짜 DB 구현
- F-002 동작 변경 (응답 규칙·에러 코드·상태 전이는 그대로. ID 타입만 문자열로 바뀜)

## 완료 조건
### AC-001: SQLAlchemy·Alembic·MySQL 의존성과 파일이 사라지고 PyMongo로 바뀐다
- Given: 전환을 마친 `backend/` 폴더
- When: `requirements*.txt`, 폴더 구조, `app`·`tests` 아래 Python 코드의 import를 확인한다
- Then: `requirements*.txt`에 `sqlalchemy`·`alembic`·`pymysql`·`motor`가 없고 `pymongo`가 있다. `backend/alembic/` 폴더와 `alembic.ini`가 없다. `app`·`tests`의 어떤 파일도 `sqlalchemy`·`alembic`·`pymysql`·`motor`를 import하지 않는다. DB 접근 코드는 `pymongo`의 `AsyncMongoClient`를 쓴다

### AC-002: 설정은 MONGODB_URI·MONGODB_DB를 읽고 DATABASE_URL은 없다
- Given: `app.config.Settings`
- When: 환경변수 `MONGODB_URI`, `MONGODB_DB`를 주고 설정을 만든다. 환경변수를 주지 않고도 만든다
- Then: 준 값이 그대로 들어가고, 주지 않으면 설계에서 정한 로컬 기본값이 들어간다. `Settings`에 `DATABASE_URL` 필드가 없다. `.env.example`에 `MONGODB_URI`·`MONGODB_DB`가 있고 `DATABASE_URL`은 없다. `docker-compose.yml`은 MySQL 대신 replica set 옵션(`--replSet`)으로 실행되는 MongoDB 서비스를 정의하고, 포트는 `127.0.0.1`에만 연다(`127.0.0.1:27017:27017`)

### AC-003: 앱 시작 시 필요한 인덱스를 만들고 여러 번 실행해도 오류가 없다
- Given: 비어 있는 임시 MongoDB DB
- When: 인덱스 생성 함수를 두 번 연달아 실행한 뒤 각 컬렉션의 인덱스 목록을 조회한다
- Then: 두 번 모두 오류가 없고, 다음 인덱스가 있다: `users.email` 부분 고유(`unique=True`, `partialFilterExpression={"email": {"$type": "string"}}`), `refresh_tokens.token_hash` 고유, `refresh_tokens.expires_at` TTL(`expireAfterSeconds` 0), `surveys.user_id` 고유, `rooms`의 `(user_id, kind, seq)` 고유. `phone_verifications`·`sms_send_logs` 컬렉션의 인덱스는 만들지 않는다

### AC-004: 고유 인덱스가 중복 문서를 막는다
- Given: 인덱스를 만든 임시 DB
- When: 같은 `email`의 users 문서, 같은 `token_hash`의 refresh_tokens 문서, 같은 `user_id`의 surveys 문서, 같은 `(user_id, kind, seq)`의 rooms 문서를 각각 두 번 넣는다
- Then: 네 경우 모두 두 번째 삽입이 중복 키 오류로 실패하고, 컬렉션마다 문서가 1개만 남는다. 반면 `email` 필드가 없는 users 문서 두 개는 둘 다 들어간다. 대소문자만 다른 이메일로 `POST /api/v1/auth/signup`을 두 번 하면 두 번째는 409 `EMAIL_TAKEN`이다

### AC-005: /health는 MongoDB ping으로 상태를 알려 준다
- Given: 테스트 MongoDB에 연결된 앱, 그리고 닿지 않는 주소(예: 닫힌 포트)를 `MONGODB_URI`로 준 앱
- When: 각각 인증 헤더 없이 `GET /health`를 호출한다
- Then: 연결된 앱은 200과 `{"status": "ok", "db": "ok"}`, 닿지 않는 앱은 5초 안에 503과 `{"status": "degraded", "db": "error"}`를 돌려준다. `/api/v1/health`는 404다

### AC-006: 가입·로그인 응답의 사용자 ID가 ObjectId 문자열이다
- Given: 아직 가입하지 않은 이메일
- When: `POST /api/v1/auth/signup`으로 가입하고 같은 정보로 `POST /api/v1/auth/login`한다
- Then: 가입은 201, 로그인은 200이고 두 응답의 `user.id`는 같은 값이며 정규식 `^[0-9a-f]{24}$`에 맞는 문자열이다. users 컬렉션의 해당 문서 `_id`를 hex로 바꾼 값과 같고, 문서의 `password_hash`는 argon2 해시(`$argon2`로 시작)이며 비밀번호 원문은 어디에도 없다

### AC-007: 방 ID가 ObjectId 문자열이고 잘못된 ID는 404다
- Given: 설문을 제출해 설문 방이 있는 사용자
- When: `PUT /api/v1/survey` 응답의 `room_id`와 `GET /api/v1/rooms` 목록의 `id`를 확인하고, `GET /api/v1/rooms/{id}`를 형식이 틀린 ID(`123`, `not-an-id`), 형식은 맞지만 없는 ObjectId, 다른 사용자의 방 ID로 각각 호출한다
- Then: `room_id`와 목록의 `id`는 `^[0-9a-f]{24}$`에 맞는 같은 문자열이다. 틀린 형식·없는 ID·남의 방 모두 404 `NOT_FOUND`이며 500이나 422가 아니다. `POST·GET·DELETE /rooms/{id}/chat`, `POST /rooms/{id}/build`도 형식이 틀린 ID에 404 `NOT_FOUND`를 준다

### AC-008: refresh 토큰은 해시로 저장되고 TTL이 아직 안 지운 만료 토큰도 거부한다
- Given: 로그인한 사용자, 그리고 refresh_tokens에 `expires_at`이 **앱 시계** 기준 1초 이전인 문서를 직접 넣은 경우. 이 문서는 MongoDB 서버 시각 기준으로는 아직 미래라 TTL이 지우지 않는다(TTL 정리가 아직 안 돌아 남아 있는 상태를 흉내 냄). refresh 호출 직전에 문서가 DB에 남아 있음을 확인한다
- When: 받은 refresh 토큰을 확인하고, 만료 문서에 해당하는 토큰 원문으로 `POST /api/v1/auth/refresh`를 호출한다
- Then: refresh_tokens 문서에는 토큰 원문이 없고 `token_hash`만 있다. 만료 문서가 DB에 남아 있어도 refresh는 401 `INVALID_REFRESH_TOKEN`이다

### AC-009: refresh 토큰 교체·재사용 거부·로그아웃이 MongoDB에서 그대로 동작한다
- Given: 로그인해서 받은 refresh 토큰
- When: 같은 토큰으로 `POST /api/v1/auth/refresh`를 두 번 호출하고, 새로 받은 토큰으로 `POST /api/v1/auth/logout`을 한 뒤 그 토큰으로 refresh를 시도한다
- Then: 첫 refresh는 200과 새 토큰 쌍, 두 번째는 401 `INVALID_REFRESH_TOKEN`이다. 로그아웃은 204이고 이후 refresh는 401 `INVALID_REFRESH_TOKEN`이다. 사용한 토큰과 로그아웃한 토큰의 문서에는 `revoked_at`이 기록되어 있다

### AC-010: 탈퇴하면 그 사용자의 모든 컬렉션 문서가 지워진다
- Given: 설문 방에서 대화를 2턴 한 사용자 A와, 같은 상태의 다른 사용자 B
- When: A가 `DELETE /api/v1/users/me`를 호출한다
- Then: 204이고, A의 users·refresh_tokens·surveys·rooms 문서와 A의 방에 딸린 personas·chat_messages 문서가 0개다. B의 문서는 개수가 그대로다. A의 이전 access 토큰으로 `GET /api/v1/rooms`를 호출하면 401이다

### AC-011: 탈퇴 도중 실패하면 아무것도 지워지지 않는다
- Given: 설문과 대화 기록이 있는 사용자, 그리고 탈퇴 처리 중 마지막 컬렉션 삭제 단계에서 예외가 나도록 바꾼 앱
- When: `DELETE /api/v1/users/me`를 호출한다
- Then: 204가 아니라 오류 응답(500 계열, 공통 에러 형식)이고, 그 사용자의 users·refresh_tokens·surveys·rooms·personas·chat_messages 문서 개수가 호출 전과 같다

### AC-012: 설문 저장과 재제출이 MongoDB 문서로 동작한다
- Given: 로그인한 사용자, 가짜 LLM이 올바른 프로필 JSON을 돌려줌
- When: 설문을 제출하고, 설문 방에서 대화를 2턴 한 뒤 다른 답으로 설문을 다시 제출한다
- Then: surveys에는 그 사용자의 문서가 1개뿐이고 답이 두 번째 값으로 바뀌어 있다. rooms에는 `kind=survey, seq=1` 문서가 1개뿐이며 두 번 모두 같은 `room_id`가 돌아온다. 방은 새 프로필로 `built`, personas에는 그 방의 문서가 1개, chat_messages에는 그 방의 문서가 0개다

### AC-013: 같은 사용자의 설문 동시 제출에도 설문과 방이 하나씩만 생긴다
- Given: 아직 설문을 내지 않은 사용자
- When: 같은 토큰으로 `PUT /api/v1/survey`를 동시에 2번 보낸다
- Then: 두 요청 모두 500이 아니고, 두 요청이 받은 `room_id`가 같다. surveys에 그 사용자의 문서가 1개, rooms에 `kind=survey` 문서가 1개다

### AC-014: 대화 기록이 순서대로 저장되고 최근 10턴만 LLM에 보낸다
- Given: `built` 상태의 설문 방에서 이미 12턴 대화한 사용자
- When: 13번째 메시지를 보내고 `GET /api/v1/rooms/{id}/chat`을 호출한다
- Then: LLM에 보낸 메시지는 system 1개 + 최근 10턴(20개) + 새 메시지 1개, 총 22개이고, 최근 10턴은 저장된 시간 순서와 같다. 기록 조회는 26개 메시지를 보낸 순서대로(사용자·답 번갈아) 돌려준다

### AC-015: 대화할 수 없는 경우 MongoDB에 기록이 남지 않는다
- Given: `built`가 아닌 방, 다른 사용자의 방, LLM 호출이 실패하는 경우
- When: 각각 `POST /api/v1/rooms/{id}/chat`을 보낸다
- Then: 각각 409 `ROOM_NOT_READY`, 404 `NOT_FOUND`, 502 `LLM_ERROR`이고 chat_messages 문서 수가 호출 전과 같다. 또한 가짜 LLM이 답을 돌려주기 직전에 같은 방의 대화 기록을 지우면(`DELETE /rooms/{id}/chat`을 LLM 호출 안에서 실행하도록 한 가짜 LLM), 그 대화 요청은 409 `ROOM_NOT_READY`이고 초기화 뒤 chat_messages 문서가 0개다

### AC-016: F-002 완료 조건의 동작이 MongoDB에서 그대로 통과한다
- Given: F-002 `spec.md`의 AC-001~AC-018과, 그 동작을 MongoDB 기반으로 다시 쓴 F-003 테스트
- When: `pytest`를 실행한다
- Then: 가입·중복 이메일 409 `EMAIL_TAKEN`·로그인 401 `INVALID_CREDENTIALS`·토큰 만료 401 `TOKEN_EXPIRED`·core 모듈 규칙·설문 검증 422 `VALIDATION_ERROR`·인격 생성 3회 시도와 `failed`·`POST /rooms/{id}/build` 202와 409 `ROOM_NOT_BUILDABLE`·LLM 응답 JSON 실패 처리·대화 기록 삭제 204를 검증하는 테스트가 모두 통과한다. 응답 코드·에러 코드는 F-002와 같고 ID 값만 문자열이다. `tests/test_migrations.py`와 SQLAlchemy를 쓰는 F-002 테스트 파일은 없다

### AC-017: 가입 → 설문 → 대화가 한 흐름으로 동작한다
- Given: 가짜 LLM과 테스트용 임시 MongoDB DB를 쓰는 새 앱
- When: 가입 → `/meta` 조회 → 설문 제출 → 방 상태 조회 → 대화 2번 → 기록 조회를 차례로 한다
- Then: 모든 요청이 성공하고 방은 `built`, 기록에 4개 메시지가 있다. 실제 구현 경로(auth·users·survey·rooms·meta) 응답에는 `X-Mock` 헤더가 없고, 목으로 남은 경로(일기·미디어·커플·공유)는 유효한 토큰으로 호출하면 `X-Mock: true`, 토큰이 없으면 401이다

### AC-018: 테스트마다 임시 DB를 만들고 끝나면 지운다
- Given: `TEST_MONGODB_URI`가 가리키는 실제 MongoDB(replica set)
- When: 전체 테스트를 실행하고, 끝난 뒤 그 서버의 DB 목록을 조회한다
- Then: 테스트끼리 같은 DB 이름을 쓰지 않으며(한 테스트가 넣은 문서가 다른 테스트에 보이지 않음), 실행이 끝나면 테스트가 만든 임시 DB가 하나도 남아 있지 않다. LLM 키(`OPENAI_API_KEY`) 없이 통과한다

### AC-019: MongoDB에 연결할 수 없으면 테스트가 이유를 알리고 실패한다
- Given: `TEST_MONGODB_URI`를 닿지 않는 주소로 준 환경
- When: DB가 필요한 테스트를 실행한다
- Then: 테스트는 건너뛰기(skip)가 아니라 실패로 끝나고, 출력에 MongoDB 연결 실패와 `TEST_MONGODB_URI`를 확인하라는 한국어 안내가 있다. 안내에 URI의 비밀번호 부분은 나오지 않는다

### AC-020: 비밀값과 토큰은 로그에 남지 않는다
- Given: 로그를 모두 잡는 설정(DEBUG 수준)과 비밀번호가 들어간 `MONGODB_URI`
- When: 앱 시작 → 가입 → 로그인 → refresh → 로그아웃 → `/health`를 차례로 호출한다
- Then: 잡힌 로그 어디에도 비밀번호 원문, access 토큰, refresh 토큰, `JWT_SECRET` 값, `MONGODB_URI`의 비밀번호 부분이 없다. 또 요청 처리 중 메시지에 표식 문자열이 든 `PyMongoError`가 나도록 바꾼 경우, 응답은 500 `INTERNAL_ERROR`(공통 형식)이고 잡힌 로그에 그 표식 문자열과 traceback이 없다

### AC-021: 인덱스가 준비되기 전에는 DB를 쓰는 요청을 막고, 준비되면 풀린다
- Given: 앱 시작 때 인덱스 생성이 실패하도록(`db.ensure_indexes`가 예외를 내게) 바꾼 앱
- When: 인증 헤더와 함께 `PUT /api/v1/survey`, 인증 없이 `POST /api/v1/auth/signup`을 호출하고, 인덱스 생성이 다시 성공하도록 되돌린 뒤 같은 요청을 다시 보낸다
- Then: 처음 두 요청은 503 `DB_UNAVAILABLE`(공통 에러 형식, 한국어 메시지)이고, surveys 문서가 0개이며 가입하려던 이메일의 users 문서가 없다(`make_client`가 넣은 고정 사용자 수는 그대로). 되돌린 뒤의 요청은 정상 응답(설문 200, 가입 201)이고 그 시점에 AC-003의 인덱스가 모두 있다

### AC-022: 탈퇴가 끝난 사용자의 늦게 도착한 요청은 문서를 만들지 않는다
- Given: 가입한 사용자 A, 그리고 인증 의존성(`get_current_user`)이 탈퇴 전에 읽어 둔 A의 사용자 문서를 그대로 돌려주도록 바꾼 앱(인증을 통과한 뒤 탈퇴가 끝난 상황을 흉내 냄)
- When: A의 users 문서를 지운 뒤 `PUT /api/v1/survey`를 호출한다
- Then: 401 `UNAUTHORIZED`이고 A의 `user_id`로 된 surveys·rooms 문서가 0개다

