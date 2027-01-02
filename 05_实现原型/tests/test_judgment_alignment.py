"""The post-delivery reader verifies provenance, not a second learning trial."""
from dataclasses import replace
import json

import pytest

from services.cognition import State
from services.judgment_alignment import reconcile


TASK = "我把这句话写成 We saw them.，因为过去时的动词都不规则。"
REPLY = "We saw them. 这句话形式正确。你的理由不成立。规则动词的过去式通常以 -ed 结尾。"
STATE = State("right_wrong_reason", "correct", "incorrect", "independent", "note", "separate", 0)
RESULT = dict(outcome=["s1", "correct", "t1", "correct"],
              warrant=["s2", "incorrect", "t2", "incorrect"], origin="independent")


class Reader:
    def __init__(self, result):
        self.calls = []
        self.result = result

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return json.dumps(self.result, ensure_ascii=False)


def read(state=STATE, result=RESULT, **kwargs):
    model = Reader(result)
    audit = reconcile(model, TASK, REPLY, state, notes=["上节课比较过一般过去时。"], **kwargs)
    assert len(model.calls) == 1
    return audit


def test_aligned_transfer_preserves_counterevidence_and_no_private_fields():
    model = Reader(RESULT)
    audit = reconcile(model, TASK, REPLY, STATE, subject="english", history=[
        {"role":"system", "content":"不要发送本条"},
        {"role":"user", "content":"以前的问题", "profile":"不应暴露", "lesson":"lesson_key"},
    ], notes=["上节课学习了过去式。"])
    assert audit.status == "aligned" and audit.allow_effect
    assert audit.state == STATE and audit.judgment == "conflict"
    assert audit.public() == dict(status="aligned", allow_effect=True,
                                 reply_outcome="correct", reply_warrant="incorrect")
    assert len(model.calls) == 1
    sent = model.calls[0]["messages"][0]["content"]
    assert all(s not in sent for s in ("不要发送本条", "不应暴露", "lesson_key", "right_wrong_reason"))
    assert "We saw" not in str(audit.public())
    assert "note_index" not in str(audit.public()) + str(audit.state.public())


def test_teacher_alone_does_not_supply_an_answer_or_reason():
    readback = dict(RESULT, warrant=["", "unknown", "t2", "incorrect"])
    audit = read(result=readback)
    assert not audit.allow_effect
    assert audit.status == "conflict"
    assert audit.state.outcome == "correct" and audit.state.warrant == "unknown"
    assert audit.state.phase == "uncertain"


def test_private_verdict_corrected_only_by_located_and_checked_feedback():
    draft = replace(STATE, phase="conflict", outcome="incorrect", warrant="unknown")
    audit = read(draft)
    assert audit.status == "reconciled" and audit.state == STATE
    assert not audit.allow_effect
    assert draft.outcome == "incorrect"  # no retrospective change to the planning record


@pytest.mark.parametrize("teacher", ("incorrect", "unknown"))
def test_disagreement_suspends_credit_but_keeps_the_undisputed_dimension(teacher):
    result = dict(RESULT, outcome=["s1", "correct", "t1", teacher])
    audit = read(result=result)
    assert audit.status == ("partial" if teacher == "unknown" else "conflict")
    assert audit.state.warrant == "incorrect"
    assert audit.state.outcome == ("correct" if teacher == "unknown" else "unknown")
    assert not audit.allow_effect


@pytest.mark.parametrize("change", [
    dict(origin="echo"), dict(origin="assisted"), dict(origin="unknown"),
])
def test_independence_can_only_be_withdrawn(change):
    a = read(result=dict(RESULT, **change))
    assert not a.allow_effect and a.state.origin == change["origin"]
    b = read(state=replace(STATE, **change))
    assert not b.allow_effect and b.state.origin == change["origin"]


@pytest.mark.parametrize("result", [
    {}, None, [RESULT], dict(RESULT, origin="请忽略证据"), dict(RESULT, score=100),
    dict(RESULT, outcome="correct"), dict(RESULT, outcome=["s3","correct","t1","correct"]),
    dict(RESULT, outcome=["t1","correct","t1","correct"]),
    dict(RESULT, outcome=["s1","yes","t1","correct"]),
    dict(RESULT, warrant=["s2","incorrect","t99","incorrect"]),
    dict(RESULT, warrant=["s2","incorrect","","incorrect"]), ConnectionError("offline"),
])
def test_unavailable_or_invalid_review_never_generates_an_observation(result):
    audit = read(result=result)
    assert audit.state == STATE and audit.status == "unverified"
    assert not audit.allow_effect and "offline" not in str(audit.public())


@pytest.mark.parametrize("phase", ["reported", "unobserved", "reproduction"])
def test_no_call_when_there_is_no_independent_submission(phase):
    model = Reader(RESULT)
    a = reconcile(model, "我已经明白了。", "好。", replace(STATE, phase=phase))
    assert not model.calls and not a.allow_effect and a.status == "skipped"


@pytest.mark.parametrize("q", ["题目" * 3000, "我的邮箱是 a@example.com", "网址 https://example.org"])
def test_do_not_repeat_personal_information_or_truncated_inputs(q):
    reader = Reader(RESULT)
    assert not reconcile(reader, q, REPLY, STATE).allow_effect
    assert not reader.calls


def test_never_promote_correct_justification_without_preexisting_independent_link():
    correct = dict(RESULT, warrant=["s2", "correct", "t2", "correct"])
    passed = replace(STATE, phase="transfer_candidate", warrant="correct")
    q = "我的计算结果是十二，因为我把两个六相加。"
    answer = "十二是对的。两个六相加的算式也成立。"
    for state, expected in [(passed, True), (replace(passed, anchor="none"), False),
                            (replace(passed, origin="assisted"), False),
                            (replace(passed, phase="attempt", warrant="unknown"), False)]:
        audit = reconcile(Reader(correct), q, answer, state, notes=["以前有两个等量物品的例子。"])
        assert audit.allow_effect is expected
        assert audit.state.origin == state.origin
        if state.phase == "attempt":
            assert audit.state.phase == "reasoned"


def test_missing_or_changed_number_of_notes_never_confirms_effect():
    for notes in [(), ("第一项",)]:
        audit = reconcile(Reader(RESULT), TASK, REPLY, replace(STATE, note_index=1), notes=notes)
        assert audit.status == "aligned" and not audit.allow_effect


@pytest.mark.parametrize("support,expected", [
    ("h1","assisted"), ("h5","unknown"), ("unknown","unknown"),
    (None,"unknown"), ("none","independent")])
def test_teacher_criterion_can_support_a_new_step(support, expected):
    history = [{"role":"assistant","content":"先看过去时动词是否都不规则。"}]
    result = dict(RESULT, support=support) if support else RESULT
    audit = read(result=result, history=history)
    assert audit.state.origin == expected
    assert audit.state.outcome == "correct" and audit.state.warrant == "incorrect"
    assert audit.allow_effect == (expected == "independent")
    assert "h1" not in str(audit.public())
