# AI 일기장 — 타임룸(TimeRoom)

일기로 "그 시기의 나"를 만들고 대화하는 서비스의 개발용 저장소입니다.

| 위치 | 내용 |
|---|---|
| `backend/` | FastAPI + MongoDB 서버. 실행·테스트 방법은 [backend/README.md](backend/README.md) |
| `frontend/index.html` | 임시 로그인·회원가입 화면. 백엔드를 켠 뒤 `python -m http.server 5173 --directory frontend` |
| `dev/windows/` | 윈도우에서 더블클릭으로 실행하기. [안내](dev/windows/README.md) |
| `docs/` | 작업 지시서와 리뷰 |
| `.harness/`, `.claude/`, `harness.yaml` | 하네스 기록과 설정 |

터미널·Streamlit 프로토타입은 커밋 `8afb037`에서 볼 수 있습니다.
