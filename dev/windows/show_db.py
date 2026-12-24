"""내 PC MongoDB에 저장된 회원을 보여 준다(읽기만 함). 비밀번호 해시는 앞부분만 표시한다."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from pymongo import MongoClient  # noqa: E402
from pymongo.errors import PyMongoError  # noqa: E402

from app.config import get_settings  # noqa: E402

cfg = get_settings()
db = MongoClient(cfg.MONGODB_URI, serverSelectionTimeoutMS=3000, tz_aware=True)[cfg.MONGODB_DB]
while True:
    try:
        users = list(db.users.find().sort("created_at", 1))
        print(f"\n=== DB {cfg.MONGODB_DB} / users : 회원 {len(users)}명 ===")
        for u in users:
            print(f"- 이메일: {u.get('email', '(없음)')}\n  닉네임: {u['nickname']}\n"
                  f"  가입: {u['created_at'].astimezone():%Y-%m-%d %H:%M:%S}\n"
                  f"  비밀번호(암호화됨): {u.get('password_hash', '(없음)')[:20]}...\n  id: {u['_id']}")
    except PyMongoError:
        print("\nDB에 연결할 수 없습니다. 2-start.bat을 먼저 켜 주세요.")
    try:
        if input("\n엔터 = 새로고침, q = 끝내기: ").strip().lower() == "q":
            break
    except (EOFError, KeyboardInterrupt):
        break
