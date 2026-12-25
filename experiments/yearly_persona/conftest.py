"""backend의 공용 도구(템플릿 치환, 가짜 AI)를 불러올 수 있게 한다."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
