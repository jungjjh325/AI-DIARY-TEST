# AGENTS.md — 작업 규칙

- 백엔드 규칙은 `backend/AGENTS.md`, 작업 지시서는 `docs/TimeRoom_backend_v2.md`를 따른다.
- 비밀값(API 키, JWT_SECRET 등)은 환경변수로만 받고 `.env`는 커밋하지 않는다.
- 코드 주석과 사용자 안내 메시지는 한국어로 쓴다.
- 루트의 `prompts/`, `validate.py`, `templates.py`, `schemas.py`는 옛 프로토타입의 원본이다.
  잠긴 백엔드 테스트가 이식 결과와 비교하는 데 쓰므로 수정·삭제하지 않는다.
