"""일기를 한 편씩 읽으며 한 해의 인격 후보를 좁힌다 (순수 코드, 실험 단계).

1. read_diary: 일기가 들어올 때마다 후보를 찾아 모은다.
2. settle: 30편이 모였을 때와 그 뒤 5편마다(settle_due), 같은 뜻의 후보를 묶고 일기 전체에서 다시 세어 인격을 정한다.

AI는 근거를 찾기만 하고 점수와 확정·탈락은 이 코드가 정한다. 일기에 실제로 없는 근거는 버린다.
해마다 TraitSet을 따로 만들어 다른 해의 일기가 섞이지 않게 한다. 앱(backend/)은 이 파일을 쓰지 않는다.
"""
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date as Date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from app.core.templates import render_template

MAX_ATTEMPTS = 3
OPEN_AT = 30      # 그 해의 정식 인격이 생기는 일기 수
SETTLE_EVERY = 5  # 그 뒤로 인격을 다시 정하는 간격
RECOUNT_CHUNK = 40  # 한 번에 다시 세는 특징 수. 너무 많으면 답이 길어져 끊긴다
PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
Status = Literal["candidate", "fixed", "dropped"]


def _prompt(name: str) -> str:
    return (PROMPT_DIR / name).read_text(encoding="utf-8")


@dataclass(frozen=True)
class Rules:
    """임의로 정한 출발점. 실험으로 조정한다."""
    fix_min: int = 3          # 확정: 지지가 이만큼 이상이면서
    fix_share: float = 0.1    # 읽은 일기의 이 비율 이상이고(30편이면 3편, 50편이면 5편)
    fix_ratio: float = 0.8    # 지지/(지지+반대)가 이 이상
    drop_against: int = 3     # 탈락: 반대가 이만큼 이상이고 지지보다 많음
    stale_after: int = 15     # 탈락: 확정 전인데 일기 이만큼을 읽는 동안 다시 안 나옴


@dataclass
class Trait:
    id: str
    category: str
    text: str
    last_seen: int  # 마지막으로 지지받은 때(그때까지 읽은 일기 수)
    evidence: list[tuple[str, str, str]] = field(default_factory=list)  # (날짜, "지지"|"반대", 문장)
    status: Status = "candidate"

    @property
    def support(self) -> int:
        return sum(kind == "지지" for _, kind, _ in self.evidence)

    @property
    def against(self) -> int:
        return sum(kind == "반대" for _, kind, _ in self.evidence)


class _Vote(BaseModel):
    id: str
    문장: str


class _New(BaseModel):
    분류: Literal["말투", "성향", "감정"]
    내용: str
    문장: str


class TraitUpdate(BaseModel):
    지지: list[_Vote]
    반대: list[_Vote]
    새_후보: list[_New]


class _Group(BaseModel):
    내용: str
    ids: list[str]


class _Merge(BaseModel):
    묶음: list[_Group]


class _Quote(BaseModel):
    날짜: str
    문장: str


class _Count(BaseModel):
    id: str
    지지: list[_Quote]
    반대: list[_Quote]


class _Recount(BaseModel):
    결과: list[_Count]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text.strip().strip("\"'“”‘’"))


def _quoted(sentence: str, content: str) -> bool:
    return len(_squash(sentence)) >= 2 and _squash(sentence) in _squash(content)


def _judge(t: Trait, read: int, rules: Rules) -> Status:
    if t.against >= rules.drop_against and t.against > t.support:
        return "dropped"
    if (t.support >= max(rules.fix_min, math.ceil(read * rules.fix_share))
            and t.support / (t.support + t.against) >= rules.fix_ratio):
        return "fixed"
    return "candidate"


class TraitSet:
    """한 해의 후보 모음."""

    def __init__(self, rules: Rules | None = None):
        self.rules = rules or Rules()
        self.items: list[Trait] = []
        self.dates: list[str] = []  # 읽은 일기 (읽은 순서)

    def count(self, status: Status) -> int:
        return sum(t.status == status for t in self.items)

    def alive(self) -> list[Trait]:
        return [t for t in self.items if t.status != "dropped"]

    def apply(self, date: str, content: str, update: TraitUpdate) -> None:
        """일기 한 편의 판단을 반영한다. 같은 일기를 두 번 넣지 않는 것은 read_diary가 막는다."""
        self.dates.append(date)
        votes: dict[str, dict[str, str]] = {"지지": {}, "반대": {}}  # 일기 한 편은 후보마다 한 표
        known = {t.id: t for t in self.items}
        for kind, given in (("지지", update.지지), ("반대", update.반대)):
            for v in given:
                if v.id in known and _quoted(v.문장, content):
                    votes[kind].setdefault(v.id, v.문장.strip())
        by_text = {_squash(t.text): t for t in self.items}
        for n in update.새_후보:
            key = _squash(n.내용)
            if not key or not _quoted(n.문장, content):
                continue
            if key not in by_text:
                by_text[key] = Trait(f"t{len(self.items) + 1}", n.분류, n.내용.strip(), len(self.dates))
                self.items.append(by_text[key])
            votes["지지"].setdefault(by_text[key].id, n.문장.strip())

        for t in self.items:
            pro, con = votes["지지"].get(t.id), votes["반대"].get(t.id)
            if pro and not con:
                t.evidence.append((date, "지지", pro))
                t.last_seen = len(self.dates)
            elif con and not pro:
                t.evidence.append((date, "반대", con))
            t.status = _judge(t, len(self.dates), self.rules)
            if t.status == "candidate" and len(self.dates) - t.last_seen >= self.rules.stale_after:
                t.status = "dropped"


def update_prompt(traits: TraitSet, date: str, content: str) -> str:
    listed = "\n".join(f"{t.id} | {t.category} | {t.text}" for t in traits.alive()) or "(아직 없음)"
    return render_template(_prompt("trait_update_prompt.txt"),
                           {"현재_후보": listed, "날짜": date, "일기": content})


def _ask(llm, prompt: str, model: type[BaseModel], what: str):
    for _ in range(MAX_ATTEMPTS):
        raw = llm.complete([{"role": "user", "content": prompt}], json_mode=True)
        try:
            return model.model_validate_json(raw)
        except ValidationError:
            continue
    raise ValueError(f"{what}: AI 답이 형식에 맞지 않아 {MAX_ATTEMPTS}번 시도 후 중단했습니다.")


def read_diary(traits: TraitSet, date: str, content: str, llm) -> bool:
    """일기 한 편을 AI에게 보여 주고 결과를 반영한다. 이미 읽은 날짜면 AI를 부르지 않고 False.

    답의 형식이 계속 틀리면 ValueError이고 후보는 그대로다.
    """
    if date in traits.dates:
        return False
    traits.apply(date, content, _ask(llm, update_prompt(traits, date, content), TraitUpdate, f"{date} 일기"))
    return True


def settle(traits: TraitSet, diaries: Iterable[dict], llm) -> list[Trait]:
    """같은 뜻의 후보를 묶고 일기 전체에서 다시 센 특징 목록. 확정된 것이 그 해의 인격이다. traits는 바꾸지 않는다.

    잠시 안 보여 탈락했던 후보도 다시 센다. diaries는 traits가 읽은 일기만 쓴다.
    """
    if not traits.items:
        return []
    texts = {d["date"]: d["content"] for d in diaries if d["date"] in traits.dates}
    listed = "\n".join(f"{t.id} | {t.category} | {t.text}" for t in traits.items)
    prompt = render_template(_prompt("trait_merge_prompt.txt"), {"특징_목록": listed})
    merged = _ask(llm, prompt, _Merge, "특징 묶기")

    left = {t.id: t for t in traits.items}
    out: list[Trait] = []
    for g in merged.묶음:
        members = [left.pop(i) for i in dict.fromkeys(g.ids) if i in left]
        if len(members) == 1 or not g.내용.strip():
            left.update((t.id, t) for t in members)  # 묶을 짝이 없으면 원래 문장을 그대로 쓴다
        elif members:
            out.append(Trait("", members[0].category, g.내용.strip(), 0))
    out += [Trait("", t.category, t.text, 0) for t in left.values()]
    for n, t in enumerate(out, 1):
        t.id = f"p{n}"

    body = "\n\n".join(f"[{d}]\n{c}" for d, c in sorted(texts.items()))
    for start in range(0, len(out), RECOUNT_CHUNK):
        chunk = {t.id: t for t in out[start:start + RECOUNT_CHUNK]}
        prompt = render_template(_prompt("trait_recount_prompt.txt"), {
            "특징_목록": "\n".join(f"{t.id} | {t.category} | {t.text}" for t in chunk.values()),
            "일기_전체_날짜순": body,
        })
        for c in _ask(llm, prompt, _Recount, "다시 세기").결과:
            t = chunk.pop(c.id, None)
            if t is None:
                continue
            pro, con = ({q.날짜: q.문장.strip() for q in given if q.날짜 in texts and _quoted(q.문장, texts[q.날짜])}
                        for given in (c.지지, c.반대))
            for date in sorted(pro.keys() ^ con.keys()):  # 한 일기가 둘 다면 세지 않는다
                t.evidence.append((date, "지지", pro[date]) if date in pro else (date, "반대", con[date]))
            t.status = _judge(t, len(texts), traits.rules)
    return sorted(out, key=lambda t: (-t.support, t.against))


def settle_due(count: int) -> bool:
    """그 해 일기가 count편이 된 지금 인격을 (다시) 정할 때인지. 30, 35, 40…편이다."""
    return count >= OPEN_AT and (count - OPEN_AT) % SETTLE_EVERY == 0


def group_by_year(diaries: Iterable[dict]) -> dict[int, list[dict]]:
    """일기에 적힌 날짜의 연도로 나누고 날짜순으로 놓는다."""
    out: dict[int, list[dict]] = {}
    seen: set[str] = set()
    for d in sorted(diaries, key=lambda d: d["date"]):
        if d["date"] in seen:
            raise ValueError(f"{d['date']} 일기가 두 편입니다.")
        seen.add(d["date"])
        out.setdefault(Date.fromisoformat(d["date"]).year, []).append(d)
    return out
