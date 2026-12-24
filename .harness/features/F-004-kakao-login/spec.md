# TimeRoom 백엔드: 카카오 로그인 (기존 회원 로그인, 신규 가입, 개발용 테스트 페이지)

## 배경/목표
작업 지시서 `docs/TimeRoom_kakao_login.md` §3의 1~4번과 §6 2단계 중 카카오 로그인 부분을 만든다. 프론트가 받은 카카오 인가 코드로 기존 회원은 바로 로그인하고, 처음 온 사람은 닉네임을 확인한 뒤 가입한다. 이메일 로그인은 그대로 둔다. 프론트가 아직 없으므로 내 PC에서 실제 카카오 로그인을 눌러 볼 개발용 페이지도 만든다. 자동 테스트는 카카오 키와 카카오 네트워크 연결 없이 통과해야 한다.

사용자가 정한 것 (questions.md 라운드 1):
- 전화번호 인증은 다음 작업으로 미룬다. 이메일 로그인은 팀이 결정할 때까지 유지한다.
- 신규는 `signup_required`와 10분짜리 임시표(`signup_token`)를 받고, 닉네임을 확인한 뒤 가입한다.
- 개발 모드에서만 열리는 테스트 페이지를 만든다.
- 이메일 계정과 카카오 계정은 같은 사람이어도 별개 계정이다. 카카오에서 쓰는 정보는 카카오 회원번호와 닉네임뿐이다.

가정:
- 로그인: `POST /api/v1/auth/kakao` `{code, redirect_uri}`. 기존 회원은 200과 이메일 로그인과 같은 TokenPair, 신규는 200과 `{signup_required: true, signup_token, nickname}`이다. 신규 응답 시점에는 users 문서를 만들지 않는다. 카카오가 닉네임을 주지 않으면 `nickname`은 null이고 사용자가 직접 입력한다.
- 가입 완료: `POST /api/v1/auth/kakao/signup` `{signup_token, nickname}` → 201 TokenPair. 닉네임은 이메일 가입처럼 1~30자이고 앞뒤 공백을 떼어 저장한다. 공백만 있는 닉네임은 422 `VALIDATION_ERROR`다. 현재 이메일 가입은 공백만 있는 닉네임을 막지 않고 빈 문자열로 저장하는데, 이번에 이메일 쪽은 바꾸지 않는다.
- **프론트 계약 변경:** 응답 모델 `User.email`이 필수 문자열에서 `문자열 또는 null`로 바뀐다. 카카오 사용자는 `email: null`이다. 이메일 사용자의 응답 값은 그대로다.
- `signup_token`은 서버가 서명한 JWT로, `type`이 access 토큰과 다르다. 유효 시간은 앱 시계 기준 10분이다. DB에 저장하지 않으며, 중복 가입은 `kakao_id` 고유 인덱스가 막는다.
- users의 `kakao_id`는 정수로 저장하고, 이 필드가 있는 문서에만 고유 인덱스를 건다. 카카오 사용자 문서에는 `email`·`password_hash` 필드를 만들지 않는다(null로도 넣지 않는다).
- 환경변수는 `KAKAO_REST_API_KEY`, `KAKAO_CLIENT_SECRET`, `KAKAO_REDIRECT_URIS`(쉼표 구분)다. 셋 중 하나라도 비어 있으면 카카오 로그인은 500 `SERVER_MISCONFIGURED`이고, 이 검사를 redirect_uri 검사보다 먼저 한다.
- 오류 구분: 카카오 토큰 교환이 인가 코드 문제(`invalid_grant`)로 거부되면 401 `KAKAO_LOGIN_FAILED`다. 연결 실패·시간 초과·5xx·해석할 수 없는 응답, 그리고 앱 키나 시크릿이 틀렸다는 응답처럼 코드 문제가 아닌 거부는 502 `KAKAO_UNAVAILABLE`이다.
- 카카오 access 토큰은 사용자 정보를 조회한 뒤 저장하지 않고 버린다.
- 개발용 페이지를 켜는 환경변수의 이름과 시작 경로는 설계에서 정한다. 콜백은 카카오에 이미 등록한 `http://localhost:8000/auth/kakao/callback`을 그대로 쓴다. 페이지에 보여 주는 회원번호는 카카오 회원번호가 아니라 우리 서비스의 사용자 ID(`user.id`)다.

## 범위 밖 (Non-goals)
- 전화번호 문자 인증 (`phone_verifications`·`sms_send_logs`, 문자 발송). 다음 작업
- 관리자와 계정 정지 (users의 `role`·`status`)
- 이메일·비밀번호 가입과 로그인 제거, 이메일 가입의 닉네임 규칙 변경
- 이메일 계정과 카카오 계정 연결·합치기
- 탈퇴 때 카카오 쪽 연결 끊기(unlink)
- 프론트 화면 (개발용 테스트 페이지는 제품 화면이 아니다)
- PR 2 수정 (통신 부분만 참고한다)
- 실제 카카오 서버 연결의 자동 테스트 (사람이 PC에서 개발용 페이지로 직접 확인한다)

## 완료 조건
### AC-001: 기존 카카오 회원은 바로 로그인한다
- Given: `kakao_id`가 12345인 카카오 사용자와, 인가 코드를 받으면 회원번호 12345를 돌려주는 가짜 카카오
- When: 허용된 redirect_uri로 `POST /api/v1/auth/kakao` `{code, redirect_uri}`를 호출한다
- Then: 200이고 본문은 이메일 로그인과 같은 필드(`access_token`, `refresh_token`, `token_type`, `user`)만 가진다. `user.id`는 그 사용자의 ID다. 받은 access 토큰으로 `GET /api/v1/rooms`가 200이고 users 문서 수는 그대로다

### AC-002: 처음 온 사람은 가입 안내와 임시표를 받는다
- Given: 가입한 적 없는 회원번호를 돌려주는 가짜 카카오. 닉네임을 주는 경우와 주지 않는 경우
- When: 각각 `POST /api/v1/auth/kakao`를 호출한다
- Then: 둘 다 200이고 본문은 `signup_required: true`, `signup_token`, `nickname`만 가진다. `nickname`은 각각 카카오가 준 닉네임과 null이다. users와 refresh_tokens 문서 수는 호출 전과 같다

### AC-003: 닉네임을 확인하면 가입되고 토큰을 받는다
- Given: 회원번호 12345로 받은 `signup_token`
- When: `POST /api/v1/auth/kakao/signup`에 카카오 닉네임과 다른 `" 새이름 "`을 보내고, 같은 카카오로 `POST /api/v1/auth/kakao`를 다시 호출한다
- Then: 가입은 201과 TokenPair이고 `user.nickname`은 `"새이름"`, `user.email`은 null이다. users 문서의 `kakao_id`는 정수 12345이고 `email`·`password_hash` 필드가 없다. 다시 호출한 로그인은 200 TokenPair이며 `user.id`가 가입 때와 같다

### AC-004: 잘못된 입력은 422로 거부한다
- Given: 유효한 `signup_token`
- When: 가입에 빈 문자열, 공백만 있는 문자열, 31자 닉네임, 닉네임 누락을 각각 보내고, 로그인에 `code` 누락과 빈 `code`를 각각 보낸다. 이어서 30자 닉네임으로 가입한다
- Then: 앞의 요청은 모두 422 `VALIDATION_ERROR`이고 users 문서가 늘지 않으며 카카오를 호출하지 않는다. 30자 닉네임 가입은 201이다

### AC-005: 임시표는 10분이 지나면 쓸 수 없다
- Given: 고정한 앱 시계에서 받은 `signup_token` 두 개(서로 다른 카카오 회원)
- When: 하나는 발급 9분 59초 뒤에, 다른 하나는 정확히 10분 뒤에 가입에 쓴다
- Then: 앞의 것은 201, 뒤의 것은 401 `INVALID_SIGNUP_TOKEN`이고 뒤의 회원은 users에 없다

### AC-006: 위조되거나 종류가 다른 토큰은 서로 통하지 않는다
- Given: 다른 비밀값으로 서명한 임시표, JWT가 아닌 문자열, 정상 access 토큰, 정상 `signup_token`
- When: 앞의 세 개를 `signup_token` 자리에 넣어 가입하고, 정상 `signup_token`을 Bearer 토큰으로 넣어 `GET /api/v1/rooms`를 호출한다
- Then: 가입 세 번은 모두 401 `INVALID_SIGNUP_TOKEN`이고 users 문서가 늘지 않는다. `GET /api/v1/rooms`는 401 `UNAUTHORIZED`다

### AC-007: 같은 카카오로 두 번 가입할 수 없다
- Given: 같은 회원번호로 받은 유효한 `signup_token`
- When: 가입을 마친 뒤 같은 임시표로 다시 가입한다. 별도로, 다른 회원번호의 임시표 하나로 가입 요청 2개를 동시에 보낸다
- Then: 다시 한 가입은 409 `KAKAO_ALREADY_REGISTERED`다. 동시 요청은 하나가 201, 다른 하나가 409 `KAKAO_ALREADY_REGISTERED`다. 회원번호마다 users 문서는 1개다

### AC-008: 허용하지 않은 redirect_uri는 카카오를 부르기 전에 거부한다
- Given: `KAKAO_REDIRECT_URIS`에 URI 두 개를 쉼표로 넣은 앱과 호출 횟수를 세는 가짜 카카오
- When: 목록에 없는 주소, 목록의 주소 끝에 `/`를 붙인 주소, 쿼리를 붙인 주소로 각각 `POST /api/v1/auth/kakao`를 호출하고, 목록의 두 주소로도 각각 호출한다
- Then: 앞의 세 요청은 400 `INVALID_REDIRECT_URI`이고 카카오 호출 횟수는 0이다. 목록의 두 주소는 200이다

### AC-009: 카카오가 인가 코드를 거부하면 401이다
- Given: 인가 코드를 잘못됨·만료·재사용으로 거부하는 가짜 카카오
- When: `POST /api/v1/auth/kakao`를 호출한다
- Then: 401 `KAKAO_LOGIN_FAILED`(공통 에러 형식, 한국어 메시지)이고 users와 refresh_tokens 문서 수가 그대로다

### AC-010: 카카오에 문제가 있으면 502다
- Given: 연결 실패, 시간 초과, 5xx, 해석할 수 없는 응답을 각각 내는 가짜 카카오
- When: `POST /api/v1/auth/kakao`를 호출한다
- Then: 모두 502 `KAKAO_UNAVAILABLE`(공통 에러 형식, 한국어 메시지)이고 users 문서 수가 그대로다

### AC-011: 카카오 설정이 없어도 앱은 뜨고 이메일 로그인은 된다
- Given: `KAKAO_REST_API_KEY`, `KAKAO_CLIENT_SECRET`, `KAKAO_REDIRECT_URIS` 중 하나씩 비운 앱
- When: 앱을 시작해 이메일 가입과 로그인을 하고 `POST /api/v1/auth/kakao`를 호출한다
- Then: 이메일 가입은 201, 로그인은 200이다. 카카오 로그인은 500 `SERVER_MISCONFIGURED`이고 카카오를 호출하지 않는다. `backend/.env.example`에는 세 이름이 있고 키와 시크릿 값은 비어 있다

### AC-012: 카카오 통신 코드는 정해진 요청을 보내고 오류를 구분한다
- Given: 실제 카카오 통신 구현에 끼운 가짜 HTTP 전송(네트워크 연결 없음)
- When: 정상 응답, 토큰 교환의 `invalid_grant` 거부, 앱 키·시크릿 오류 거부, 5xx, 시간 초과, 연결 실패, JSON이 아닌 응답, 회원번호가 없는 응답을 차례로 돌려준다
- Then: 토큰 교환은 `https://kauth.kakao.com/oauth/token`에 `grant_type=authorization_code`, `client_id`, `client_secret`, `redirect_uri`, `code`를 폼으로 POST한다. 사용자 조회는 `https://kapi.kakao.com/v2/user/me`에 카카오 access 토큰을 Bearer로 보낸다. 정상 응답은 정수 회원번호와 닉네임(없으면 null)이 되고, `invalid_grant`는 `KAKAO_LOGIN_FAILED`, 나머지는 모두 `KAKAO_UNAVAILABLE`로 구분된다

### AC-013: kakao_id 고유 인덱스는 카카오 사용자에게만 적용된다
- Given: 인덱스 생성 함수를 두 번 실행한 임시 DB
- When: `kakao_id`가 없는 users 문서 두 개(이메일은 서로 다름)와 같은 `kakao_id`의 users 문서 두 개를 넣는다
- Then: 인덱스 생성은 두 번 모두 오류가 없다. `kakao_id`가 없는 문서는 둘 다 들어가고, 같은 `kakao_id`의 두 번째 문서는 중복 키 오류로 실패한다

### AC-014: 이메일 사용자의 동작과 응답은 그대로다
- Given: 카카오 설정을 마친 앱과 이메일로 가입한 사용자, 그리고 닉네임이 같은 카카오 사용자
- When: 이메일 가입·로그인·refresh 응답과 `/openapi.json`을 확인한다
- Then: 이메일 사용자의 `user.email`은 가입한 이메일 문자열이고 응답 필드와 상태 코드는 이전과 같다. 두 사용자의 `user.id`는 다르다. OpenAPI에서 `User.email`은 문자열 또는 null이고, `/api/v1/auth/kakao`와 `/api/v1/auth/kakao/signup`이 있다

### AC-015: 카카오 사용자도 기존 기능을 똑같이 쓴다
- Given: 카카오로 가입한 사용자와 가짜 LLM
- When: refresh → 설문 제출 → 설문 방에서 대화 1턴 → 로그아웃 → 로그아웃한 refresh 토큰으로 refresh를 차례로 한다
- Then: refresh는 200이고 `user.email`은 null이다. 설문과 대화는 200, 로그아웃은 204, 마지막 refresh는 401 `INVALID_REFRESH_TOKEN`이다

### AC-016: 탈퇴한 카카오 사용자는 다시 신규로 취급된다
- Given: 설문과 대화 기록이 있는 카카오 사용자
- When: `DELETE /api/v1/users/me`를 호출한 뒤 같은 카카오로 `POST /api/v1/auth/kakao`를 호출하고, 새 임시표로 가입한다
- Then: 탈퇴는 204이고 그 사용자의 users·refresh_tokens·surveys·rooms·personas·chat_messages 문서가 0개다. 다음 로그인은 200 `signup_required: true`다. 다시 가입하면 201이고 `user.id`가 이전과 다르다

### AC-017: 카카오 비밀값과 토큰은 어디에도 남지 않는다
- Given: 로그를 모두 잡는 설정(DEBUG 수준)과, 인가 코드·카카오 access 토큰·클라이언트 시크릿에 표식 문자열을 넣은 앱
- When: 신규 로그인 → 가입 → 기존 회원 로그인, 401·502 실패, 개발용 페이지의 콜백을 실행한다
- Then: 앱이 남긴 로그와 에러 응답에 인가 코드, 카카오 access 토큰, 클라이언트 시크릿, `signup_token`이 없다. DB의 어떤 문서에도 카카오 access 토큰이 없다

### AC-018: 개발용 페이지는 켤 때만 열린다
- Given: 개발용 페이지 환경변수를 주지 않은 앱과 켠 앱
- When: 두 앱에서 시작 페이지, `GET /auth/kakao/callback`, 페이지가 쓰는 나머지 경로, `/openapi.json`을 호출한다
- Then: 주지 않은 앱은 개발용 경로가 모두 404다. 켠 앱의 시작 페이지는 200 HTML이고 카카오 로그인 버튼이 있다. 두 앱 모두 `/openapi.json`에 개발용 경로가 없다

### AC-019: 개발용 페이지에서 로그인과 가입을 끝낼 수 있다
- Given: 개발용 페이지를 켜고 `http://localhost:8000/auth/kakao/callback`을 허용 목록에 넣은 앱과 가짜 카카오. 신규 회원의 카카오 닉네임은 `<script>alert(1)</script>`이다
- When: 로그인을 시작해 받은 `state`로 콜백에 돌아온다. 기존 회원과 신규 회원으로 각각 하고, 신규는 닉네임을 입력해 가입한다
- Then: 카카오 인가 주소로 보내는 요청에 `client_id`, 위 콜백 주소, `response_type=code`, `state`가 있다. 기존 회원은 바로, 신규는 닉네임 입력칸을 거쳐 가입한 뒤 access 토큰, refresh 토큰, 사용자 ID가 화면에 나온다. 닉네임은 이스케이프되어 HTML에 `<script>alert(1)</script>`가 그대로 나오지 않는다. 어느 화면에도 클라이언트 시크릿이 없다

### AC-020: 개발용 페이지는 state가 틀리거나 로그인이 취소되면 멈춘다
- Given: 개발용 페이지를 켠 앱과 호출 횟수를 세는 가짜 카카오
- When: 콜백을 `state` 없이, 시작할 때와 다른 `state`로, 로그인을 시작한 적 없는 브라우저에서, 올바른 `state`지만 `code` 대신 `error=access_denied`로 각각 연다
- Then: 네 경우 모두 400 상태의 한국어 안내 화면이 나오고 토큰이 없다. 카카오 호출 횟수는 0이고 users와 refresh_tokens 문서 수가 그대로다
