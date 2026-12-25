test_files:
  - backend/tests/test_f005_survey_once.py

## T-001: 설문을 한 번만 저장하고 도중 실패에서 복구
- covers: AC-001, AC-002, AC-003, AC-004, AC-005, AC-006, AC-007, AC-008
- files: backend/app/services/survey.py
- done_when: 위 AC의 테스트가 통과한다

## T-002: 중괄호가 든 값으로 프롬프트가 깨지지 않게 하기
- covers: AC-009
- files: backend/app/core/templates.py
- done_when: 위 AC의 테스트가 통과한다

## T-003: 멈춘 building 방 만료와 복구
- covers: AC-010, AC-011, AC-012, AC-013
- files: backend/app/services/room.py, backend/app/routers/rooms.py, backend/app/config.py
- done_when: 위 AC의 테스트가 통과한다

## T-004: API 설명과 문서 갱신
- covers: AC-014
- files: backend/app/routers/account.py, docs/TimeRoom_backend_v2.md, backend/README.md
- done_when: 위 AC의 테스트가 통과한다
