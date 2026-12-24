"""SMTP(SSL) 메일 발송. 기본값은 Gmail이고 계정의 '앱 비밀번호'가 필요하다."""
import smtplib
import ssl
from email.message import EmailMessage

from app.adapters.mail.base import MailError
from app.errors import AppError

TIMEOUT = 10


class SmtpMailer:
    def __init__(self, settings):
        self._settings = settings

    def send(self, to: str, subject: str, text: str) -> None:
        cfg = self._settings
        if not cfg.SMTP_USER or not cfg.SMTP_PASSWORD:
            raise AppError(500, "SERVER_MISCONFIGURED",
                           "서버 설정(SMTP_USER, SMTP_PASSWORD)이 없습니다. 관리자에게 알려 주세요.")
        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = cfg.SMTP_USER
            msg["To"] = to
            msg.set_content(text)
            with smtplib.SMTP_SSL(cfg.SMTP_HOST, cfg.SMTP_PORT, timeout=TIMEOUT,
                                  context=ssl.create_default_context()) as smtp:
                smtp.login(cfg.SMTP_USER, cfg.SMTP_PASSWORD)
                # 받는 사람을 직접 지정해 쉼표가 든 주소가 여러 명으로 풀리지 않게 한다
                smtp.send_message(msg, to_addrs=[to])
        except (smtplib.SMTPException, OSError, ValueError) as exc:
            raise MailError(type(exc).__name__) from None
