# TimeRoom 작업 지시서: MongoDB 전환 + 카카오 로그인 + 전화번호 인증 + 관리자

> 코딩 에이전트(Claude Code / Codex)용. 목표 기간: 2026년 12월.
> 백엔드 v2 작업지시서와 충돌하면 DB·인증 부분은 이 문서를 따른다.
> **진행 상황(2026-12-24):** MongoDB 전환과 카카오 로그인·가입은 끝났다. 전화번호 인증과 관리자는 아직이다.
> 전화번호 인증 전까지는 4번 다음에 `POST /auth/kakao/signup` `{signup_token, nickname}`으로 바로 가입한다.

## 0. 규칙
- 단계를 하나씩 진행하고, 테스트 통과 후 보고하고 멈춘다.
- 테스트는 카카오·문자·LLM 키 없이 통과해야 한다(가짜 구현 사용).
- 비밀값은 환경변수만. 전화번호·인증번호·토큰은 로그에 남기지 않는다.
- 문서에 없는 결정은 질문한다.

## 1. 결정 사항
| 항목 | 내용 | 상태 |
|---|---|---|
| DB | MongoDB (SQLAlchemy·Alembic·MySQL 제거) | 확정 |
| 로그인 | 카카오 로그인 | 확정 |
| 가입 | 전화번호 인증 필수 | 확정 |
| 관리자 | 관리자 계정 1개 | 확정 |
| 기존 이메일·비밀번호 로그인 | 제거 | 제안 (팀 확인). 결정 전까지 유지하며 이메일 인증번호를 붙였다 |
| 드라이버 | PyMongo Async API (`AsyncMongoClient`). Motor는 지원 종료라 쓰지 않음 | 제안 |
| 문자 발송 | SOLAPI. `adapters/sms/`에 base + solapi + fake | 제안 |
| 카카오 수집 정보 | 회원번호, 닉네임 (이메일·전화번호는 받지 않음) | 제안 |
| MongoDB 실행 | 트랜잭션을 위해 replica set 구성(로컬 docker) 또는 Atlas | 제안 (프론트 리더와 확인) |

## 2. 컬렉션
| 컬렉션 | 필드 | 인덱스 |
|---|---|---|
| users | kakao_id, nickname, phone, phone_verified_at, role(user·admin), status(active·suspended), created_at | kakao_id 고유, phone 고유 |
| refresh_tokens | user_id, token_hash, expires_at, revoked_at | token_hash 고유, expires_at TTL |
| phone_verifications | phone, kakao_id, code_hash, attempts, expires_at | (kakao_id, phone) 고유, expires_at TTL |
| sms_send_logs | phone_hash, sent_at | sent_at TTL 24시간 |
| surveys / rooms / personas / chat_messages | v2 지시서의 필드를 문서로 옮김 | surveys.user_id 고유, rooms (user_id, kind, seq) 고유 |

- TTL 삭제는 즉시가 아니므로 조회 때도 `expires_at > now`를 확인한다.
- 일기·커플·공유 컬렉션은 해당 단계에서 설계한다(지금은 mock 유지).

## 3. 가입·로그인 흐름
1. 프론트가 카카오 로그인 후 인가 코드를 받는다.
2. `POST /api/v1/auth/kakao` `{code, redirect_uri}` → 서버가 카카오 토큰 교환 후 회원번호 조회. `redirect_uri`는 허용 목록만.
3. 기존 회원: access·refresh 토큰 발급.
4. 신규: `{signup_required: true, signup_token, nickname}` (10분 유효, API 접근 불가).
5. `POST /auth/phone/send` `{signup_token, phone}` → 6자리 인증번호 발송.
6. `POST /auth/phone/verify` `{signup_token, phone, code, nickname}` → 계정 생성 + 토큰 발급.

`/auth/refresh`, `/auth/logout`, `DELETE /users/me`는 유지한다.

### 인증번호 규칙
- 유효 3분, 입력 5회 실패 시 폐기
- 재발송 간격 60초, 번호당·가입 시도당 하루 5회, IP 제한 추가
- 전체 하루 발송 상한(`SMS_DAILY_LIMIT`)으로 요금 폭주 방지
- 번호는 숫자만으로 정규화, 국내 휴대폰 번호만 허용
- 이미 가입된 번호는 인증 성공 후에만 알리고 가입 거부

## 4. 관리자
- 관리자도 카카오로 가입한 뒤 `python -m scripts.set_admin --kakao-id <번호>`로 지정한다. 가입 API로는 관리자가 될 수 없다. 이미 다른 관리자가 있으면 거부한다.
- `role`은 매 요청마다 DB에서 확인한다.
- `GET /admin/users` (전화번호는 가운데 가림), `PATCH /admin/users/{id}` `{status}`
- 정지 시 refresh 토큰 폐기, 기존 access 토큰도 차단. 관리자 자신은 정지 불가.
- 관리자도 일기·대화·인격 내용은 볼 수 없다.

## 5. 환경변수
`MONGODB_URI`, `MONGODB_DB`, `KAKAO_REST_API_KEY`, `KAKAO_CLIENT_SECRET`, `KAKAO_REDIRECT_URIS`, `SMS_PROVIDER(fake|solapi)`, `SOLAPI_API_KEY`, `SOLAPI_API_SECRET`, `SMS_SENDER`, `SMS_DAILY_LIMIT`, 기존 JWT·LLM 설정

## 6. 단계
| 단계 | 내용 | 통과 조건 |
|---|---|---|
| 1 ✅ | MongoDB 전환 (설정, 인덱스, 저장 로직, 테스트) | 기존 가입→설문→대화 테스트 통과 |
| 2 (카카오 ✅, 전화번호 ⬜) | 카카오 로그인 + 전화번호 인증(가짜 문자) | 신규·기존 회원 분기, 만료, 5회 실패, 재발송 제한, 번호 중복 |
| 3 | 관리자 | 일반 사용자 403, 정지 즉시 차단 |
| 4 | 실제 카카오·문자 연결, 프론트 연동 | 실기기에서 가입·로그인 성공 |

## 7. 사람이 할 일
**백엔드 리더**
- [x] 카카오 개발자 앱 생성, 카카오 로그인 켜기
- [x] REST API 키에 리다이렉트 URI 등록, 클라이언트 시크릿 확인
- [ ] 닉네임 동의항목 설정
- [ ] SOLAPI 가입, 발신번호 등록(통신서비스 가입증명원 필요), 요금 충전
- [ ] 개인정보 처리방침에 전화번호 수집 목적·보관 기간 추가 (탈퇴 시 삭제)

**프론트 리더와 정할 것**
- [ ] 프론트 기술(React Native·Flutter·웹)과 리다이렉트 방식
- [ ] 화면: 카카오 버튼 → 전화번호 입력 → 인증번호 입력(타이머·재발송) → 닉네임
- [ ] MongoDB 실행 위치
