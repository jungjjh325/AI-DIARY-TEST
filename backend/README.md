# 타임룸(TimeRoom) 백엔드

FastAPI + MongoDB(PyMongo Async API). 작업 지시서는 `../docs/TimeRoom_backend_v2.md`.

**현재 상태:** 인증(이메일 인증번호 가입·로그인, 카카오 로그인, 토큰 갱신·로그아웃)·탈퇴·설문(임시 인격)·방·대화·`/meta`는 실제로 MongoDB에 저장되며 동작한다. 일기·미디어·커플·공유는 아직 목(mock)이고 응답 헤더 `X-Mock: true`로 구분한다(이 경로도 실제 로그인 토큰이 필요). 응답 모양은 실제 구현에서도 그대로 유지한다. 프론트는 `/docs`(또는 `/openapi.json`)를 계약서로 쓰면 된다.

## 실행

### 1. 패키지 설치

```bash
cd backend && pip install -r requirements-dev.txt
```

### 2. MongoDB 켜기 (replica set 필요)

가입·설문·대화 저장에 트랜잭션을 쓰기 때문에 MongoDB를 **replica set**(이름 `rs0`)으로 켜야 한다. 서버 한 대짜리 replica set이면 충분하다. 아래 둘 중 편한 방법을 고른다.

**방법 A. Docker로 켜기 (추천)**

```bash
docker compose up -d
```

처음 켤 때 replica set 설정(`rs.initiate`)까지 자동으로 한다. `docker compose ps`에서 `healthy`가 보이면 준비된 것이다. 이 DB는 비밀번호가 없는 로컬 전용이라 이 PC(`127.0.0.1`)에서만 접속된다.

**방법 B. 직접 설치한 MongoDB로 켜기**

MongoDB 8(Community Server)과 `mongosh`를 설치한 뒤, 데이터 폴더를 하나 만들고 replica set 옵션으로 켠다.

```bash
mkdir -p ~/mongo-data
mongod --replSet rs0 --bind_ip 127.0.0.1 --port 27017 --dbpath ~/mongo-data
```

다른 터미널에서 **처음 한 번만** replica set을 만든다.

```bash
mongosh --eval "rs.initiate({_id: 'rs0', members: [{_id: 0, host: '127.0.0.1:27017'}]})"
```

`mongosh --eval "db.hello().isWritablePrimary"`가 `true`면 준비된 것이다. 다음부터는 `mongod ...` 명령만 다시 실행하면 된다.

### 3. `.env` 만들기

```bash
cp .env.example .env
```

`.env`에서 확인할 값:

| 키 | 설명 |
|---|---|
| `MONGODB_URI` | MongoDB 주소. 로컬(위 방법 A·B)은 기본값 `mongodb://127.0.0.1:27017/?replicaSet=rs0&directConnection=true` 그대로 둔다. MongoDB Atlas를 쓰면 Atlas에서 복사한 `mongodb+srv://...` 주소를 넣는다 |
| `MONGODB_DB` | DB 이름. 기본 `timeroom` |
| `JWT_SECRET` | **꼭 넣는다.** 길고 무작위인 값(`python -c "import secrets; print(secrets.token_urlsafe(48))"`). 없으면 로그인 경로가 500 `SERVER_MISCONFIGURED` |
| `LLM_PROVIDER` | `fake`면 OpenAI 키 없이 정해진 답을 준다(프론트 개발용). 실제 AI는 `openai` |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | `LLM_PROVIDER=openai`일 때만 필요 |
| `EMAIL_VERIFICATION_REQUIRED` | `true`면 이메일 가입에 인증번호가 필요하다. 운영에서는 `true`로 둔다 |
| `SMTP_USER`, `SMTP_PASSWORD` | 인증 메일을 보낼 계정(Gmail은 앱 비밀번호). 비면 인증번호 발송만 500 `SERVER_MISCONFIGURED`. 인증번호는 서버 창이나 로그에 표시하지 않는다 |
| `KAKAO_REST_API_KEY`, `KAKAO_CLIENT_SECRET`, `KAKAO_REDIRECT_URIS` | 카카오 로그인. 하나라도 비면 카카오 로그인만 500 `SERVER_MISCONFIGURED` |
| `KAKAO_DEV_FRONT_URL` | 개발용. `/auth/kakao/callback`을 열어 결과를 이 주소로 넘긴다. 운영에서는 비운다 |
| `BUILD_TIMEOUT_SECONDS` | 인격 생성 제한 시간(초, 기본 300). 넘으면 방이 `failed`가 되어 다시 만들 수 있다 |
| `CORS_ORIGINS` | 프론트 개발 서버 주소(쉼표로 여러 개) |

`.env`에는 비밀값이 들어가므로 절대 커밋하지 않는다.

### 4. 서버 켜기

```bash
uvicorn app.main:app --reload
```

http://127.0.0.1:8000/health 가 `{"status":"ok","db":"ok"}`면 MongoDB까지 연결된 것이다(`503`이면 MongoDB가 꺼져 있거나 주소가 틀림). 인덱스는 서버가 켜질 때 자동으로 만든다(따로 마이그레이션 명령 없음).

http://127.0.0.1:8000/docs 에서 API 목록을 보고 바로 호출해 볼 수 있다. `POST /auth/signup`으로 가입해서 받은 `access_token`을 오른쪽 위 **Authorize**에 넣으면 인증이 필요한 경로도 호출할 수 있다.

## 테스트

테스트도 실제 MongoDB(replica set)가 필요하다. 위 2단계처럼 MongoDB를 켜 두면 테스트마다 임시 DB(`timeroom_test_...`)를 만들고 끝나면 지운다. 다른 주소를 쓰려면 `TEST_MONGODB_URI`를 준다. MongoDB에 닿지 않으면 테스트는 건너뛰지 않고 이유를 한국어로 알리며 실패한다.

저장소 루트에서:

```bash
harness test
```

하네스 없이:

```bash
python3 -m pytest backend/tests -q -c backend/pytest.ini --rootdir=. --import-mode=importlib
```

## 프론트 연동 메모

- 기본 주소: `/api/v1`. 서버 상태: `/health`.
- ID: 사용자·방·대화 메시지의 `id`(`user.id`, `room_id` 등)는 24자 문자열(MongoDB ObjectId, 예: `"65a1f0c2e4b0a1b2c3d4e5f6"`)이다. 숫자로 바꾸지 말고 문자열 그대로 쓴다. 형식이 틀린 ID는 404 `NOT_FOUND`.
- 에러는 항상 `{"error": {"code": "...", "message": "한국어 안내"}}`. `code`로 분기하고 `message`는 그대로 보여 줘도 된다.
- 인증: `Authorization: Bearer <access_token>`. 없거나 무효하면 401 `UNAUTHORIZED`, 만료(30분)면 401 `TOKEN_EXPIRED` → `POST /auth/refresh`로 새 토큰을 받는다. refresh 토큰은 한 번 쓰면 폐기되고 새로 온다(14일). refresh도 401이면 다시 로그인.
- 이메일 가입: `POST /auth/email/send` `{email}` → 메일로 온 6자리 번호를 `POST /auth/signup`의 `code`에 넣는다. 번호는 5분 유효, 5번 틀리면 폐기, 재발송은 1분 뒤. 틀리면 400 `INVALID_EMAIL_CODE`, 없으면 400 `EMAIL_CODE_REQUIRED`.
- 카카오: `GET /auth/kakao/start`의 `authorize_url`에 `&state=무작위값`을 붙여 이동 → 돌아온 `state` 확인 → `POST /auth/kakao` `{code, redirect_uri}`. 기존 회원은 토큰, 처음이면 `{signup_required, signup_token, nickname}` → `POST /auth/kakao/signup` `{signup_token, nickname}`(10분 안).
- **`user.email`은 카카오 회원이면 `null`이다.**
- 설문: 계정당 한 번만 낼 수 있다(이미 냈으면 409 `SURVEY_ALREADY_SUBMITTED`). `GET /survey`가 404면 아직 안 낸 것이다. `PUT /survey`는 바로 응답하고 방은 `building`. `GET /rooms/{room_id}`를 몇 초마다 확인해 `built`가 되면 대화, `failed`면 `POST /rooms/{id}/build`로 다시 시도.
- 대화: `POST /rooms/{id}/chat` → `{reply, evidence}`. 방이 `built`가 아니면 409 `ROOM_NOT_READY`, AI 실패는 502 `LLM_ERROR`(다시 보내면 됨).
- CORS: `.env`의 `CORS_ORIGINS`에 프론트 개발 서버 주소를 쉼표로 넣는다.
- `GET /meta`의 `emotion_reasons`, `survey_questions`는 팀 확정 전 임시값(`provisional: true`). 값은 `app/core/meta_values.py`.
