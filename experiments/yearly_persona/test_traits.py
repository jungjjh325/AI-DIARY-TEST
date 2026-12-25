"""일기로 인격 후보를 좁히는 규칙(traits.py). AI와 DB 없이 돈다."""
import json
from datetime import date, timedelta

import pytest

from app.adapters.llm.fake import FakeLLM
from traits import Rules, TraitSet, group_by_year, read_diary, settle, settle_due

DIARY = "오늘도 헬스 갔다 옴ㅋㅋ 민지랑 떡볶이 먹었다. 너무 좋았음."


def reply(support=(), against=(), new=()):
    return json.dumps({
        "지지": [{"id": i, "문장": s} for i, s in support],
        "반대": [{"id": i, "문장": s} for i, s in against],
        "새_후보": [{"분류": c, "내용": t, "문장": s} for c, t, s in new],
    }, ensure_ascii=False)


def feed(traits, date, raw, content=DIARY):
    return read_diary(traits, date, content, FakeLLM([raw]))


def one_trait(**rules):
    traits = TraitSet(Rules(**rules))
    feed(traits, "2026-01-01", reply(new=[("말투", "ㅋㅋ를 자주 쓴다", "오늘도 헬스 갔다 옴ㅋㅋ")]))
    return traits, traits.items[0]


def test_new_candidate_needs_a_sentence_from_the_diary():
    traits, item = one_trait()
    assert (item.support, item.against, item.status) == (1, 0, "candidate")
    feed(traits, "2026-01-02", reply(new=[("성향", "여행을 좋아한다", "제주도에 다녀왔다"), ("성향", "빈 근거", " ")]))
    assert len(traits.items) == 1


def test_votes_with_unknown_id_or_fake_sentence_are_ignored():
    traits, item = one_trait()
    feed(traits, "2026-01-02", reply(support=[("t999", "너무 좋았음"), (item.id, "일기에 없는 문장")]))
    assert (item.support, item.against) == (1, 0)
    # 아직 없는 id로 보낸 표가 같은 일기에서 새로 생긴 후보에 붙으면 안 된다
    feed(traits, "2026-01-03", reply(against=[("t2", "너무 좋았음")],
                                     new=[("성향", "떡볶이를 좋아한다", "민지랑 떡볶이 먹었다")]))
    assert (traits.items[1].support, traits.items[1].against) == (1, 0)


def test_one_diary_gives_one_vote_and_is_counted_once():
    traits, item = one_trait()
    raw = reply(support=[(item.id, "너무 좋았음"), (item.id, "민지랑 떡볶이 먹었다")])
    assert feed(traits, "2026-01-02", raw) is True
    assert item.support == 2
    assert feed(traits, "2026-01-02", raw) is False
    assert item.support == 2


def test_support_and_against_in_the_same_diary_cancel_out():
    traits, item = one_trait()
    feed(traits, "2026-01-02", reply(support=[(item.id, "너무 좋았음")], against=[(item.id, "너무 좋았음")]))
    assert (item.support, item.against) == (1, 0)


def test_repeated_support_fixes_and_later_objections_release_it():
    traits, item = one_trait(fix_min=3, fix_ratio=0.8, drop_against=3)
    for day in (2, 3):
        feed(traits, f"2026-01-0{day}", reply(support=[(item.id, "너무 좋았음")]))
    assert item.status == "fixed"
    feed(traits, "2026-01-04", reply(against=[(item.id, "너무 좋았음")]))
    assert item.status == "candidate"  # 3/4 = 0.75
    for day in (5, 6, 7):
        feed(traits, f"2026-01-0{day}", reply(against=[(item.id, "너무 좋았음")]))
    assert item.status == "dropped"


def test_candidate_not_seen_again_is_dropped_but_fixed_one_stays():
    traits, item = one_trait(fix_min=2, stale_after=3)
    feed(traits, "2026-01-02", reply(support=[(item.id, "너무 좋았음")],
                                     new=[("성향", "떡볶이를 좋아한다", "민지랑 떡볶이 먹었다")]))
    once = traits.items[1]
    for day in (3, 4):
        feed(traits, f"2026-01-0{day}", reply())
    assert once.status == "candidate"
    feed(traits, "2026-01-05", reply())
    assert (item.status, once.status) == ("fixed", "dropped")


def test_same_text_again_is_support_not_a_new_candidate():
    traits, item = one_trait()
    feed(traits, "2026-01-02", reply(new=[("말투", "ㅋㅋ를  자주 쓴다 ", "오늘도 헬스 갔다 옴ㅋㅋ")]))
    assert len(traits.items) == 1 and item.support == 2


def test_there_is_no_limit_on_the_number_of_candidates():
    traits = TraitSet()
    feed(traits, "2026-01-01", reply(new=[("성향", f"특징 {n}", "너무 좋았음") for n in range(40)]))
    assert traits.count("candidate") == 40


def test_bad_answers_are_retried_and_then_leave_everything_unchanged():
    traits, item = one_trait()
    llm = FakeLLM(["JSON이 아님", reply(support=[(item.id, "너무 좋았음")])])
    assert read_diary(traits, "2026-01-02", DIARY, llm) is True
    assert len(llm.calls) == 2 and item.support == 2
    with pytest.raises(ValueError) as err:
        read_diary(traits, "2026-01-03", DIARY, FakeLLM(["{}x"]))
    assert "헬스" not in str(err.value)
    assert item.support == 2 and "2026-01-03" not in traits.dates


def test_only_living_candidates_are_shown_to_the_ai():
    traits, item = one_trait(stale_after=1)
    llm = FakeLLM([reply()])
    read_diary(traits, "2026-01-02", DIARY, llm)
    assert item.id in llm.calls[0]["messages"][0]["content"]
    assert item.status == "dropped"
    read_diary(traits, "2026-01-03", DIARY, llm)
    assert "ㅋㅋ를 자주 쓴다" not in llm.calls[1]["messages"][0]["content"]


def test_diaries_are_grouped_by_their_own_year():
    diaries = [{"date": d, "content": DIARY} for d in ("2026-01-02", "2025-12-31", "2026-01-01")]
    grouped = group_by_year(diaries)
    assert {y: [d["date"] for d in ds] for y, ds in grouped.items()} == {
        2025: ["2025-12-31"], 2026: ["2026-01-01", "2026-01-02"]}
    with pytest.raises(ValueError):
        group_by_year([*diaries, diaries[0]])


# ----- settle: 묶고 다시 세기 -----

def quotes(*dates, sentence="너무 좋았음"):
    return [{"날짜": d, "문장": sentence} for d in dates]


def merged(*groups):
    return json.dumps({"묶음": [{"내용": text, "ids": ids} for text, ids in groups]}, ensure_ascii=False)


def counted(**results):
    return json.dumps({"결과": [{"id": i, "지지": pro, "반대": con} for i, (pro, con) in results.items()]},
                      ensure_ascii=False)


def year_of_diaries(days=10, names=("시집을 읽는다", "소설을 읽는다", "떡볶이를 좋아한다")):
    diaries = [{"date": (date(2026, 1, 1) + timedelta(n)).isoformat(), "content": DIARY} for n in range(days)]
    traits = TraitSet(Rules(stale_after=5))
    first = reply(new=[("성향", name, "너무 좋았음") for name in names])
    for n, d in enumerate(diaries):
        read_diary(traits, d["date"], d["content"], FakeLLM([first if n == 0 else reply()]))
    return traits, diaries, [d["date"] for d in diaries]


def test_settle_merges_split_candidates_and_counts_again():
    traits, diaries, days = year_of_diaries()
    assert traits.count("dropped") == 3  # 흩어져서 모두 탈락해 있던 후보도 되살린다
    llm = FakeLLM([merged(("책 읽기를 좋아한다", ["t1", "t2", "t2", "t99"])),
                   counted(p1=(quotes(*days[:4]), []), p2=(quotes(*days[:2]), []))])
    book, snack = settle(traits, diaries, llm)
    assert (book.text, book.support, book.status) == ("책 읽기를 좋아한다", 4, "fixed")
    assert (snack.text, snack.support, snack.status) == ("떡볶이를 좋아한다", 2, "candidate")
    assert traits.count("dropped") == 3 and len(traits.items) == 3


def test_settle_ignores_evidence_that_is_not_in_that_diary():
    traits, diaries, days = year_of_diaries()
    pro = [*quotes(*days[:2]), *quotes(days[0]), *quotes(days[2], sentence="지어낸 문장"), *quotes("2025-01-01")]
    first = settle(traits, [*diaries, {"date": "2025-01-01", "content": DIARY}],
                   FakeLLM([merged(), counted(p1=(pro, []))]))[0]
    assert first.support == 2


def test_settle_releases_a_trait_that_changed_during_the_year():
    traits, diaries, days = year_of_diaries()
    items = settle(traits, diaries, FakeLLM([merged(), counted(
        p1=(quotes(*days[:3]), quotes(*days[3:7])), p2=(quotes(*days[:4]), quotes(*days[3:5])))]))
    by_text = {t.text: t for t in items}
    assert by_text["시집을 읽는다"].status == "dropped"
    same_day = by_text["소설을 읽는다"]  # 넷째 날은 지지와 반대가 함께 있어 세지 않는다
    assert (same_day.support, same_day.against, same_day.status) == (3, 1, "candidate")


def test_more_diaries_need_more_support():
    for days, status in ((30, "fixed"), (31, "candidate")):
        traits, diaries, dates = year_of_diaries(days)
        assert settle(traits, diaries, FakeLLM([merged(), counted(p1=(quotes(*dates[:3]), []))]))[0].status == status


def test_many_traits_are_counted_in_several_requests():
    traits, diaries, days = year_of_diaries(names=[f"특징 {n}" for n in range(90)])
    llm = FakeLLM([merged(), *[counted(**{f"p{n}": (quotes(*days[:3]), []) for n in range(1, 91)})]])
    items = settle(traits, diaries, llm)
    assert len(llm.calls) == 4  # 묶기 1번 + 40개씩 3번
    assert len(items) == 90 and all(t.status == "fixed" for t in items)


def test_nothing_to_settle_does_not_call_the_ai():
    llm = FakeLLM(["{}"])
    assert settle(TraitSet(), [], llm) == [] and llm.calls == []


def test_persona_is_settled_at_30_and_then_every_5_diaries():
    assert [n for n in range(52) if settle_due(n)] == [30, 35, 40, 45, 50]
