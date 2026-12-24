"""내 PC MongoDB에 저장된 회원을 보고 지운다. 비밀번호 해시는 앞부분만 표시한다."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))
from pymongo import MongoClient  # noqa: E402
from pymongo.errors import PyMongoError  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import make_mongo_client  # noqa: E402
from app.services.users import delete_account  # noqa: E402

cfg = get_settings()
db = MongoClient(cfg.MONGODB_URI, serverSelectionTimeoutMS=3000, tz_aware=True)[cfg.MONGODB_DB]


def name_of(user: dict) -> str:
    return user.get("email") or f"카카오 {user.get('kakao_id', '?')}"


async def delete(user_id) -> None:
    """서버의 탈퇴와 똑같이 그 회원의 설문·대화·토큰까지 지운다."""
    client = make_mongo_client(cfg)
    try:
        await delete_account(client[cfg.MONGODB_DB], user_id)
    finally:
        await client.close()


while True:
    users = []
    try:
        users = list(db.users.find().sort("created_at", 1))
        print(f"\n=== DB {cfg.MONGODB_DB} / users : 회원 {len(users)}명 ===")
        for n, u in enumerate(users, 1):
            print(f"[{n}] {name_of(u)}\n    닉네임: {u['nickname']}\n"
                  f"    가입: {u['created_at'].astimezone():%Y-%m-%d %H:%M:%S}\n"
                  f"    비밀번호(암호화됨): {(u.get('password_hash') or '없음')[:20]}")
    except PyMongoError:
        print("\nDB에 연결할 수 없습니다. 2-start.bat을 먼저 켜 주세요.")
    try:
        cmd = input("\n엔터 = 새로고침, 번호 = 그 회원 지우기, q = 끝내기: ").strip().lower()
        if cmd == "q":
            break
        if not cmd:
            continue
        if not cmd.isdecimal() or not 1 <= int(cmd) <= len(users):
            print("목록에 있는 번호를 입력해 주세요.")
            continue
        target = users[int(cmd) - 1]
        print(f"'{name_of(target)}' 회원과 그 데이터를 모두 지웁니다. 되돌릴 수 없습니다.")
        if input("지울까요? (y/n): ").strip().lower() != "y":
            print("지우지 않았습니다.")
            continue
        asyncio.run(delete(target["_id"]))
        print("지웠습니다.")
    except (EOFError, KeyboardInterrupt):
        break
    except Exception as exc:
        print(f"지우지 못했습니다({type(exc).__name__}). 새로고침하고 다시 해 주세요.")
