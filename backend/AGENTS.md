# backend/AGENTS.md — 타임룸 백엔드 작업 규칙

> 루트의 `AGENTS.md`는 터미널·Streamlit 프로토타입용이다. **이 폴더(backend/)에는 이 파일을 적용한다.**
> 기준 문서: `docs/TimeRoom_backend_v2.md` (작업 지시서). 충돌하면 지시서 > 이 파일.

## 진행 방식: 하네스(jungjjh325/harness)
- 지시서 §9의 단계 하나 = 하네스 피처 하나 (`harness new "..."`). 한 번에 한 단계만.
- 순서: `/h-spec` → `/h-design` → 게이트①(사람) → `/h-tests` → 게이트②(사람, 테스트 잠금) → `/h-build` → `/h-verify`.
- `harness approve/reject/unlock/resume`은 사람 전용. AI는 사용자가 채팅으로 명시적으로 요청했을 때만 실행하고, 권한 확인 창에서 사람이 허락한다.
- 잠긴 테스트(`.harness/features/<id>/lock.json`의 파일), `harness.yaml`, `.harness/` 상태 파일은 구현 중 수정 금지.
- 지시서에 없는 결정은 임의로 확정하지 말고 질문한다. 답을 `questions.md`에 남긴다.

## 기술 규칙
- Python 3.11+, FastAPI, MongoDB(PyMongo Async API, `AsyncMongoClient`). SQLAlchemy·Alembic·MySQL은 쓰지 않는다(F-003에서 제거).
- MongoDB는 트랜잭션을 위해 replica set으로 실행한다(로컬: `backend/docker-compose.yml`의 rs0, 또는 Atlas). 설정은 `MONGODB_URI`·`MONGODB_DB`.
- 테스트는 실제 replica set MongoDB가 필요하다. `TEST_MONGODB_URI`(기본 `mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true`)로 지정하고, 테스트마다 임시 DB를 만들고 지운다.
- 여러 문서를 함께 바꾸는 쓰기는 `app.db.run_transaction`(with_transaction)으로 한다. ID는 ObjectId이고 API에는 24자 소문자 hex 문자열로 내보낸다.
- 구조: 라우터는 입출력만, 규칙은 `services/`, `core/`는 DB·네트워크를 모르는 순수 코드, 외부 연동은 `adapters/`(base + 구현 + fake).
- 응답 모델은 `app/schemas`에 두고 OpenAPI가 프론트 계약이다. 필드 변경은 프론트와 먼저 맞춘다.
- 에러는 항상 `{"error": {"code", "message"}}`, 메시지는 한국어. `app.errors.AppError`를 던진다.
- 컬렉션·인덱스는 `app/db.py`의 `ensure_indexes`에서만 정의한다(앱 시작 때 자동 실행, 여러 번 실행해도 안전해야 한다). 이미 배포된 인덱스의 이름·옵션을 바꿀 때는 기존 인덱스 처리 방법을 함께 적는다.
- DB 접속 주소·비밀번호는 로그와 에러 메시지에 그대로 남기지 않는다(`app.db.redact_uri` 사용).

## 이어받는 규칙 (기존 프로토타입에서)
- 비밀값(OPENAI_API_KEY, JWT_SECRET 등)은 환경변수만. 코드·저장소에 넣지 않는다. `.env`는 커밋 금지.
- 모델명은 환경변수 `OPENAI_MODEL`에서만 읽고 코드에 기본값을 두지 않는다. 없으면 한국어로 안내.
- 프롬프트 템플릿은 `{{이름}}` + `str.replace`. 치환 후 `{{`가 남으면 에러. `str.format` 금지.
- `core/prompts/*.txt`는 원문 수정 금지.
- 일기 본문·프롬프트·LLM 응답은 로그와 에러 메시지에 남기지 않는다.
- 코드 주석과 사용자 안내 메시지는 한국어. 테스트는 API 키 없이 통과해야 한다(외부 API는 fake).

## 명령 (저장소 루트에서)
- 테스트: `harness test` (또는 harness.yaml의 commands.test)
- 린트: `cd backend && ruff check app tests`
- MongoDB: `cd backend && docker compose up -d` (또는 `mongod --replSet rs0` 직접 실행, backend/README.md 참고)
- 서버: `cd backend && uvicorn app.main:app --reload` → http://127.0.0.1:8000/docs
