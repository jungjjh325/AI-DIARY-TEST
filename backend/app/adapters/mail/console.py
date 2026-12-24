"""개발용: 메일을 보내지 않고 서버 창에 보여 준다. 운영에서는 쓰지 않는다."""


class ConsoleMailer:
    def send(self, to: str, subject: str, text: str) -> None:
        print(f"\n===== [개발용 메일] 받는 사람: {to} =====\n{subject}\n\n{text}\n=====\n", flush=True)
