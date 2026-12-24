"""카카오 키를 backend/.env에 저장한다. 시크릿은 화면에 표시하지 않는다."""
import getpass
import sys
from pathlib import Path

from setup_mail import save_env

REDIRECT = "http://localhost:8000/auth/kakao/callback"
# 예전 카카오 체험(PR #2)에서 입력한 키가 남아 있으면 다시 쓴다
OLD_ENV = Path(__file__).resolve().parents[3] / "AI-DIARY-kakao" / ".env"
KEYS = ("KAKAO_REST_API_KEY", "KAKAO_CLIENT_SECRET")


def old_keys() -> dict[str, str]:
    if not OLD_ENV.exists():
        return {}
    pairs = (line.split("=", 1) for line in OLD_ENV.read_text(encoding="utf-8-sig").splitlines() if "=" in line)
    found = {k.strip(): v.strip() for k, v in pairs if k.strip() in KEYS and v.strip()}
    return found if len(found) == len(KEYS) else {}


def main() -> int:
    print("카카오 로그인을 연결합니다. https://developers.kakao.com 의 내 애플리케이션에서 확인하세요.\n"
          f"  리다이렉트 URI는 {REDIRECT} 로 등록되어 있어야 합니다.\n")
    keys = old_keys()
    if keys and input(f"예전에 입력한 키가 있습니다({OLD_ENV}). 그대로 쓸까요? (y/n): ").strip().lower() != "y":
        keys = {}
    if not keys:
        rest = input("REST API 키: ").strip()
        print("클라이언트 시크릿을 붙여넣고 엔터 (마우스 오른쪽 클릭 = 붙여넣기). 화면에 안 보이는 것이 정상입니다.")
        keys = dict(zip(KEYS, (rest, getpass.getpass("클라이언트 시크릿: ").strip()), strict=True))
    if not all(v.isascii() and v.isalnum() for v in keys.values()):
        print("✖ 키가 비어 있거나 이상한 글자가 들어 있습니다. 저장하지 않았습니다.")
        return 1
    save_env({**keys, "KAKAO_REDIRECT_URIS": REDIRECT, "KAKAO_DEV_FRONT_URL": "http://localhost:5173"})
    print("✔ backend\\.env에 저장했습니다. 2-start.bat 창을 닫고 다시 켠 뒤 화면에서 카카오 로그인을 눌러 보세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
