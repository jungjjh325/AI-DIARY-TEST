# 윈도우에서 직접 해 보기 (Docker 없이)

파일을 **더블클릭**만 하면 됩니다. 1 → 2 → 4 순서. 3(카카오)과 6(메일)은 한 번만 설정.

| 파일 | 하는 일 | 언제 |
|---|---|---|
| `1-setup.bat` | 파이썬 가상환경·패키지 설치, MongoDB 8.0 내려받기, `backend\.env` 만들기 | 처음 한 번 |
| `2-start.bat` | MongoDB 켜기 → 서버 켜기 → 브라우저에 가입·로그인 화면 열기 | 해 볼 때마다 |
| `3-kakao.bat` | 카카오 키 연결 | 한 번 |
| `4-front.bat` | 로그인·회원가입 화면 열기 (`http://localhost:5173`) | `2-start.bat`을 켠 뒤 |
| `5-db.bat` | DB에 저장된 회원 보기·지우기 | `2-start.bat`을 켠 뒤 |
| `6-mail.bat` | 인증번호를 진짜 메일로 보내도록 Gmail 연결 | 한 번 |

## 0. 미리 필요한 것
- **파이썬 3.11 이상**: 없으면 명령 프롬프트에서 `winget install Python.Python.3.12`, 또는 python.org에서 설치(설치 화면에서 **Add python.exe to PATH** 체크)
- **git**: 저장소를 받을 때 이미 썼다면 있음. 없으면 `winget install Git.Git`
- 인터넷 (패키지와 MongoDB를 내려받음)

저장소 받기 (처음 한 번, 명령 프롬프트에서):
```bat
git clone https://github.com/jungjjh325/AI-DIARY-TEST.git
cd AI-DIARY-TEST
git checkout claude/admiring-galileo-oo6xla
```
그다음 탐색기에서 `AI-DIARY-TEST\dev\windows` 폴더를 엽니다.

> "Windows의 PC 보호" 파란 창이 뜨면 **추가 정보 → 실행**을 누르세요.

## 1. 가입·로그인 해 보기
1. `1-setup.bat` 더블클릭 → "준비 끝!"이 나올 때까지 기다림 (처음엔 몇 분)
2. `2-start.bat` 더블클릭 → 잠시 뒤 브라우저에 `http://127.0.0.1:8000/docs` 가 열림
3. 화면에서:
   - **POST /api/v1/auth/signup** 클릭 → **Try it out** → 아래처럼 바꾸고 **Execute**
     ```json
     {"email": "me@test.com", "password": "pass1234!", "nickname": "나", "code": "123456"}
     ```
     `code`는 먼저 **POST /api/v1/auth/email/send**를 실행하면 서버 창에 나오는 인증번호 6자리
     → 아래 응답이 **201**이고 `access_token`이 보이면 가입 성공
   - **POST /api/v1/auth/login** → 같은 이메일·비밀번호 → **200**이면 로그인 성공
   - 맨 위 오른쪽 **Authorize** 버튼에 `access_token` 값(따옴표 빼고)을 붙여 넣기 → **GET /api/v1/rooms** 실행 → **200**이면 로그인 상태로 API 사용 가능
   - 같은 이메일로 다시 가입 → **409** (막혀야 정상), 틀린 비밀번호 → **401** (막혀야 정상)
4. 끄기: 검은 창에서 **Ctrl + C**

가입한 내용은 내려받은 MongoDB에 저장됩니다. 창을 닫으면 MongoDB도 같이 꺼집니다.

### 인증번호를 진짜 메일로 받기 (Gmail)
처음에는 메일을 보내지 않고 `2-start.bat` 창에 인증번호를 보여 줍니다. 진짜 메일로 받으려면:
1. 보낼 구글 계정에 2단계 인증을 켜고 https://myaccount.google.com/apppasswords 에서 앱 비밀번호 만들기
2. `6-mail.bat`을 실행해 Gmail 주소와 앱 비밀번호 입력 → 시험 메일이 오면 성공 (값은 이 PC의 `backend\.env`에만 저장)
3. `2-start.bat`을 닫고 다시 켜기

## 2. 카카오 로그인 해 보기
먼저 [Kakao Developers](https://developers.kakao.com) → 내 애플리케이션에서:
- [ ] 애플리케이션 추가
- [ ] **앱 키** → `REST API 키` 복사
- [ ] **플랫폼 → Web** → 사이트 도메인 `http://localhost:8000`
- [ ] **카카오 로그인 → 사용 설정 ON**
- [ ] **카카오 로그인 → Redirect URI** → `http://localhost:8000/auth/kakao/callback` (한 글자도 다르면 안 됨)
- [ ] **카카오 로그인 → 보안** → Client Secret 코드 복사 (사용함 상태)
- [ ] **동의항목** → 닉네임 설정

그다음:
1. `3-kakao.bat` → REST API 키와 클라이언트 시크릿 입력 (이 PC의 `backend\.env`에만 저장)
2. `2-start.bat`을 닫고 다시 켜기 → `4-front.bat` 화면에서 **카카오 로그인**
3. 처음이면 닉네임을 확인하고 가입, 다음부터는 바로 로그인

| 화면에 나온 것 | 할 일 |
|---|---|
| 서버에 카카오 로그인 설정이 없습니다 | `3-kakao.bat` 실행 후 `2-start.bat`을 다시 켜기 |
| 카카오와 연결하지 못했습니다 | 키나 시크릿이 다름. `2-start.bat` 창의 `KOE` 번호 확인 후 `3-kakao.bat` 다시 실행 |
| 카카오 화면의 `KOE004` | 카카오 로그인 사용 설정 ON |
| 카카오 화면의 `KOE006` | 리다이렉트 URI를 위 주소와 똑같이 등록 |

## 수동 설치 (MongoDB 자동 다운로드가 실패할 때)
1. https://www.mongodb.com/try/download/community 에서 Version **8.0**, Platform **Windows**, Package **zip** 선택 후 다운로드
2. 압축을 `%LOCALAPPDATA%\timeroom-dev\mongodb` 폴더에 풀기 (탐색기 주소창에 `%LOCALAPPDATA%\timeroom-dev` 입력하면 이동)
3. `1-setup.bat` 다시 실행 → "MongoDB가 이미 준비되어 있습니다"가 나오면 됨

## 지우고 싶을 때
- MongoDB 프로그램과 데이터: `%LOCALAPPDATA%\timeroom-dev` 폴더 삭제
- 파이썬 가상환경: `backend\.venv` 폴더 삭제
- `backend\.env`, `.venv`, `*.db`는 git에 올라가지 않습니다 (`.gitignore`)
