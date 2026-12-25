# 타임룸(TimeRoom) 백엔드 작업 지시서 v2

> 코딩 에이전트(Claude Code / Codex)용. DB와 인증은 `TimeRoom_kakao_login.md`가 이 문서보다 우선한다.
> 기준: ① 기획 보고서(완성 기준, 마감 2027-02-20) ② GitHub `jungjjh325/AI-DIARY` (커밋 `44b08ec`) ③ 아티팩트 "AI 일기장"(UX 참고)
> 충돌하면 **이 문서 > 보고서 > 레포·아티팩트** 순서로 따른다.
> 피그마 임시 디자인은 이 문서에 반영하지 않았다.

---

## 0. 에이전트 작업 규칙

1. §8의 단계를 **한 번에 하나씩** 진행한다. 테스트가 통과하면 멈추고 보고한 뒤 다음 지시를 기다린다.
2. 이 문서에 없는 결정이 필요하면 임의로 확정하지 말고 질문한다.
3. 코드 주석과 사용자 안내 메시지는 한국어. 테스트는 API 키 없이 통과해야 한다.

## 1. 기본값 (팀 확정 전, 2주차에 확인)

| 항목 | 기본값 | 비고 |
|---|---|---|
| 스택 | Python 3.11 + FastAPI + MongoDB(PyMongo Async) | 2026-12에 MySQL에서 전환 |
| 방 단위 | **1년에 하나** (일기에 적힌 날짜의 연도) | 2026-12-25 변경(30편마다 하나 → 연도마다 하나). 다른 해의 일기는 섞지 않는다 |
| 방 생성 조건 | 그해 유효 일기 `ROOM_SIZE=30`편 | 한 해에 30~50편을 쓸 것으로 본다 |
| 유효 일기 | `MIN_CHARS_PER_DIARY=100` | |
| 글자 수 합계 조건 | `MIN_TOTAL_CHARS=0` (끔) | 3,000자를 두면 30편을 채워도 방이 안 열릴 수 있음 |
| 인격 생성 시점 | `AUTO_BUILD=true` | 그해 30편이 차면 자동 생성, 그 뒤 5편마다 다시 정한다(2026-12-25 결정). 실패 시 수동 재시도 |
| LLM | `LLMClient` 인터페이스, 첫 구현은 OpenAI | 키·모델명은 환경변수만, 모델 기본값 없음 |
| 음성 인식 | 인터페이스 + 가짜 구현 | 실제 서비스는 미정 |
| 커플 해제 | 공유본 즉시 삭제, 원본 유지 | |
| 일기 삭제 | 공유본과 방 안의 사본도 삭제, 생성된 프로필은 유지 | 프로필의 근거 문장 처리 여부는 팀 확인 |
| 푸시 알림 | 이번 범위 제외 | |

## 2. 만들 기능 (완성 기준)

1. 가입 설문 → 임시 인격 → 첫날부터 대화
2. 일기 쓰기: 텍스트·음성, 사진, 감정 + 감정 이유
3. 그해 일기가 30편 모이면 그 해의 "그 시절의 나" 방 생성, 진행률 표시. 이후 일기로 더 다듬는다
4. 방의 인격과 대화, 답변마다 근거 일기 표시, 지어내지 않기
5. 커플 연결, 고른 일기·사진을 24시간 공유

## 3. 폴더 구조

```
backend/
  app/
    main.py  config.py  db.py  deps.py  errors.py
    schemas/  routers/
    services/   auth, room, persona, chat, survey, users, …  (예정: diary, media, couple, share, cleanup)
    core/       validate.py  templates.py  profile.py  prompts/
    adapters/   llm/  mail/  kakao.py     # (예정: stt/, storage/)
  tests/
  .env.example
  docker-compose.yml   # MongoDB
```

라우터는 입출력만, 규칙은 `services`에 둔다. `core`는 DB·네트워크를 모르는 순수 코드다.

## 4. DB (시각은 UTC)

> MySQL 기준으로 쓴 표다. 필드 뜻은 그대로 쓰고 **MongoDB 컬렉션**으로 옮긴다. id는 ObjectId, UQ는 고유 인덱스다.
> 이미 만든 컬렉션(users, refresh_tokens, surveys, rooms, personas, chat_messages, email_verifications, email_send_logs)의 실제 모습은 `backend/app/db.py`가 기준이다.

```
users            id, email UQ, password_hash, nickname, created_at
refresh_tokens   id, user_id, token_hash, expires_at, revoked_at
diaries          id, user_id, diary_date, content, emotion, emotion_reason,
                 source(text|voice), created_at, updated_at
                 UQ(user_id, diary_date)
media            id, user_id, diary_id NULL, kind(photo|audio), storage_key,
                 mime, size_bytes, created_at
surveys          id, user_id UQ, answers JSON, created_at
rooms            id, user_id, kind(survey|diary), seq,
                 status(collecting|ready|building|built|failed),
                 period_start NULL, period_end NULL, created_at, build_started_at
                 UQ(user_id, kind, seq)
room_diaries     room_id, diary_id, diary_date, content_snapshot
                 PK(room_id, diary_id)
personas         room_id PK, profile JSON, unmatched_evidence JSON, built_at
chat_messages    id, room_id, role(user|assistant), content, mood,
                 evidence_dates JSON, created_at
couples          id, status(active|ended), created_at, ended_at
couple_members   user_id PK, couple_id          # 한 사람은 커플 1개. 해제 시 행 삭제
couple_invites   code PK, inviter_id, expires_at, used_at
shares           id, couple_id, owner_id, diary_id UQ, content_snapshot,
                 shared_at, expires_at (INDEX)
share_media      share_id, media_id
```

- 임시 인격도 `rooms(kind=survey)`로 만들어 **대화 코드를 하나로** 쓴다.
- 방은 만들 때의 일기를 복사해 둔다. 이후 일기를 수정해도 방은 바뀌지 않는다.

## 5. API (`/api/v1`, Bearer JWT)

에러: `{"error": {"code": "...", "message": "한국어 안내"}}`

| 메서드·경로 | 동작 |
|---|---|
| `POST /auth/signup` `/login` `/refresh` `/logout` | 인증 |
| `POST /auth/email/send` | 가입용 이메일 인증번호 |
| `GET /auth/kakao/start`, `POST /auth/kakao`, `POST /auth/kakao/signup` | 카카오 로그인·가입 |
| `DELETE /users/me` | 계정·일기·파일 전부 삭제 |
| `GET /meta` | 감정 목록, 감정 이유 선택지, 설문 문항, 고지 문구 |
| `PUT /survey`, `GET /survey` | 저장 후 임시 인격 방 생성 → `room_id`. **계정당 한 번**, 이미 냈으면 409 `SURVEY_ALREADY_SUBMITTED` |
| `PUT /diaries/{date}` | 생성·수정 `{content, emotion, emotion_reason, source, media_ids}` |
| `GET /diaries?from=&to=`, `GET·DELETE /diaries/{date}` | 목록·상세·삭제 |
| `POST /media` | multipart 업로드 → `media_id` |
| `GET /media/{id}` | 본인 또는 활성 공유를 받은 상대 |
| `POST /media/{id}/transcribe` | 음성 → 텍스트 |
| `GET /rooms`, `GET /rooms/{id}` | 상태, 진행률 `{count, required}`, 프로필 요약 |
| `POST /rooms/{id}/build` | `ready`·`failed`·멈춘 `building`에서 생성 (202). 중복 실행 막기 |
| `POST /rooms/{id}/chat` | `{message, mood}` → `{reply, evidence:[{date, snippet}]}` |
| `GET·DELETE /rooms/{id}/chat` | 기록 조회·초기화 |
| `POST /couple/invites`, `POST /couple/accept` | 초대·연결 (자기 초대, 중복 연결 거부) |
| `GET·DELETE /couple` | 상태·해제 |
| `PUT /diaries/{date}/share` | 24시간 공유 시작 `{media_ids}`. 활성 중이면 시각 유지 |
| `DELETE /diaries/{date}/share` | 공유 취소 |
| `GET /shares/inbox`, `GET /shares/mine` | 활성 공유만, `shared_at`·`expires_at` 포함 |

감정: 기쁨 / 슬픔 / 화남 / 불안 / 평온

## 6. 핵심 로직

### 6.1 방
- 일기에 적힌 날짜의 연도별로 유효 일기를 센다. 일기 방의 `seq`는 연도다.
- 사용자·연도마다 방 하나. `ROOM_SIZE`에 도달하기 전에는 `collecting`, 도달하면 사본을 저장하고 `ready`. 그 뒤에 쓴 같은 해 일기도 같은 방에 더한다.
- 일기 저장·삭제 때 재계산. 같은 요청이 동시에 와도 방이 두 개 생기지 않게 트랜잭션·잠금 처리.

### 6.2 인격 생성
- `ready → building → built | failed`. LLM 호출은 백그라운드에서 하고 그동안 DB 트랜잭션을 열어 두지 않는다.
- 서버 재시작으로 `building`에 멈춘 방은 5분(`BUILD_TIMEOUT_SECONDS`) 뒤 `failed`로 바꾼다. 방을 조회하거나 다시 만들 때 처리한다.
- 임시 인격: 설문용 프롬프트를 `prompts/survey_prompt.txt`로 **새로** 만들고 같은 `Profile` 구조를 쓴다. 근거 문장과 사건 기록은 빈 목록, `추정: true`. 초안은 AI 담당 검토 대상으로 표시한다.
- 설문 방의 `{{시작날짜}}`, `{{끝날짜}}`에는 설문 작성일을 넣는다.

- 일기 인격(실험 단계, 앱에 연결 안 됨, `experiments/yearly_persona/`): 일기마다 후보를 모으고(개수 제한 없음), 30편째와 그 뒤 5편마다(35, 40, 45…) 같은 뜻의 후보를 묶어 일기 전체에서 다시 센다. 읽은 일기의 10%(최소 3편) 이상에서 나오고 반대가 20% 이하인 것만 인격으로 확정한다.
- 가상 일기 실험(2026-12-25): 확정 특징은 30편에서 10~24개, 50편에서 18~22개. 30편 인격의 70~76%가 50편에서도 유지됐다. 진짜 일기로는 아직 확인하지 않았다.

### 6.3 대화와 근거
- LLM에는 system 프롬프트 + 최근 10턴 + 새 메시지만 보낸다.
- `chat_prompt.txt` 뒤에 **서버에서** 출력 지시를 덧붙인다: `{"reply": "...", "evidence_dates": ["YYYY-MM-DD"]}`
- 근거 날짜를 고를 수 있도록 방의 일기(날짜 + 본문)도 별도 섹션으로 함께 붙인다.
- 방에 없는 날짜는 버린다.
- JSON 파싱에 실패하면 응답 전체를 `reply`로, 근거는 빈 목록으로 처리한다.
- 프롬프트의 위험 상황 예외(역할극 중단)는 그대로 두고 서버에서 응답을 바꾸지 않는다.

### 6.4 24시간 공유
- 모든 공유 조회에 `expires_at > now` 조건을 건다.
- 5분마다 만료된 `shares`, `share_media`를 삭제한다. **원본 일기·사진 파일은 지우지 않는다.**
- 공유 중인 일기를 수정하면 사본도 갱신하되 만료 시각은 유지한다.
- 상대가 원본 `diaries`를 읽는 경로는 만들지 않는다.

## 7. 보안

- 비밀번호는 argon2. 비밀값은 환경변수만, `.env`는 커밋 금지.
- 모든 조회는 토큰의 `user_id` 기준. 남의 데이터는 404.
- 업로드는 형식·크기 제한, 파일명은 서버에서 생성.
- 일기 본문·프롬프트·LLM 응답은 로그에 남기지 않는다.
- 사용자별 하루 인격 생성·대화 횟수 제한.
- `GET /meta` 고지: AI가 만든 모방이며 실제 과거의 내가 아님 / 일기가 외부 AI API로 전송됨.

## 8. 작업 단계 (보고서 일정 기준)

| 단계 | 시기 | 내용 | 통과 조건 |
|---|---|---|---|
| 1 ✅ | ~12/20 | 골격, 설정, DB, 에러 형식, `/health` | 테스트 실행 |
| 2 ✅ | 12/21~27 | 인증, `/meta`, `core` 이식, LLM 가짜 구현, 설문 + 임시 인격 + 대화 | 가입 → 설문 → 대화 |
| 3 | 12/28~1/3 | 일기, 미디어, STT 인터페이스 | 같은 날짜 수정, 타인 접근 404 |
| 4 | 1/4~10 | 방, 진행률, 인격 생성 | 29편 미생성, 30편 생성, 2회 실패 후 성공, 3회 실패 `failed` |
| 5 | 1/11~17 | 일기 방 대화 + 근거 | 10턴 제한, 방 밖 날짜 제거, JSON 실패 대응 |
| 6 | 1/18~24 | 커플, 공유, 만료 정리 | 시간 고정 테스트로 만료 전후 확인, 원본 유지 |
| 7 | 1/25~2/7 | 횟수 제한, Dockerfile, DEPLOY.md, 시드 데이터 | 새 환경에서 실행 |

아직 안 만든 §5의 경로(일기·미디어·커플·공유)는 예시 응답을 주는 목(mock)으로 `/docs`에 노출되어 있다. 각 단계에서 실제 구현으로 바꾼다.
