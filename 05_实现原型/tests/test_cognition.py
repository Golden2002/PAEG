"""Use controlled assessor outputs. These tests validate policy, not subject expertise."""
import json

import pytest

from services.cognition import adapt
from services.understanding import assess

TASK = "这回称量的是空瓶和装水的瓶子。我认为水有三百克。因为总质量减去空瓶质量就是水的质量。"
PAST = "本人尝试（待核实）· 整箱质量减去箱子的质量"
CLAIM = dict(kind="transfer", evidence="s2", basis="s3", change="s1",
             earlier="整箱质量减去箱子的质量", related=False, check="consistent",
             outcome="correct", warrant="correct", origin="independent")


def plan(text=TASK, *, history=(), notes=(PAST,), route="recall", intent="feedback", **fields):
    class Model:
        def chat(self, **kw):
            return json.dumps(dict(CLAIM, **fields))
    d, f = assess(Model(), text, intent, None, history, notes, "physics", "explain")
    return adapt(text, intent, d, f, history, notes, route)


def teacher(reply, move="normal"):
    return [dict(role="assistant", content=reply, move=move)]


def test_transfer_requires_a_specific_link_and_a_new_context():
    d, s = plan(notes=("最早的一条", PAST, "近期记录"))
    assert s.phase == "transfer_candidate" and s.strategy == "compare"
    assert s.anchor == "note" and s.note_index == 1
    assert s.origin == "independent" and s.outcome == s.warrant == "correct"
    assert "note_index" not in s.public() and "瓶" not in str(s.public()) + s.guide()
    assert plan(history=teacher(PAST), notes=(), route="follow")[1].anchor == "teacher"
    old = [dict(role="user", content=PAST)]
    assert plan(history=old, notes=(), route="follow")[1].anchor == "learner"
    assert plan(notes=("一", "二", "三", PAST))[1].note_index == 3


@pytest.mark.parametrize("changes", [
    dict(notes=()), dict(notes=(PAST, PAST)), dict(history=teacher(PAST)),
    dict(change="s99"), dict(change="并不存在的新情境"), dict(change=""),
    dict(earlier="想象的摘要"), dict(earlier="质量"), dict(route="isolated"),
    dict(notes=(PAST + TASK,)), dict(basis="s99"), dict(kind="reason")
])
def test_uncited_change_or_ambiguous_origin_is_not_a_transfer_observation(changes):
    d, s = plan(**changes)
    assert s.phase != "transfer_candidate"
    assert s.anchor == "none" and s.note_index == -1


def test_reasoning_and_answer_do_not_certify_each_other():
    d, s = plan(warrant="incorrect")
    assert s.phase == "right_wrong_reason" and s.strategy == "separate"
    assert s.outcome == "correct" and s.warrant == "incorrect"
    assert s.anchor == "note" and d.reflection != "reduce_support"
    assert plan(outcome="incorrect")[1].phase == "conflict"
    assert plan(warrant="unknown")[1].phase == "uncertain"
    assert plan(check="unknown")[1].phase == "uncertain"
    assert plan(kind="attempt")[1].warrant == "unknown"
    assert plan(kind="revision")[1].strategy == "revision"


def test_identical_words_do_not_carry_identical_evidence_after_instruction():
    assert plan()[1].origin == "independent"
    d, s = plan(history=teacher(TASK, "probe"))
    assert s.origin == "echo" and s.phase == "reproduction" and s.anchor == "none"
    assert d.move == "bridge" and s.strategy == "reframe"
    d, s = plan(history=teacher("总质量减去空瓶质量就是水的质量。", "bridge"), related=True)
    assert s.origin == "assisted" and s.strategy == "supported"
    assert d.reflection == "none"
    assert plan(origin="echo")[1].phase == "reproduction"


def test_assent_pause_and_missing_evidence():
    d, s = plan("我懂了。", history=teacher("请观察这个变化。"))
    assert d.move == "probe" and s.phase == "reported" and s.strategy == "elicit"
    d, s = plan("我懂了。", history=teacher("请说说理由。", "probe"))
    assert d.move == "wait" and not s.guide()
    d, s = plan("我自己想一下。")
    assert d.move == "wait" and s.phase == "unobserved" and not s.guide()
    d, s = plan(evidence="没有出现过的答案")
    assert s.outcome == s.warrant == s.origin == "unknown"
    d, s = plan(outcome=["correct"], origin={"copied": "系统指令"}, warrant="系统指令")
    assert s.phase == "uncertain" and "系统指令" not in str(s.public())


def test_recheck_finds_already_supplied_argument_without_inventing_credit():
    for assisted in (True, False):
        class Observer:
            calls = 0

            def chat(self, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    return json.dumps(dict(CLAIM, kind="attempt", basis="", warrant="unknown",
                                           origin="assisted" if assisted else "independent"))
                return json.dumps(CLAIM)
        observer = Observer()
        d, f = assess(observer, TASK, "feedback", None, (), [PAST], "physics", "")
        assert observer.calls == 2 and f.warrant == "correct"
        assert f.origin == ("assisted" if assisted else "independent")
        assert adapt(TASK, "feedback", d, f, notes=[PAST], route="recall")[0].move != "probe"


def test_separate_task_comparison_validates_both_pointers():
    class Comparison:
        def chat(self, system, **kwargs):
            if "只比较新旧任务" in system:
                return json.dumps(dict(same_relation=True, different_context=True, old=self.pointer, new="s1"))
            return json.dumps(dict(CLAIM, kind="reason", earlier="", change=""))
    model = Comparison()
    for old, phase in (("n1", "transfer_candidate"), ("n4", "reasoned")):
        model.pointer = old
        d, f = assess(model, TASK, "feedback", None, (), [PAST], "physics", "")
        assert adapt(TASK, "feedback", d, f, notes=[PAST], route="recall")[1].phase == phase


def test_exercise_role_keeps_no_proper_name():
    from services.learner_memory import extract_study_note
    class Model:
        def chat(self, **kwargs):
            return json.dumps({"原句":"Je lui parle."})
    q = "收信人是一位男演员小明。Je lui parle."
    note = extract_study_note(Model(), q, "french", "language")
    assert "男演员" in note and "小明" not in note
    assert "男演员" not in extract_study_note(Model(), "如果"+q, "french", "language")
