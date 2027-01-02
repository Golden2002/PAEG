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


def test_check_submission_after_revision_overrides_default_hint_and_reaches_reviewer(monkeypatch):
    from services import prompt_layers as layers
    from services.cognition import check_submission
    q = "我重算后得到每包12克。因为所有包都一样重，直接用总质量除以包数。"
    f = Finding("revision", "reasoned", "quoted", True, outcome="correct",
                warrant="correct", origin="assisted")
    d, state = adapt(q, "feedback", Decision("revision", "normal"), f)
    assert d.move == "release" and state.strategy == "revision"
    assert check_submission(q, "feedback", state)
    assert not check_submission(q + "请再举一个例子。", "feedback", state)
    ctx = layers.Context(student=q, intent="feedback", feedback={"move":"probe"})
    monkeypatch.setattr(layers, "context", lambda: ctx)
    learner = SimpleNamespace(_live_classroom=True, _finding=f, _decision=d, _cognition=state,
                              _outcome_review=SimpleNamespace(guide=lambda:""),
                              self_description="我平时只想要一个提示。")
    p = layers.compose("presenter", learner=learner, subject="math", concept=q,
                       model=None, base="教学", reinforce=True)
    assert p.trace["close_feedback"] and p.evidence_scope.close_feedback
    assert not p.trace.get("reserve_work") and not p.trace.get("scaffold")
    assert "补一个不同角度" not in p.system
    assert not Scope.selected({}, [], []).close_feedback


def test_learner_can_request_verification_and_keep_the_edit():
    from services.dialogue_strategy import select, self_revision
    q = "Je finis. 我的用词和理由对吗？请让我自己修改。"
    assert self_revision(q)
    assert select(None, "french", "feedback", q, {}) == "one_change"
    assert reserve_work(q, "feedback", "normal", None)
    assert not self_revision("我自己修改了句子，请你给出完整改写。")
    assert not self_revision("别让我自己修改。")
    assert not self_revision("学生说“请让我自己修改”，这是什么意思？")
    assert not self_revision(q + "现在请你直接给出答案。")


def test_concrete_quantities_should_be_read_before_repeating_a_probe():
    q = "我重新列了一遍，前一段走了120米，后一段走了90米，一共210米。"
    d, state = adapt(q, "feedback", Decision("attempt", "probe"),
                     Finding("attempt", "attempt", "quoted", True))
    assert d.move == "normal" and state.strategy == "verify"
    assert state.outcome == "unknown"


def test_repetition_rejected_as_misattribution_without_marking_understanding():
    from services.evidence_review import review
    import json
    draft = "你能告诉我你是怎样得到这个比值的吗？"
    scope = Scope.selected({"student_request":"我用总价除以份数得到单价。"}, [], [], close_feedback=True)
    m = Replies(json.dumps(dict(issue="attribution", quote=draft)))
    assert review(m, scope, draft) == ("attribution", draft)
    assert "已提交" in m.calls[0]["system"] or "已经提交" in m.calls[0]["system"]


def test_negative_instruction_cannot_be_reinterpreted_as_direct_request():
    from services.response_scope import withholds_condition
    q = "正方形的面积为121。先核对我的想法，别把缺少的条件直接告诉我。"
    assert withholds_condition(q) and reserve_work(q,"feedback","normal",None)
    assert reveals_work(q,"先看看边长能不能取到11。")
    assert reveals_work(q,"检查边长是否为１１。")
    assert not reveals_work(q,"请检查你所用的条件是否足以确定边长。")
    assert not withholds_condition(q+"现在请直接给出完整方法。")
    assert not withholds_condition("他说“别把方法告诉我”。请你完整讲解。")
    assert not withholds_condition("不要只给关键条件，请详细说明理由。")


def test_hints_can_request_a_counterexample_but_cannot_supply_it(monkeypatch):
    from services import evidence_review
    q = "我认为所有四的倍数也是八的倍数。只提示我需要检查什么，不要直接告诉我反例的关键数值。"
    p = SimpleNamespace(system="课堂", user="{}", trace={"layers":[]}, evidence_scope=Scope(q, (), "", ()))
    accepted = []
    monkeypatch.setattr(evidence_review, "review", lambda model, scope, draft: (accepted.append(draft) or "none",""))
    safe = "你可以自己选几个满足前提的数，检验它们是否一定满足结论。"
    assert respond(Replies("想想12是否满足结论。", safe), p, q) == safe
    assert accepted == [safe]


def test_limited_feedback_reuses_evidence_without_a_full_demonstration(monkeypatch):
    from services import evidence_review
    q = "我觉得这个推论成立，因为只剩下这一种情况。请判断结论和理由，判断条件留给我自己找，暂时不用提示。"
    scope = Scope(q, (), "", ())
    p = SimpleNamespace(system="完整讲解每个步骤",user="{}",trace={"layers":[]},evidence_scope=scope)
    accepted = []
    monkeypatch.setattr(evidence_review, "review", lambda model, scope, draft:
                        (accepted.append(scope) or "none", ""))
    model = Replies("结论成立，给出的理由还不充分。")
    assert respond(model,p,q) == "结论成立，给出的理由还不充分。"
    assert accepted[0].reserve_work and accepted[0].current == q
    assert "完整讲解每个步骤" not in model.calls[0]["system"]
    assert "反例" in model.calls[0]["system"]


def test_no_inheritance_of_limited_feedback():
    from services.response_scope import feedback_goal
    q = "我因为这个条件得出结论。请判断理由对不对，我要自己找判断条件。"
    assert feedback_goal(q)
    assert not feedback_goal(q+"现在请你给出完整讲解。")
    assert not feedback_goal("老师说“"+q+"”这句话是什么意思？")
    assert not feedback_goal("这个依据我已经讲过。请解释我的理由为什么错。")
