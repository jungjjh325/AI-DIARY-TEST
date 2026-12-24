"""메일 발송 어댑터. 새 제공자는 Mailer를 구현해 make_mailer에 추가한다."""
from app.adapters.mail.base import Mailer, MailError
from app.adapters.mail.console import ConsoleMailer
from app.adapters.mail.smtp import SmtpMailer

__all__ = ["MailError", "Mailer", "make_mailer"]


def make_mailer(settings) -> Mailer:
    """EMAIL_PROVIDER에 따라 구현을 만든다 ("console" | "smtp")."""
    provider = (settings.EMAIL_PROVIDER or "").strip().lower()
    if provider == "console":
        return ConsoleMailer()
    if provider == "smtp":
        return SmtpMailer(settings)
    raise ValueError(f"알 수 없는 EMAIL_PROVIDER입니다: {settings.EMAIL_PROVIDER!r} (console 또는 smtp)")
