"""메일 발송 인터페이스."""
from typing import Protocol


class MailError(RuntimeError):
    """메일을 보내지 못했을 때 발생한다. 메시지에 주소·본문·비밀번호를 넣지 않는다."""


class Mailer(Protocol):
    def send(self, to: str, subject: str, text: str) -> None:
        """메일 한 통을 보낸다(블로킹). 실패하면 MailError."""
        ...
