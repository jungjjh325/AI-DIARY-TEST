test_files:
  - backend/tests/conftest.py
  - backend/tests/test_f003_db.py
  - backend/tests/test_f003_auth.py
  - backend/tests/test_f003_survey.py
  - backend/tests/test_f003_chat.py
  - backend/tests/test_f003_flow.py

## T-001: MongoDB 설정과 로컬 replica set 실행 환경
- covers: AC-002
- files: backend/app/config.py, backend/.env.example, backend/docker-compose.yml
- done_when: 위 AC의 테스트가 통과한다

## T-002: DB 계층(클라이언트·인덱스·준비 확인·트랜잭션·ObjectId·URI 가림)과 API ID 문자열화
- covers: AC-003, AC-019
- files: backend/app/db.py, backend/app/schemas/__init__.py, backend/app/mock.py
- done_when: 위 AC의 테스트가 통과한다

## T-003: 앱 lifespan(클라이언트 생성·인덱스·종료), PyMongoError 처리기, /health ping
- covers: AC-005, AC-018
- files: backend/app/main.py, backend/app/routers/health.py, backend/app/errors.py
- done_when: 위 AC의 테스트가 통과한다

## T-004: 인증(가입·로그인·refresh 교체·로그아웃)과 현재 사용자 의존성
- covers: AC-004, AC-006, AC-008, AC-009, AC-020
- files: backend/app/services/auth.py, backend/app/deps.py, backend/app/routers/account.py
- done_when: 위 AC의 테스트가 통과한다

## T-005: 설문 저장·재제출 트랜잭션과 async 인격 생성
- covers: AC-013, AC-021, AC-022
- files: backend/app/services/survey.py, backend/app/services/persona.py, backend/app/routers/account.py
- done_when: 위 AC의 테스트가 통과한다

## T-006: 방 조회·재생성 요청·대화를 MongoDB로
- covers: AC-007, AC-012, AC-014, AC-015
- files: backend/app/services/room.py, backend/app/services/chat.py, backend/app/routers/rooms.py
- done_when: 위 AC의 테스트가 통과한다

## T-007: 탈퇴 트랜잭션
- covers: AC-010, AC-011
- files: backend/app/services/users.py, backend/app/routers/account.py
- done_when: 위 AC의 테스트가 통과한다

## T-008: SQLAlchemy 모델 제거와 의존성 정리, 전체 흐름 확인
- covers: AC-016, AC-017
- files: backend/requirements.txt, backend/app/models/__init__.py
- done_when: 위 AC의 테스트가 통과한다

## T-009: Alembic 제거와 문서·린트 설정 정리
- covers: AC-001
- files: backend/alembic.ini, backend/ruff.toml, backend/README.md
- done_when: 위 AC의 테스트가 통과한다 (backend/alembic/ 폴더 전체 삭제 포함)
