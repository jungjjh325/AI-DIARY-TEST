# 검증 보고서: F-003-mongodb-migration

- 시각: 2026-12-22T15:51:16.653Z
- 결과: **✅ 통과 (done)**
- 리뷰 되돌림: 0/2

## ⚠ 승인 환경 경고
- 2026-12-22T13:54:24.915Z ⚠ design 승인이 에이전트 환경에서 실행됨(CLAUDECODE, TTY 없음). 직접 승인한 것이 맞는지 확인하세요.
- 2026-12-22T15:20:37.387Z ⚠ tests 승인이 에이전트 환경에서 실행됨(CLAUDECODE, TTY 없음). 직접 승인한 것이 맞는지 확인하세요.

## 1. 테스트 (AC + 회귀)
- 상태: pass (363/363 통과)
- 원본 로그: `.harness/features/F-003-mongodb-migration/runs/verify-tests.log`
- 테스트 잠금: 일치

## 2. 린트 / 타입체크
- lint: 설정 안 됨(건너뜀)
- typecheck: 설정 안 됨(건너뜀)

## 3. AC↔테스트↔작업 추적

| AC | 제목 | 작업 | 테스트 |
|---|---|---|---|
| AC-001 | SQLAlchemy·Alembic·MySQL 의존성과 파일이 사라지고 PyMongo로 바뀐다 | T-009 | backend/tests/test_f003_db.py:108<br>backend/tests/test_f003_db.py:119<br>backend/tests/test_f003_db.py:125<br>backend/tests/test_f003_db.py:138 |
| AC-002 | 설정은 MONGODB_URI·MONGODB_DB를 읽고 DATABASE_URL은 없다 | T-001 | backend/tests/test_f003_db.py:158<br>backend/tests/test_f003_db.py:169<br>backend/tests/test_f003_db.py:183<br>backend/tests/test_f003_db.py:235 |
| AC-003 | 앱 시작 시 필요한 인덱스를 만들고 여러 번 실행해도 오류가 없다 | T-002 | backend/tests/test_f003_db.py:268<br>backend/tests/test_f003_db.py:277<br>backend/tests/test_f003_db.py:287 |
| AC-004 | 고유 인덱스가 중복 문서를 막는다 | T-004 | backend/tests/test_f003_db.py:315<br>backend/tests/test_f003_db.py:329<br>backend/tests/test_f003_db.py:342 |
| AC-005 | /health는 MongoDB ping으로 상태를 알려 준다 | T-003 | backend/tests/test_f003_db.py:357<br>backend/tests/test_f003_db.py:373<br>backend/tests/test_f003_db.py:382 |
| AC-006 | 가입·로그인 응답의 사용자 ID가 ObjectId 문자열이다 | T-004 | backend/tests/test_f003_auth.py:156<br>backend/tests/test_f003_auth.py:181 |
| AC-007 | 방 ID가 ObjectId 문자열이고 잘못된 ID는 404다 | T-006 | backend/tests/test_f003_survey.py:167<br>backend/tests/test_f003_survey.py:182<br>backend/tests/test_f003_survey.py:198 |
| AC-008 | refresh 토큰은 해시로 저장되고 TTL이 아직 안 지운 만료 토큰도 거부한다 | T-004 | backend/tests/test_f003_auth.py:196<br>backend/tests/test_f003_auth.py:216 |
| AC-009 | refresh 토큰 교체·재사용 거부·로그아웃이 MongoDB에서 그대로 동작한다 | T-004 | backend/tests/test_f003_auth.py:248<br>backend/tests/test_f003_auth.py:278<br>backend/tests/test_f003_auth.py:291 |
| AC-010 | 탈퇴하면 그 사용자의 모든 컬렉션 문서가 지워진다 | T-007 | backend/tests/test_f003_auth.py:316 |
| AC-011 | 탈퇴 도중 실패하면 아무것도 지워지지 않는다 | T-007 | backend/tests/test_f003_auth.py:353 |
| AC-012 | 설문 저장과 재제출이 MongoDB 문서로 동작한다 | T-006 | backend/tests/test_f003_survey.py:224<br>backend/tests/test_f003_survey.py:254<br>backend/tests/test_f003_survey.py:270 |
| AC-013 | 같은 사용자의 설문 동시 제출에도 설문과 방이 하나씩만 생긴다 | T-005 | backend/tests/test_f003_survey.py:327 |
| AC-014 | 대화 기록이 순서대로 저장되고 최근 10턴만 LLM에 보낸다 | T-006 | backend/tests/test_f003_chat.py:187<br>backend/tests/test_f003_chat.py:220<br>backend/tests/test_f003_chat.py:233 |
| AC-015 | 대화할 수 없는 경우 MongoDB에 기록이 남지 않는다 | T-006 | backend/tests/test_f003_chat.py:251<br>backend/tests/test_f003_chat.py:265<br>backend/tests/test_f003_chat.py:279<br>backend/tests/test_f003_chat.py:296 |
| AC-016 | F-002 완료 조건의 동작이 MongoDB에서 그대로 통과한다 | T-008 | backend/tests/test_f003_auth.py:499<br>backend/tests/test_f003_auth.py:513<br>backend/tests/test_f003_auth.py:525<br>backend/tests/test_f003_auth.py:534<br>backend/tests/test_f003_auth.py:548<br>backend/tests/test_f003_auth.py:561<br>backend/tests/test_f003_auth.py:569<br>backend/tests/test_f003_auth.py:583<br>backend/tests/test_f003_auth.py:593<br>backend/tests/test_f003_auth.py:614<br>backend/tests/test_f003_auth.py:631<br>backend/tests/test_f003_auth.py:643<br>backend/tests/test_f003_auth.py:656<br>backend/tests/test_f003_auth.py:665<br>backend/tests/test_f003_auth.py:678<br>backend/tests/test_f003_auth.py:691<br>backend/tests/test_f003_auth.py:704<br>backend/tests/test_f003_auth.py:722<br>backend/tests/test_f003_survey.py:435<br>backend/tests/test_f003_survey.py:457<br>backend/tests/test_f003_survey.py:476<br>backend/tests/test_f003_survey.py:492<br>backend/tests/test_f003_survey.py:506<br>backend/tests/test_f003_survey.py:513<br>backend/tests/test_f003_survey.py:538<br>backend/tests/test_f003_survey.py:552<br>backend/tests/test_f003_survey.py:565<br>backend/tests/test_f003_survey.py:583<br>backend/tests/test_f003_survey.py:592<br>backend/tests/test_f003_survey.py:603<br>backend/tests/test_f003_survey.py:620<br>backend/tests/test_f003_survey.py:634<br>backend/tests/test_f003_survey.py:646<br>backend/tests/test_f003_survey.py:657<br>backend/tests/test_f003_survey.py:691<br>backend/tests/test_f003_chat.py:342<br>backend/tests/test_f003_chat.py:360<br>backend/tests/test_f003_chat.py:396<br>backend/tests/test_f003_chat.py:409<br>backend/tests/test_f003_chat.py:421<br>backend/tests/test_f003_chat.py:434<br>backend/tests/test_f003_chat.py:446<br>backend/tests/test_f003_chat.py:460<br>backend/tests/test_f003_chat.py:467<br>backend/tests/test_f003_chat.py:477<br>backend/tests/test_f003_chat.py:487<br>backend/tests/test_f003_chat.py:506<br>backend/tests/test_f003_chat.py:516<br>backend/tests/test_f003_chat.py:530<br>backend/tests/test_f003_chat.py:552<br>backend/tests/test_f003_chat.py:564<br>backend/tests/test_f003_flow.py:157<br>backend/tests/test_f003_flow.py:182<br>backend/tests/test_f003_flow.py:193 |
| AC-017 | 가입 → 설문 → 대화가 한 흐름으로 동작한다 | T-008 | backend/tests/test_f003_flow.py:91<br>backend/tests/test_f003_flow.py:132<br>backend/tests/test_f003_flow.py:142 |
| AC-018 | 테스트마다 임시 DB를 만들고 끝나면 지운다 | T-003 | backend/tests/conftest.py:88<br>backend/tests/conftest.py:201<br>backend/tests/conftest.py:485<br>backend/tests/conftest.py:511 |
| AC-019 | MongoDB에 연결할 수 없으면 테스트가 이유를 알리고 실패한다 | T-002 | backend/tests/conftest.py:88<br>backend/tests/conftest.py:520<br>backend/tests/conftest.py:544 |
| AC-020 | 비밀값과 토큰은 로그에 남지 않는다 | T-004 | backend/tests/test_f003_auth.py:434<br>backend/tests/test_f003_auth.py:470 |
| AC-021 | 인덱스가 준비되기 전에는 DB를 쓰는 요청을 막고, 준비되면 풀린다 | T-005 | backend/tests/test_f003_db.py:423 |
| AC-022 | 탈퇴가 끝난 사용자의 늦게 도착한 요청은 문서를 만들지 않는다 | T-005 | backend/tests/test_f003_survey.py:389<br>backend/tests/test_f003_survey.py:415 |

- 빠진 연결 없음

## 4. 커버리지
- 설정 안 됨(건너뜀)

## 5. 교차 리뷰
- 기대 라운드: 1, review.md 라운드: 1
- blocker 0 / major 0 / minor 6

## 다음 할 일
- 사람: 최종 diff(`git diff --stat`, `git log`)를 확인한다.
