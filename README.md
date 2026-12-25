# AI 일기장 — 타임룸(TimeRoom)

일기로 "그 시기의 나"를 만들고 대화하는 서비스의 개발용 저장소입니다.

**윈도우에서 바로 해 보기:** [dev/windows/README.md](dev/windows/README.md) (더블클릭으로 실행)

| 위치 | 내용 |
|---|---|
| `backend/` | FastAPI + MongoDB 서버. [실행·테스트 방법](backend/README.md) |
| `frontend/index.html` | 임시 로그인·회원가입·설문 화면 |
| `dev/windows/` | 윈도우 실행 파일 |
| `docs/` | 작업 지시서([기능·API](docs/TimeRoom_backend_v2.md), [DB·인증](docs/TimeRoom_kakao_login.md)) |
| `experiments/` | 앱에 연결되지 않은 실험. [연도별 인격](experiments/yearly_persona/README.md) |
| `.harness/`, `.claude/`, `harness.yaml` | 하네스 기록과 설정 |

## 지금 되는 것

- ✅ 이메일 가입(인증번호)·로그인, 카카오 로그인, 탈퇴
- ✅ 설문(계정당 한 번) → 임시 인격
- ✅ 임시 인격과 대화 (서버 API만, 화면 없음)
- ⬜ 일기·사진·커플·공유 (서버가 예시 응답만 주고 저장하지 않음)
