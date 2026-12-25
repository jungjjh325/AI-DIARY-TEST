"""메일 발송 어댑터. 새 제공자는 Mailer를 구현해 make_mailer에 추가한다."""
from app.adapters.mail.base import Mailer, MailError
from app.adapters.mail.smtp import SmtpMailer

__all__ = ["MailError", "Mailer", "make_mailer"]


def make_mailer(settings) -> Mailer:
    """실제로 발송하는 구현만 쓴다. 인증번호가 서버 출력에 남는 개발용 구현은 두지 않는다."""
    return SmtpMailer(settings)
