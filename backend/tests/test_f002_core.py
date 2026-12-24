"""F-002 AC-008: 이식한 core 모듈(validate·templates·profile·prompts)이 원본 규칙을 지킨다.

원본(옛 프로토타입)은 저장소에서 지웠다. 원본과 비교하던 값은 해시와 기대값으로 고정해 두었다.
"""

import hashlib
import json
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
CORE_PROMPTS = BACKEND_DIR / "app" / "core" / "prompts"
# 프롬프트 원문의 sha256 (원문 수정 금지)
ORIGINAL_PROMPT_SHA256 = {
    "profile_prompt.txt": "3587eb4797d0c63d26f0a717457002f67d86360aafccdeaad564975c7168ae2c",
    "chat_prompt.txt": "ed89eb54f5f7e296edbf753e93b0650e9a8a65763210c9801d28bf5f8484f863",
}


def text_of(n, ch="가"):
    return ch * n


# 원본 Profile에 넣던 형식의 JSON (한글 필드)
SAMPLE_PROFILE = {
    "기본_성향": {
        "말투": {"설명": "반말로 짧게 말하고 ㅋㅋ를 자주 쓴다", "자주_쓰는_표현": ["ㅋㅋ", "진짜"],
                 "근거_문장": ["오늘 진짜 좋았다 ㅋㅋ"]},
        "관심사": {"설명": "산책과 동네 빵집", "근거_문장": ["빵집에 들러 소금빵을 샀다"]},
        "생각하는_방식": {"설명": "걱정이 많지만 금방 털어낸다", "근거_문장": ["뭐 어떻게든 되겠지"], "추정": True},
    },
    "감정_패턴": [
        {"감정": "기쁨", "빈도": "자주", "주요_원인": ["날씨"], "이_감정일_때_말투": "느낌표가 많아진다",
         "근거_문장": ["하늘이 맑아서 기분이 좋았다"]},
    ],
    "사건_기록": [
        {"날짜": "2026-01-15", "사건": "산책", "행동": "소금빵을 샀다", "감정": "기쁨", "함께한_사람": "친구"},
    ],
    "반복되는_고민_바람": ["과제를 미루지 않기"],
    "이_시기에_모르는_것": ["회사 생활"],
}


# ---------------------------------------------------------------------------
# 프롬프트 원문
# ---------------------------------------------------------------------------

# AC-008: core/prompts의 profile_prompt.txt·chat_prompt.txt는 원문과 바이트 단위로 같다
@pytest.mark.parametrize("name", ["profile_prompt.txt", "chat_prompt.txt"])
def test_ac_008_prompt_files_identical_to_original(name):
    ported = CORE_PROMPTS / name
    assert ported.is_file(), f"이식한 프롬프트가 없음: {ported}"
    assert hashlib.sha256(ported.read_bytes()).hexdigest() == ORIGINAL_PROMPT_SHA256[name]


# AC-008: core.templates.load_prompt는 core/prompts에서 원문 그대로 읽는다
@pytest.mark.parametrize("name", ["profile_prompt.txt", "chat_prompt.txt"])
def test_ac_008_load_prompt_reads_core_prompts(name):
    from app.core import templates

    assert Path(templates.PROMPT_DIR).resolve() == CORE_PROMPTS.resolve()
    assert templates.load_prompt(name) == (CORE_PROMPTS / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# templates
# ---------------------------------------------------------------------------

# AC-008: 자리표시자를 str.replace로 치환한다 (JSON 중괄호는 그대로, 원본과 같은 결과)
def test_ac_008_render_template_matches_original():
    from app.core.templates import render_template

    template = '이름: {{이름}}, 다시 {{이름}}\n{"키": [1, 2], "중첩": {"a": {}}}\n날짜 {{날짜}}'
    values = {"이름": "하루", "날짜": "2026-01-15"}
    result = render_template(template, values)
    assert result == '이름: 하루, 다시 하루\n{"키": [1, 2], "중첩": {"a": {}}}\n날짜 2026-01-15'


# AC-008 (실패 경로): 치환 후 {{가 남으면 TemplateError (ValueError 하위)
def test_ac_008_leftover_placeholder_raises_template_error():
    from app.core.templates import TemplateError, render_template

    assert issubclass(TemplateError, ValueError)
    with pytest.raises(TemplateError):
        render_template("안녕 {{이름}}, 오늘은 {{날짜}}", {"이름": "하루"})


# AC-008 (실패 경로): 닫히지 않은 {{도 남은 자리표시자로 본다
def test_ac_008_unclosed_braces_raise_template_error():
    from app.core.templates import TemplateError, render_template

    with pytest.raises(TemplateError):
        render_template("값이 {{ 열리기만 했다", {})


# AC-008: 실제 chat_prompt.txt도 모든 값을 주면 {{ 없이 렌더링되고, 하나라도 빠지면 TemplateError
def test_ac_008_chat_prompt_render_complete_and_missing():
    from app.core.templates import TemplateError, load_prompt, render_template

    template = load_prompt("chat_prompt.txt")
    names = ["시작날짜", "끝날짜", "현재날짜", "프로필_기본_성향", "프로필_감정_패턴", "프로필_사건_기록",
             "프로필_반복되는_고민_바람", "프로필_이_시기에_모르는_것", "선택한_감정"]
    values = {n: f"<{n}>" for n in names}
    rendered = render_template(template, values)
    assert "{{" not in rendered
    assert "<선택한_감정>" in rendered

    missing = dict(values)
    missing.pop("선택한_감정")
    with pytest.raises(TemplateError):
        render_template(template, missing)


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------

# AC-008: min_chars(기본 100) 미만 일기는 유효 일기에서 빠지고 편 번호(1부터)가 excluded에 담긴다
def test_ac_008_short_diary_excluded_by_default():
    from app.core.validate import validate_diaries

    raw = [
        {"date": "2026-01-03", "content": text_of(100)},  # 경계값: 100자는 유효
        {"date": "2026-01-01", "content": text_of(99)},   # 99자는 제외
        {"date": "2026-01-02", "content": text_of(150, "나")},
    ]
    result = validate_diaries(raw)
    assert result.excluded == [2]
    assert [d.date for d in result.valid] == ["2026-01-02", "2026-01-03"]  # 날짜순
    assert result.total_chars == 250
    assert result.start_date == "2026-01-02"
    assert result.end_date == "2026-01-03"
    assert result.ok  # 기본 min_count=1, min_total_chars=0


# AC-008: 기준값은 인자로 바꿀 수 있다 (min_chars=50이면 99자 일기도 유효)
def test_ac_008_min_chars_is_argument():
    from app.core.validate import validate_diaries

    raw = [{"date": "2026-01-01", "content": text_of(99)}, {"date": "2026-01-02", "content": text_of(49)}]
    result = validate_diaries(raw, min_chars=50)
    assert [d.date for d in result.valid] == ["2026-01-01"]
    assert result.excluded == [2]
    strict = validate_diaries(raw, min_chars=100)
    assert strict.valid == []
    assert strict.excluded == [1, 2]


# AC-008: min_count·min_total_chars 미달은 예외가 아니라 problems로 알린다
def test_ac_008_thresholds_produce_problems():
    from app.core.validate import validate_diaries

    raw = [{"date": "2026-01-01", "content": text_of(120)}]
    result = validate_diaries(raw, min_count=2, min_total_chars=500)
    assert not result.ok
    assert len(result.problems) == 2
    assert all(isinstance(p, str) and p for p in result.problems)
    assert validate_diaries(raw, min_count=1, min_total_chars=120).ok


# AC-008: 원본 기준값(20편·3,000자)을 주면 원본 validate와 같은 결과다
def test_ac_008_same_result_as_original():
    from app.core.validate import validate_diaries

    # 15편 중 2편은 100자 미만 → 유효 13편(20편 미달), 합계 1,859자(3,000자 미달) → problems 2개
    raw = [{"date": f"2026-01-{d:02d}", "content": text_of(80 + d * 7)} for d in range(1, 16)]
    raw.reverse()
    result = validate_diaries(raw, min_chars=100, min_count=20, min_total_chars=3000)
    assert [(d.date, d.content) for d in result.valid] == [
        (f"2026-01-{d:02d}", text_of(80 + d * 7)) for d in range(3, 16)]
    assert result.excluded == [14, 15]
    assert result.total_chars == 1859
    assert len(result.problems) == 2
    assert not result.ok


# AC-008 (실패 경로): 날짜 형식 오류는 DiaryFormatError (ValueError 하위)
@pytest.mark.parametrize("bad_date", ["2026/01/01", "2026-13-01", "2026-02-30", "어제", ""])
def test_ac_008_bad_date_raises_format_error(bad_date):
    from app.core.validate import DiaryFormatError, validate_diaries

    assert issubclass(DiaryFormatError, ValueError)
    raw = [{"date": "2026-01-01", "content": text_of(120)}, {"date": bad_date, "content": text_of(120)}]
    with pytest.raises(DiaryFormatError):
        validate_diaries(raw)


# AC-008 (실패 경로): 빈 내용·날짜 중복도 DiaryFormatError
@pytest.mark.parametrize(
    "raw",
    [
        [{"date": "2026-01-01", "content": "   "}],
        [{"date": "2026-01-01"}],
        [{"date": "2026-01-01", "content": text_of(120)}, {"date": "2026-01-01", "content": text_of(130)}],
    ],
    ids=["blank", "missing-content", "duplicate-date"],
)
def test_ac_008_blank_or_duplicate_raises_format_error(raw):
    from app.core.validate import DiaryFormatError, validate_diaries

    with pytest.raises(DiaryFormatError):
        validate_diaries(raw)


# AC-008 (실패 경로): parse_diaries는 JSON이 아니거나 목록이 아니면 DiaryFormatError
@pytest.mark.parametrize("text", ["{이건 JSON 아님", '{"date": "2026-01-01"}'])
def test_ac_008_parse_diaries_errors(text):
    from app.core.validate import DiaryFormatError, parse_diaries

    with pytest.raises(DiaryFormatError):
        parse_diaries(text)


# AC-008: parse_diaries는 올바른 목록을 그대로 돌려준다
def test_ac_008_parse_diaries_ok():
    from app.core.validate import parse_diaries

    data = [{"date": "2026-01-01", "content": "내용"}]
    assert parse_diaries(json.dumps(data, ensure_ascii=False)) == data


# AC-008: core.validate는 출력(print)을 하지 않는다
def test_ac_008_validate_prints_nothing(capsys):
    from app.core.validate import validate_diaries

    validate_diaries([{"date": "2026-01-01", "content": text_of(10)}], min_count=3, min_total_chars=999)
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


# ---------------------------------------------------------------------------
# profile
# ---------------------------------------------------------------------------

def _field_tree(model):
    """pydantic 모델의 필드 이름을 중첩 구조까지 모은다."""
    import typing

    from pydantic import BaseModel

    tree = {}
    for name, info in model.model_fields.items():
        ann = info.annotation
        inner = typing.get_args(ann)[0] if typing.get_args(ann) else ann
        if isinstance(inner, type) and issubclass(inner, BaseModel):
            tree[name] = _field_tree(inner)
        else:
            tree[name] = None
    return tree


# AC-008: core.profile.Profile은 원본 schemas.Profile과 같은 한글 필드 구조다
def test_ac_008_profile_same_fields_as_original():
    from app.core.profile import Profile

    assert _field_tree(Profile) == {
        "기본_성향": {
            "말투": {"설명": None, "자주_쓰는_표현": None, "근거_문장": None},
            "관심사": {"설명": None, "근거_문장": None},
            "생각하는_방식": {"설명": None, "근거_문장": None, "추정": None},
        },
        "감정_패턴": {"감정": None, "빈도": None, "주요_원인": None, "이_감정일_때_말투": None, "근거_문장": None},
        "사건_기록": {"날짜": None, "사건": None, "행동": None, "감정": None, "함께한_사람": None},
        "반복되는_고민_바람": None,
        "이_시기에_모르는_것": None,
    }


# AC-008: 원본 Profile JSON을 그대로 검증하고 결과도 원본과 같다
def test_ac_008_profile_validates_original_json():
    from app.core.profile import Profile

    raw = json.dumps(SAMPLE_PROFILE, ensure_ascii=False)
    mine = Profile.model_validate_json(raw)
    assert mine.model_dump() == SAMPLE_PROFILE
    assert mine.기본_성향.생각하는_방식.추정 is True
    assert mine.all_evidence() == [
        "오늘 진짜 좋았다 ㅋㅋ", "빵집에 들러 소금빵을 샀다", "뭐 어떻게든 되겠지", "하늘이 맑아서 기분이 좋았다"]


# AC-008: 원본처럼 선택 필드는 기본값을 갖고 모르는 키는 무시한다
def test_ac_008_profile_defaults_and_extra_ignored():
    from app.core.profile import Profile

    data = json.loads(json.dumps(SAMPLE_PROFILE))
    data["모르는_키"] = "무시"
    del data["반복되는_고민_바람"]
    del data["기본_성향"]["생각하는_방식"]["추정"]
    profile = Profile.model_validate(data)
    assert profile.반복되는_고민_바람 == []
    assert profile.기본_성향.생각하는_방식.추정 is False


# AC-008 (실패 경로): 필수 필드가 빠진 JSON은 원본과 똑같이 검증 오류다
def test_ac_008_profile_rejects_missing_required():
    from pydantic import ValidationError

    from app.core.profile import Profile

    data = json.loads(json.dumps(SAMPLE_PROFILE))
    del data["기본_성향"]
    raw = json.dumps(data, ensure_ascii=False)
    with pytest.raises(ValidationError):
        Profile.model_validate_json(raw)
