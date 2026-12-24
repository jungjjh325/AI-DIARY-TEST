"""카카오 로그인 REST API. 인가 코드를 회원번호와 닉네임으로 바꾼다. 카카오 토큰은 조회 뒤 버린다."""
from dataclasses import dataclass
from typing import Protocol

import httpx

TOKEN_URL = "https://kauth.kakao.com/oauth/token"
USER_ME_URL = "https://kapi.kakao.com/v2/user/me"
AUTHORIZE_URL = "https://kauth.kakao.com/oauth/authorize"
TIMEOUT = 10.0


class KakaoError(RuntimeError):
    """카카오와 통신하지 못했거나 응답이 이상하다. 메시지에 코드·토큰·시크릿을 넣지 않는다."""


class KakaoCodeError(KakaoError):
    """인가 코드가 틀렸거나 만료됐거나 이미 쓰였다."""


@dataclass(frozen=True)
class KakaoUser:
    kakao_id: int
    nickname: str | None


class KakaoClient(Protocol):
    async def login(self, code: str, redirect_uri: str) -> KakaoUser: ...


class HttpKakaoClient:
    def __init__(self, settings, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._transport = transport  # 테스트에서 가짜 전송을 넣는다

    async def login(self, code: str, redirect_uri: str) -> KakaoUser:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, transport=self._transport) as http:
                res = await http.post(TOKEN_URL, data={
                    "grant_type": "authorization_code",
                    "client_id": self._settings.KAKAO_REST_API_KEY,
                    "client_secret": self._settings.KAKAO_CLIENT_SECRET,
                    "redirect_uri": redirect_uri,
                    "code": code,
                })
                body = _json(res)
                if 400 <= res.status_code < 500 and body.get("error") == "invalid_grant":
                    raise KakaoCodeError("invalid_grant")
                token = body.get("access_token")
                if res.status_code != 200 or not isinstance(token, str) or not token:
                    # error_code(KOE...)는 설정 문제를 찾는 데 필요하고 비밀값이 아니다
                    raise KakaoError(f"token HTTP {res.status_code} {str(body.get('error_code', ''))[:20]}".strip())
                res = await http.get(USER_ME_URL, headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            raise KakaoError(type(exc).__name__) from None
        body = _json(res)
        kakao_id = body.get("id")
        if res.status_code != 200 or type(kakao_id) is not int or not 0 < kakao_id < 2**63:
            raise KakaoError(f"user HTTP {res.status_code}")
        # 동의하지 않은 항목은 응답에 없다
        account = body.get("kakao_account")
        profile = account.get("profile") if isinstance(account, dict) else None
        nickname = profile.get("nickname") if isinstance(profile, dict) else None
        return KakaoUser(kakao_id, nickname if isinstance(nickname, str) and nickname.strip() else None)


def _json(res: httpx.Response) -> dict:
    try:
        data = res.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
