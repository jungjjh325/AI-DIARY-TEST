"""이메일 인증번호: 발송, 가입 확인, 만료·시도 횟수·재발송 제한, SMTP 발송(가짜 전송)."""
import re
import smtplib
import threading
from datetime import UTC, datetime, timedelta

import pytest

SEND = "/api/v1/auth/email/send"
SIGNUP = "/api/v1/auth/signup"
EMAIL = "new@example.com"


class FakeMailer:
    def __init__(self):
        self.sent = []
        self.error = None

    def send(self, to, subject, text):
        if self.error:
            raise self.error
        self.sent.append((to, text))

    @property
    def code(self):
        return re.search(r"\b\d{6}\b", self.sent[-1][1]).group()


@pytest.fixture
def env(make_env):
    def _make(**overrides):
        overrides.setdefault("EMAIL_VERIFICATION_REQUIRED", True)
        # MongoDB의 TTL 정리가 테스트 도중 문서를 지우지 않게 앱 시계를 미래로 둔다
        e = make_env(now=(datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0), **overrides)
        e.mailer = e.app.state.mailer = FakeMailer()
        return e
    return _make


def body(code=None, email=EMAIL):
    data = {"email": email, "password": "password123", "nickname": "하루"}
    return data if code is None else {**data, "code": code}


def wrong(code):
    return f"{(int(code) + 1) % 1_000_000:06d}"


def test_send_then_signup_and_code_is_single_use(env, mongo_db):
    e = env()
    res = e.client.post(SEND, json={"email": " New@Example.com".strip()})
    assert res.status_code == 200
    assert res.json() == {"expires_in": 300, "resend_after": 60}
    assert e.mailer.sent[0][0] == EMAIL
    row = mongo_db().email_verifications.find_one({"email": EMAIL})
    assert e.mailer.code not in str(row)  # 원문은 저장하지 않는다
    assert e.client.post(SIGNUP, json=body(e.mailer.code)).status_code == 201
    assert mongo_db().email_verifications.count_documents({}) == 0


def test_signup_without_code_is_rejected_only_when_required(env, check_error):
    res = env().client.post(SIGNUP, json=body())
    assert res.status_code == 400
    check_error(res.json(), "EMAIL_CODE_REQUIRED")
    assert env(EMAIL_VERIFICATION_REQUIRED=False).client.post(SIGNUP, json=body()).status_code == 201


@pytest.mark.parametrize("required", [True, False])
def test_wrong_code_and_other_email_are_rejected(env, check_error, mongo_db, required):
    e = env(EMAIL_VERIFICATION_REQUIRED=required)
    e.client.post(SEND, json={"email": EMAIL})
    for data in (body(wrong(e.mailer.code)), body(e.mailer.code, "other@example.com")):
        res = e.client.post(SIGNUP, json=data)
        assert res.status_code == 400
        check_error(res.json(), "INVALID_EMAIL_CODE")
    assert mongo_db().users.count_documents({"email": {"$in": [EMAIL, "other@example.com"]}}) == 0


def test_code_expires_at_five_minutes(env):
    e = env()
    e.client.post(SEND, json={"email": EMAIL})
    e.clock.advance(minutes=5)
    assert e.client.post(SIGNUP, json=body(e.mailer.code)).status_code == 400
    e.client.post(SEND, json={"email": EMAIL})
    e.clock.advance(minutes=4, seconds=59)
    assert e.client.post(SIGNUP, json=body(e.mailer.code)).status_code == 201


def test_five_wrong_attempts_discard_code_until_resend(env):
    e = env()
    e.client.post(SEND, json={"email": EMAIL})
    for _ in range(5):
        assert e.client.post(SIGNUP, json=body(wrong(e.mailer.code))).status_code == 400
    assert e.client.post(SIGNUP, json=body(e.mailer.code)).status_code == 400
    e.clock.advance(seconds=60)
    e.client.post(SEND, json={"email": EMAIL})
    assert e.client.post(SIGNUP, json=body(e.mailer.code)).status_code == 201


def test_resend_needs_60_seconds_and_replaces_code(env, check_error):
    e = env()
    assert e.client.post(SEND, json={"email": EMAIL}).status_code == 200
    old = e.mailer.code
    e.clock.advance(seconds=59)
    res = e.client.post(SEND, json={"email": EMAIL})
    assert res.status_code == 429
    check_error(res.json(), "EMAIL_RESEND_TOO_SOON")
    e.clock.advance(seconds=1)
    assert e.client.post(SEND, json={"email": EMAIL}).status_code == 200
    if e.mailer.code != old:
        assert e.client.post(SIGNUP, json=body(old)).status_code == 400
    assert e.client.post(SIGNUP, json=body(e.mailer.code)).status_code == 201


def test_concurrent_send_mails_once(env):
    e = env()
    results = []
    threads = [threading.Thread(target=lambda: results.append(e.client.post(SEND, json={"email": EMAIL}).status_code))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200, 429, 429, 429]
    assert len(e.mailer.sent) == 1


def test_daily_limits(env, check_error):
    e = env()
    for _ in range(10):
        assert e.client.post(SEND, json={"email": EMAIL}).status_code == 200
        e.clock.advance(seconds=60)
    res = e.client.post(SEND, json={"email": EMAIL})
    assert res.status_code == 429
    check_error(res.json(), "EMAIL_DAILY_LIMIT")
    assert e.client.post(SEND, json={"email": "other@example.com"}).status_code == 200


def test_total_daily_limit(env):
    e = env(EMAIL_DAILY_LIMIT=1)
    assert e.client.post(SEND, json={"email": EMAIL}).status_code == 200
    assert e.client.post(SEND, json={"email": "other@example.com"}).status_code == 429


def test_registered_or_invalid_email_sends_nothing(env, check_error):
    e = env()
    res = e.client.post(SEND, json={"email": "a@example.com"})  # conftest의 고정 사용자
    assert res.status_code == 409
    check_error(res.json(), "EMAIL_TAKEN")
    assert e.client.post(SEND, json={"email": "not-email"}).status_code == 422
    assert e.mailer.sent == []


def test_send_failure_is_502_and_can_retry_immediately(env, check_error):
    from app.adapters.mail import MailError

    e = env()
    e.mailer.error = MailError("SMTPAuthenticationError")
    res = e.client.post(SEND, json={"email": EMAIL})
    assert res.status_code == 502
    check_error(res.json(), "EMAIL_SEND_FAILED")
    e.mailer.error = None
    assert e.client.post(SEND, json={"email": EMAIL}).status_code == 200


def test_smtp_without_account_is_misconfigured(env, check_error):
    from app.adapters.mail.smtp import SmtpMailer

    e = env()
    e.app.state.mailer = SmtpMailer(e.settings)
    res = e.client.post(SEND, json={"email": EMAIL})
    assert res.status_code == 500
    check_error(res.json(), "SERVER_MISCONFIGURED")


def test_code_and_address_never_reach_server_output(make_env, check_error, capfd, caplog):
    """메일 설정이 없으면(예전 EMAIL_PROVIDER=console 포함) 번호를 서버 창에 보여 주지 않고 발송을 거부한다."""
    caplog.set_level("DEBUG")
    e = make_env(EMAIL_VERIFICATION_REQUIRED=True, EMAIL_PROVIDER="console")
    res = e.client.post(SEND, json={"email": EMAIL})
    captured = capfd.readouterr()
    output = captured.out + captured.err + caplog.text
    assert EMAIL not in output
    assert "인증번호:" not in output
    assert res.status_code == 500
    check_error(res.json(), "SERVER_MISCONFIGURED")


def test_smtp_mailer_logs_in_and_sends_to_one_recipient(make_settings, monkeypatch):
    from app.adapters.mail import MailError
    from app.adapters.mail.smtp import SmtpMailer

    calls = {}

    class FakeSMTP:
        def __init__(self, host, port, **kw):
            calls["server"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, password):
            calls["login"] = (user, password)
            if password == "bad":
                raise smtplib.SMTPAuthenticationError(535, b"secret detail")

        def send_message(self, msg, to_addrs):
            calls["to"], calls["text"] = to_addrs, msg.get_content()

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    mailer = SmtpMailer(make_settings(SMTP_USER="me@gmail.com", SMTP_PASSWORD="pw"))
    mailer.send("a,b@example.com", "제목", "번호 123456")
    assert calls["server"] == ("smtp.gmail.com", 465)
    assert calls["login"] == ("me@gmail.com", "pw")
    assert calls["to"] == ["a,b@example.com"]
    assert "123456" in calls["text"]
    with pytest.raises(MailError) as err:
        SmtpMailer(make_settings(SMTP_USER="me@gmail.com", SMTP_PASSWORD="bad")).send("a@example.com", "제목", "본문")
    assert str(err.value) == "SMTPAuthenticationError"
