"""일기를 한 편씩 넣으며 해마다 인격 후보가 어떻게 좁혀지는지 기록한다. 서버와 DB는 쓰지 않는다.

    cd experiments/yearly_persona
    python run.py samples/diaries_2025.json samples/diaries_2026.json --out <결과 폴더>

일기 본문은 고른 AI 회사로 전송된다. 결과에는 본문과 근거 문장을 남기지 않고 날짜만 남긴다.
--llm codex는 로그인된 Codex(ChatGPT)를, --llm env는 backend/.env의 LLM 설정을 쓴다.
"""
import argparse
import json
import random
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.adapters.llm import make_llm  # noqa: E402
from app.config import get_settings  # noqa: E402
from traits import TraitSet, group_by_year, read_diary, settle, settle_due  # noqa: E402

STEP = 10


class CodexLLM:
    """codex exec로 묻는다. 저장소를 보지 않도록 빈 폴더에서 읽기 전용으로 돌린다."""

    def complete(self, messages, *, json_mode=False) -> str:
        prompt = "도구를 쓰지 말고 바로 답해.\n\n" + "\n\n".join(m["content"] for m in messages)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.txt"
            for _ in range(3):  # 통신 오류로 긴 실험이 끊기지 않게 다시 시도한다
                res = subprocess.run(
                    ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "--effort", "low",
                     "-o", str(out), "-"],
                    input=prompt, text=True, cwd=tmp, capture_output=True, timeout=300)
                if res.returncode == 0 and out.exists():
                    return out.read_text(encoding="utf-8")
        raise RuntimeError(f"codex 실행 실패(종료 코드 {res.returncode})")


def dump(items) -> list[dict]:
    return [{"id": t.id, "분류": t.category, "내용": t.text, "상태": t.status, "지지": t.support, "반대": t.against,
             "근거": [[date, kind] for date, kind, _ in t.evidence]} for t in items]


def run(year: int, diaries: list[dict], order: int, llm, out: Path) -> dict:
    """order 0은 날짜순, 그 밖은 그 번호로 섞은 순서."""
    if order:
        diaries = random.Random(order).sample(diaries, len(diaries))
    traits, steps, personas, before = TraitSet(), [], {}, set()
    for n, d in enumerate(diaries, 1):
        read_diary(traits, d["date"], d["content"], llm)
        if n % STEP == 0 or n == len(diaries):
            fixed = {t.id for t in traits.items if t.status == "fixed"}
            both = fixed | before
            steps.append({"일기": n, "후보": traits.count("candidate"), "확정": len(fixed),
                          "탈락": traits.count("dropped"), "확정_id": sorted(fixed),
                          "직전_대비_바뀐_비율": round(len(fixed ^ before) / len(both), 2) if both else 0.0})
            before = fixed
            print(f"{year}년 순서{order} {n}편: 후보 {steps[-1]['후보']} 확정 {len(fixed)} "
                  f"탈락 {steps[-1]['탈락']} 바뀜 {steps[-1]['직전_대비_바뀐_비율']}", flush=True)
        if settle_due(n):
            personas[n] = dump(settle(traits, diaries[:n], llm))
            print(f"{year}년 순서{order} {n}편 인격: 확정 {sum(t['상태'] == 'fixed' for t in personas[n])}", flush=True)
    result = {
        "연도": year, "순서": order, "읽은_순서": traits.dates, "단계": steps, "인격": personas,
        "특징": dump(traits.items),
    }
    (out / f"{year}_{order}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--llm", choices=["codex", "env"], default="codex")
    p.add_argument("--orders", type=int, default=3, help="해마다 순서를 바꿔 돌릴 횟수 (첫 번째는 날짜순)")
    a = p.parse_args()
    years = group_by_year(d for f in a.files for d in json.loads(f.read_text(encoding="utf-8")))
    a.out.mkdir(parents=True, exist_ok=True)
    llm = CodexLLM() if a.llm == "codex" else make_llm(get_settings())
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(run, y, ds, o, llm, a.out) for y, ds in years.items() for o in range(a.orders)]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
