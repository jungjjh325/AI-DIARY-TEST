"""일기 형식 검사.

기준값은 인자로 받고 파일 읽기와 print는 하지 않는다.
"""
import json
from dataclasses import dataclass, field
from datetime import datetime


class DiaryFormatError(ValueError):
    """날짜 형식 오류, 빈 내용, 날짜 중복 등 일기 파일 자체의 오류."""


@dataclass
class Diary:
    date: str
    content: str


@dataclass
class ValidationResult:
    valid: list[Diary] = field(default_factory=list)       # 날짜 오름차순 정렬됨
    excluded: list[int] = field(default_factory=list)      # min_chars 미만으로 제외된 편 번호(1부터)
    total_chars: int = 0
    problems: list[str] = field(default_factory=list)      # 분석 조건 미달 안내

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def start_date(self) -> str:
        return self.valid[0].date if self.valid else ""

    @property
    def end_date(self) -> str:
        return self.valid[-1].date if self.valid else ""


def parse_diaries(text: str) -> list[dict]:
    """JSON 문자열을 일기 목록으로 바꾼다. (파일/업로드 공용)"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise DiaryFormatError(f"일기 파일이 올바른 JSON이 아닙니다: {e}") from e
    if not isinstance(data, list):
        raise DiaryFormatError("일기 파일은 [{\"date\": ..., \"content\": ...}, ...] 형태의 목록이어야 합니다.")
    return data


def validate_diaries(
    raw: list[dict], *, min_chars: int = 100, min_count: int = 1, min_total_chars: int = 0
) -> ValidationResult:
    """형식 오류는 DiaryFormatError를 던지고, 분량 미달은 result.problems에 담는다.

    기준값(min_chars, min_count, min_total_chars)은 호출하는 쪽(설정)에서 넘긴다.
    """
    errors: list[str] = []
    seen: dict[str, int] = {}
    diaries: list[tuple[int, Diary]] = []

    for i, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            errors.append(f"{i}번째 일기: 객체 형식이 아닙니다.")
            continue
        date = str(item.get("date", "")).strip()
        content = item.get("content")
        content = content.strip() if isinstance(content, str) else ""

        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            errors.append(f"{i}번째 일기: 날짜 형식이 잘못되었습니다 ('{date}'). YYYY-MM-DD 형식으로 써 주세요.")
        else:
            if date in seen:
                errors.append(f"{i}번째 일기: 날짜 {date}가 {seen[date]}번째 일기와 중복됩니다.")
            else:
                seen[date] = i

        if not content:
            errors.append(f"{i}번째 일기: 내용이 비어 있습니다.")

        diaries.append((i, Diary(date=date, content=content)))

    if errors:
        raise DiaryFormatError("일기 파일에 오류가 있습니다:\n  - " + "\n  - ".join(errors))

    result = ValidationResult()
    for i, d in diaries:
        if len(d.content) < min_chars:
            result.excluded.append(i)
        else:
            result.valid.append(d)
    result.valid.sort(key=lambda d: d.date)
    result.total_chars = sum(len(d.content) for d in result.valid)

    count = len(result.valid)
    if count < min_count:
        result.problems.append(
            f"유효 일기가 {count}편입니다. 최소 {min_count}편이 필요해서 {min_count - count}편이 더 필요합니다."
        )
    if result.total_chars < min_total_chars:
        result.problems.append(
            f"유효 일기 글자 수 합계가 {result.total_chars:,}자입니다. "
            f"최소 {min_total_chars:,}자가 필요해서 {min_total_chars - result.total_chars:,}자가 더 필요합니다."
        )
    return result
