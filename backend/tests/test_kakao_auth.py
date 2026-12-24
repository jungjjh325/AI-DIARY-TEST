"""카카오 로그인: 기존 회원·신규 가입, 임시표, 오류 구분, HTTP 통신(가짜 전송), 개발용 콜백."""
import asyncio
import logging
import threading
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest

API = "/api/v1/auth"
URI = "http://localhost:8000/auth/kakao/callback"
URI2 = "https://example.com/kakao"
SECRETS = ("CODE-MARK", "TOKEN-MARK", "SECRET-MARK")


class FakeKakao:
    def __init__(self):
        self.kakao_id, self.nickname, self.error, self.calls = 12345, "하루", None, 0

    async def login(self, code, redirect_uri):
        from app.adapters.kakao import KakaoUser

        self.calls += 1
        if self.error:
            raise self.error
        return KakaoUser(self.kakao_id, self.nickname)


@pytest.fixture
def env(make_env):
    def _make(**overrides):
        cfg = {"KAKAO_REST_API_KEY": "rest", "KAKAO_CLIENT_SECRET": SECRETS[2], "KAKAO_REDIRECT_URIS": f"{URI},{URI2}",
               **overrides}
        e = make_env(now=(datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0), **cfg)
        e.kakao = e.app.state.kakao = FakeKakao()
        e.login = lambda uri=URI: e.client.post(f"{API}/kakao", json={"code": SECRETS[0], "redirect_uri": uri})
        e.signup = lambda token, nickname="새이름": e.client.post(
            f"{API}/kakao/signup", json={"signup_token": token, "nickname": nickname})
        return e
    return _make


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_new_user_signs_up_then_logs_in(env, mongo_db):
    e = env()
    before = mongo_db().users.count_documents({})
    res = e.login()
    assert res.status_code == 200
    first = res.json()
    assert set(first) == {"signup_required", "signup_token", "nickname"}
    assert first["signup_required"] is True and first["nickname"] == "하루"
    assert mongo_db().users.count_documents({}) == before
    res = e.signup(first["signup_token"], " 새이름 ")
    assert res.status_code == 201
    user = res.json()["user"]
    assert user["nickname"] == "새이름" and user["email"] is None
    doc = mongo_db().users.find_one({"kakao_id": 12345})
    assert "email" not in doc and "password_hash" not in doc
    res = e.login(URI2)
    assert res.status_code == 200
    assert set(res.json()) == {"access_token", "refresh_token", "token_type", "user"}
    assert res.json()["user"]["id"] == user["id"]
    assert e.client.get("/api/v1/rooms", headers=bearer(res.json()["access_token"])).status_code == 200


def test_missing_nickname_is_null(env):
    e = env()
    e.kakao.nickname = None
    assert e.login().json()["nickname"] is None


def test_invalid_input_is_422(env):
    e = env()
    token = e.login().json()["signup_token"]
    for nickname in ("", "   ", "가" * 31):
        assert e.signup(token, nickname).status_code == 422
    calls = e.kakao.calls
    for data in ({"redirect_uri": URI}, {"code": "", "redirect_uri": URI}):
        assert e.client.post(f"{API}/kakao", json=data).status_code == 422
    assert e.kakao.calls == calls
    assert e.signup(token, "가" * 30).status_code == 201


def test_signup_token_expires_at_ten_minutes(env, check_error):
    e = env()
    first = e.login().json()["signup_token"]
    e.kakao.kakao_id = 2
    second = e.login().json()["signup_token"]
    e.clock.advance(minutes=9, seconds=59)
    assert e.signup(first).status_code == 201
    e.clock.advance(seconds=1)
    res = e.signup(second)
    assert res.status_code == 401
    check_error(res.json(), "INVALID_SIGNUP_TOKEN")


def test_tokens_are_not_interchangeable(env, check_error, login_tokens):
    e = env()
    token = e.login().json()["signup_token"]
    forged = jwt.encode({"type": "kakao_signup", "kakao_id": 9, "exp": 9999999999}, "x" * 40, algorithm="HS256")
    for bad in (forged, "not-a-jwt", login_tokens(e.client)["access_token"]):
        res = e.signup(bad)
        assert res.status_code == 401
        check_error(res.json(), "INVALID_SIGNUP_TOKEN")
    assert e.client.get("/api/v1/rooms", headers=bearer(token)).status_code == 401


def test_same_kakao_cannot_sign_up_twice(env, check_error, mongo_db):
    e = env()
    token = e.login().json()["signup_token"]
    assert e.signup(token).status_code == 201
    res = e.signup(token)
    assert res.status_code == 409
    check_error(res.json(), "KAKAO_ALREADY_REGISTERED")
    e.kakao.kakao_id = 777
    token = e.login().json()["signup_token"]
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(e.signup(token).status_code)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [201, 409]
    assert mongo_db().users.count_documents({"kakao_id": 777}) == 1


def test_redirect_uri_must_match_exactly(env, check_error):
    e = env()
    for uri in ("https://evil.example", URI + "/", URI + "?a=1"):
        res = e.login(uri)
        assert res.status_code == 400
        check_error(res.json(), "INVALID_REDIRECT_URI")
    assert e.kakao.calls == 0


def test_kakao_errors(env, check_error):
    from app.adapters.kakao import KakaoCodeError, KakaoError

    e = env()
    for error, status, code in ((KakaoCodeError("invalid_grant"), 401, "KAKAO_LOGIN_FAILED"),
                                (KakaoError("ConnectTimeout"), 502, "KAKAO_UNAVAILABLE")):
        e.kakao.error = error
        res = e.login()
        assert res.status_code == status
        check_error(res.json(), code)


@pytest.mark.parametrize("missing", ["KAKAO_REST_API_KEY", "KAKAO_CLIENT_SECRET", "KAKAO_REDIRECT_URIS"])
def test_missing_config_only_disables_kakao(env, check_error, login_tokens, missing):
    e = env(**{missing: ""})
    for res in (e.login(), e.client.get(f"{API}/kakao/start")):
        assert res.status_code == 500
        check_error(res.json(), "SERVER_MISCONFIGURED")
    assert e.kakao.calls == 0
    assert login_tokens(e.client)["user"]["email"]


def test_start_returns_authorize_url_without_secret(env):
    res = env().client.get(f"{API}/kakao/start")
    query = parse_qs(urlsplit(res.json()["authorize_url"]).query)
    assert query == {"client_id": ["rest"], "redirect_uri": [URI], "response_type": ["code"]}
    assert res.json()["redirect_uri"] == URI
    assert SECRETS[2] not in res.text


def test_kakao_user_uses_existing_features_and_can_rejoin(env, make_survey_room, mongo_db):
    e = env()
    tokens = e.signup(e.login().json()["signup_token"]).json()
    res = e.client.post(f"{API}/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert res.status_code == 200 and res.json()["user"]["email"] is None
    tokens = res.json()
    headers = bearer(tokens["access_token"])
    make_survey_room(e.client, headers)
    assert e.client.post(f"{API}/logout", json={"refresh_token": tokens["refresh_token"]},
                         headers=headers).status_code == 204
    assert e.client.delete("/api/v1/users/me", headers=headers).status_code == 204
    assert mongo_db().surveys.count_documents({}) == 0
    again = e.login().json()
    assert again["signup_required"] is True
    assert e.signup(again["signup_token"]).json()["user"]["id"] != tokens["user"]["id"]


# ----- 실제 HTTP 구현 (네트워크 없음) -----

OK_TOKEN = (200, {"access_token": SECRETS[1]})


def http_login(make_settings, token=OK_TOKEN, me=(200, {"id": 7}), seen=None):
    from app.adapters.kakao import HttpKakaoClient

    def handler(request):
        if seen is not None:
            seen.append(request)
        answer = token if request.url.host == "kauth.kakao.com" else me
        if isinstance(answer, Exception):
            raise answer
        status, data = answer
        return httpx.Response(status, text=data) if isinstance(data, str) else httpx.Response(status, json=data)

    settings = make_settings(KAKAO_REST_API_KEY="rest", KAKAO_CLIENT_SECRET=SECRETS[2])
    return asyncio.run(HttpKakaoClient(settings, httpx.MockTransport(handler)).login(SECRETS[0], URI))


def test_http_client_sends_expected_requests(make_settings):
    from app.adapters.kakao import KakaoUser

    seen = []
    me = (200, {"id": 7, "kakao_account": {"profile": {"nickname": "하루"}}})
    assert http_login(make_settings, me=me, seen=seen) == KakaoUser(7, "하루")
    assert (seen[0].method, str(seen[0].url)) == ("POST", "https://kauth.kakao.com/oauth/token")
    assert parse_qs(seen[0].content.decode()) == {
        "grant_type": ["authorization_code"], "client_id": ["rest"], "client_secret": [SECRETS[2]],
        "redirect_uri": [URI], "code": [SECRETS[0]]}
    assert str(seen[1].url) == "https://kapi.kakao.com/v2/user/me"
    assert seen[1].headers["Authorization"] == f"Bearer {SECRETS[1]}"
    assert http_login(make_settings) == KakaoUser(7, None)


@pytest.mark.parametrize(("answers", "is_code_error"), [
    ({"token": (400, {"error": "invalid_grant", "error_code": "KOE320"})}, True),
    ({"token": (401, {"error": "invalid_client", "error_code": "KOE010"})}, False),
    ({"token": (500, {"error": "invalid_grant"})}, False),
    ({"token": (200, "<html>")}, False),
    ({"token": httpx.ConnectTimeout("t")}, False),
    ({"token": httpx.ConnectError("c")}, False),
    ({"me": (200, {})}, False),
    ({"me": (200, {"id": "7"})}, False),
    ({"me": (401, {"code": -401})}, False),
])
def test_http_client_classifies_errors(make_settings, answers, is_code_error):
    from app.adapters.kakao import KakaoCodeError, KakaoError

    with pytest.raises(KakaoError) as err:
        http_login(make_settings, **answers)
    assert isinstance(err.value, KakaoCodeError) is is_code_error
    assert not any(mark in str(err.value) for mark in SECRETS)


# ----- 개발용 콜백 -----

def test_dev_callback_only_when_enabled(env):
    path = "/auth/kakao/callback?code=c&state=s&other=x"
    assert env().client.get(path).status_code == 404
    e = env(KAKAO_DEV_FRONT_URL="http://localhost:5173")
    res = e.client.get(path, follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "http://localhost:5173/#code=c&state=s"
    assert "/auth/kakao/callback" not in e.client.get("/openapi.json").json()["paths"]


def test_access_log_hides_code():
    from app.routers.kakao_dev import HideCallbackQuery

    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1", "GET", f"/auth/kakao/callback?code={SECRETS[0]}", "1.1", 303), None)
    assert HideCallbackQuery().filter(record)
    assert SECRETS[0] not in record.getMessage() and "/auth/kakao/callback" in record.getMessage()


def test_secrets_not_logged_or_stored(env, caplog, mongo_db, make_settings):
    from app.adapters.kakao import HttpKakaoClient

    caplog.set_level(logging.DEBUG)
    e = env()

    def handler(request):
        if request.url.host == "kauth.kakao.com":
            return httpx.Response(200, json={"access_token": SECRETS[1]})
        return httpx.Response(200, json={"id": 7})

    e.app.state.kakao = HttpKakaoClient(e.settings, httpx.MockTransport(handler))
    token = e.login().json()["signup_token"]
    assert e.signup(token).status_code == 201
    assert e.login().status_code == 200
    e.app.state.kakao = HttpKakaoClient(e.settings, httpx.MockTransport(lambda r: httpx.Response(500)))
    text = e.login().text + caplog.text
    db = mongo_db()
    text += "".join(str(list(db[name].find())) for name in db.list_collection_names())
    assert not any(mark in text for mark in (*SECRETS, token))
