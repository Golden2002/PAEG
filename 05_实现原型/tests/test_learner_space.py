"""Counterfactuals for ownership of the next step. No inference of retention."""
from types import SimpleNamespace

import pytest

from services.cognition import adapt
from services.dialogue_strategy import reserve_work, reveals_work
from services.evidence_review import Scope
from services.formative import Decision
from services.tutorial_response import respond
from services.understanding import Finding
from test_tutorial_response import Replies


def test_repeated_invitation_is_not_an_assessment():
    last = [{"role": "assistant", "content": "你想先比较哪两个量？", "move": "normal"}]
    d, state = adapt("我懂了", "feedback", Decision("assent", "probe", "normal"),
                     Finding("assent", "self_report"), last)
    assert d.move == "wait" and state.phase == "reported"
    assert state.warrant == "unknown"


@pytest.mark.parametrize("prior,answer", [
    ("normal", "我的计算是 15×6=90。"),
    ("probe", "我先求了两段的总长度。"),
    ("bridge", "我用的是整段路程。")
])
def test_inspect_before_asking_the_same_question_again(prior, answer):
    d, state = adapt(answer, "feedback", Decision("attempt", "probe", prior),
                     Finding("attempt", "attempt", "quoted", True))
    assert d.move == "normal" and state.strategy == "verify"
    assert state.outcome == state.warrant == "unknown"


def test_assisted_application_keeps_local_judgment_but_not_independent_credit():
    for valid in (True, False):
        f = Finding("transfer", "transfer_candidate" if valid else "conflict", "quoted", True,
                    outcome="correct", warrant="correct" if valid else "incorrect",
                    origin="assisted", anchor="note", note_index=0)
        d, state = adapt("我是按提示判断的。", "feedback", Decision("transfer", "normal"), f,
                         notes=("早先的推理",), route="recall")
        assert state.outcome == "correct" and state.origin == "assisted"
        assert state.strategy == ("supported" if valid else "separate")
        assert state.phase != "transfer_candidate" and d.reflection == "none"


def test_presentation_and_ownership_are_independent():
    preference = "我喜欢先画草图，自己完成计算。"
    assert reserve_work("请看图，我的判断合理吗？", "feedback", "normal", "sketch", preference)
    assert not reserve_work("请看图，直接给出结果。", "feedback", "normal", "sketch", preference)
    assert not reserve_work("他问我“给我一个提示”，怎么答？", "explain", "normal", "")
    assert not reserve_work("上次给出的条件是什么？", "feedback", "normal", "hint")
    assert reserve_work("不要直接给出答案。", "feedback", "normal", "")
    assert not reserve_work("别只给我提示，请完整解答。", "explain", "normal", "hint")


@pytest.mark.parametrize("disclosure", [
    "两段合计是 45 米。", "请先算 15＋30。", r"\(15 \times 2=30\)。", "两段相加，得到45米。"
])
def test_derived_values_and_unsolicited_calculations_are_not_hints(disclosure):
    assert reveals_work("第一段15米，第二段30米。给我一点思路。", disclosure)


def test_only_student_work_can_be_verified_as_supplied():
    old = "我列的是15+30=45。"
    for speaker in ("学生发言", "教师答复"):
        scope = Scope("核对一下。", (dict(role=speaker, text=old),), "第二段是30米。", ())
        assert reveals_work(scope.current, "15+30=45，这一步正确。", scope) == (speaker == "教师答复")
        assert not reveals_work(scope.current, "第二段是30米。", scope)


def test_leaking_draft_is_not_a_verified_fallback(monkeypatch):
    from services import evidence_review
    seen = []
    monkeypatch.setattr(evidence_review, "review", lambda model, scope, draft:
                        (seen.append(draft) or "none", ""))
    q = "第一段15米，第二段30米。给我一个提示。"
    p = SimpleNamespace(system="课堂", user="{}", trace={"layers":[]}, evidence_scope=Scope(q, (), "", ()))
    safe = "请先在图中标明两段路程的起点和终点。"
    model = Replies("合计是45米。", safe)
    assert respond(model, p, q) == safe
    assert seen == [safe] and len(model.calls) == 2


def test_full_solution_is_available_on_request():
    p = SimpleNamespace(system="课堂", user="{}", trace={"layers":[]})
    q = "第一段15米，第二段30米。请直接给出结果。"
    full = "合计是45米。"
    assert respond(Replies(full), p, q) == full


def test_semantic_disclosure_is_checked_independently_and_not_treated_as_style():
    import json
    q = "我想自己判断哪件物品更密实，给我一点提示。"
    p = SimpleNamespace(system="课堂", user="{}", trace={"layers":[]}, evidence_scope=Scope(q, (), "", ()))
    leak = "既然甲更密实，你能解释原因吗？"
    hint = "请先检查两件物品的体积是否相同。"
    model = Replies(leak, json.dumps(dict(issue="disclosure", quote="甲更密实")),
                    hint, json.dumps(dict(issue="none", quote="")))
    assert respond(model, p, q) == hint
    assert len(model.calls) == 4 and p.trace["evidence_review"]["revision"] == "disclosure"
    assert "disclosure" in model.calls[1]["system"]
    assert not p.evidence_scope.reserve_work  # no sticky authority on the next turn


def test_review_cannot_invent_a_reservation():
    from services.evidence_review import _parse
    with pytest.raises(ValueError):
        _parse('{"issue":"disclosure","quote":"甲更密实"}', "甲更密实。")


def test_learner_owned_language_revision_is_reviewed_even_with_a_short_source():
    from services.dialogue_strategy import select
    learner = SimpleNamespace(self_description="我希望每次只改一个问题，自己重说。")
    for q, protected in [("Je vais. 哪里不自然？", True), ("请给我完整句子。", False)]:
        scaffold = select(learner, "french", "language", q, {})
        assert reserve_work(q, "language", "normal", scaffold) == protected


def test_only_indicate_where_to_check():
    assert reserve_work("我认为已经考虑了所有情况。请只提醒我需要检查的地方。", "feedback", "normal", None)
