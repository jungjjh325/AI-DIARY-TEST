"""Gmail을 연결한다: 시험 메일이 실제로 나가면 backend/.env에 저장한다. 비밀번호는 화면에 표시하지 않는다."""
import getpass
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
from app.adapters.mail.base import MailError  # noqa: E402
from app.adapters.mail.smtp import SmtpMailer  # noqa: E402
from app.config import Settings  # noqa: E402

ENV_FILE = BACKEND / ".env"


def save_env(values: dict[str, str]) -> None:
    """다른 줄은 그대로 두고 해당 키만 바꾼다. 없는 키는 끝에 더한다."""
    lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines() if ENV_FILE.exists() else []
    lines = [line for line in lines if line.split("=", 1)[0].strip() not in values]
    lines += [f"{key}={value}" for key, value in values.items()]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    print("인증 메일을 보낼 Gmail을 연결합니다.\n"
          "  1) 구글 계정에 2단계 인증 켜기\n"
          "  2) https://myaccount.google.com/apppasswords 에서 앱 비밀번호 만들기 (16자리)\n")
    user = input("보내는 Gmail 주소: ").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", user):
        print("✖ 이메일 주소 형식이 아닙니다.")
        return 1
    print("앱 비밀번호를 붙여넣고 엔터 (마우스 오른쪽 클릭 = 붙여넣기). 화면에 안 보이는 것이 정상입니다.")
    password = re.sub(r"[^A-Za-z]", "", getpass.getpass("앱 비밀번호: "))
    if len(password) != 16:
        print(f"✖ 앱 비밀번호는 영문 16자리인데 {len(password)}자리가 들어왔습니다. 구글 로그인 비밀번호가 아닙니다.")
        return 1
    to = input("시험 메일을 받을 주소 (그냥 엔터 = 보내는 주소와 같게): ").strip() or user

    values = {"EMAIL_VERIFICATION_REQUIRED": "true", "EMAIL_PROVIDER": "smtp",
              "SMTP_USER": user, "SMTP_PASSWORD": password}
    print("시험 메일 보내는 중...")
    try:
        SmtpMailer(Settings(**values)).send(to, "[AI 일기장] 메일 연결 확인", "이 메일이 보이면 연결된 것입니다.")
    except MailError as exc:
        if str(exc) == "SMTPAuthenticationError":
            print("✖ 구글이 거부했습니다. 주소와 앱 비밀번호, 2단계 인증을 확인해 주세요. (저장하지 않음)")
        else:
            print(f"✖ 메일을 보내지 못했습니다({exc}). 인터넷이나 방화벽(465 포트)을 확인해 주세요. (저장하지 않음)")
        return 1
    save_env(values)
    print(f"✔ 보냈습니다. {to} 메일함을 확인하세요 (없으면 스팸함도).\n"
          "✔ backend\\.env에 저장했습니다. 2-start.bat 창을 닫고 다시 켜면 인증번호가 진짜 메일로 갑니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
