"""Tests of the privacy boundary and the local teaching strategy control loop."""
from types import SimpleNamespace

import pytest

from services.outcome_policy import DAY, HORIZON, MIN_GAP, Review, review

BASE = 1800000000


def finding(**overrides):
    values = dict(origin="independent", anchor="note", note_index=0,
                  phase="transfer_candidate", outcome="correct", warrant="correct")
    return SimpleNamespace(**{**values, **overrides})


def note(**overrides):
    return {**dict(lesson="previous_private_id", at=BASE, move="probe", feedback="none"),
            **overrides}


def observe(*, state=None, notes=None, gap=MIN_GAP, lesson="next", route="recall"):
    return review(state or finding(), [note()] if notes is None else notes,
                  lesson=lesson, route=route, now=BASE + gap)


@pytest.mark.parametrize("change", [
    dict(origin="assisted"), dict(origin="echo"), dict(origin="unknown"),
    dict(anchor="learner"), dict(anchor="teacher"), dict(anchor="none"),
    dict(note_index=-1), dict(note_index=1), dict(note_index=False),
    dict(phase="reported"), dict(phase="revision"), dict(phase="reasoned"),
    dict(phase="reproduction"), dict(phase="conflict", warrant="unknown"),
    dict(phase="right_wrong_reason", outcome="unknown", warrant="incorrect"),
    dict(phase="conflict"), dict(warrant="unknown"), dict(outcome="incorrect"),
])
def test_only_located_independent_transfer_can_trigger_feedback(change):
    assert observe(state=finding(**change)) == Review()


@pytest.mark.parametrize("params", [
    dict(route="fresh"), dict(route="resume"), dict(route="follow"),
    dict(lesson="previous_private_id"), dict(lesson=""), dict(lesson="sensitive data"),
    dict(notes=[]), dict(notes=[None]), dict(notes=[{}]), dict(notes=[note()] * 4),
    dict(notes=[note(move="wait")]), dict(notes=[note(move="clarify")]),
    dict(notes=[note(feedback="approve")]), dict(notes=[note(at=BASE * 1000)]),
    dict(notes=[note(at=True)]), dict(notes=[note(at=float("nan"))]),
    dict(notes=[note(), note(at=BASE - 1)]), dict(notes=[note(lesson="")]),
    dict(gap=-1), dict(gap=MIN_GAP-1), dict(gap=float("inf")),
])
def test_missing_or_untrusted_memory_reverts_to_baseline(params):
    result = observe(**params)
    assert result == Review()
    assert result.record("normal") == "none" and not result.guide()


def test_observation_is_not_an_automatic_policy_or_grade():
    first = observe()
    assert first.public() == dict(status="observing", window="brief",
                                  evidence="observed", prior_move="probe")
    assert first.record("wait") == "none"
    assert first.record("release") == "observed"
    assert not first.guide()
    assert observe(gap=DAY).status == "observing"
    assert observe(gap=DAY-1, notes=[note(feedback="observed")]).status == "observing"


def test_rediscovery_then_contradiction_withdraws_advice():
    first = observe()
    second = note(at=BASE + MIN_GAP, lesson="next", move="release",
                  feedback=first.record("release"))
    corroborated = observe(state=finding(note_index=1), notes=[note(), second],
                           gap=DAY + MIN_GAP, lesson="third")
    assert corroborated.status == "taper"
    assert "独立思考" in corroborated.guide()
    # The response provided the right result but its justification failed.
    third = note(at=BASE + DAY + MIN_GAP, lesson="third", move="release",
                 feedback=corroborated.record("release"))
    reversed_ = observe(state=finding(note_index=2, phase="right_wrong_reason", warrant="incorrect"),
                        notes=[note(), second, third], gap=DAY + 2*MIN_GAP, lesson="fourth")
    assert reversed_.status == "rolled_back"
    assert "减少帮助" in reversed_.guide()
    assert reversed_.record("bridge") == "counter"
    # A new success after a contradiction must rebuild support for tapering.
    assert observe(gap=DAY, notes=[note(feedback="counter")]).status == "observing"


@pytest.mark.parametrize("prior,advice", [("bridge", "换一种"), ("probe", "避免连续"),
                                         ("normal", "铺垫"), ("release", "暂缓")])
def test_new_counterevidence_changes_next_step_instead_of_blame(prior, advice):
    reset = observe(state=finding(phase="conflict", outcome="incorrect"),
                    notes=[note(move=prior)])
    assert reset.status == "rolled_back"
    assert advice in reset.guide()
    assert "previous_private_id" not in str(reset.public()) + reset.guide()


def test_citation_does_not_hide_more_recent_help_or_superseding_attempt():
    original = note(feedback="observed", move="bridge")
    assert observe(notes=[original, note(at=BASE+DAY)], gap=DAY+1) == Review()
    assert observe(notes=[original, note(at=BASE+1, lesson="next")], gap=DAY) == Review()
    changed = observe(notes=[original, note(at=BASE+1, feedback="counter")], gap=2*DAY)
    assert changed.status == "observing"
    assert changed.prior_move == "bridge"


def test_expired_advice_is_removed_even_within_the_memory_lifetime():
    assert observe(gap=HORIZON-1, notes=[note(feedback="observed")]).status == "taper"
    old = observe(gap=HORIZON, notes=[note(feedback="observed")])
    assert old.status == "expired" and old.record("normal") == "none"
    assert not old.guide()


@pytest.mark.parametrize("basis,status", [("correct", "observing"), ("incorrect", "rolled_back")])
def test_assessor_to_control_loop_does_not_promote_a_true_claim_alone(basis, status):
    """The same correct result can warrant opposite feedback on teaching."""
    import json
    from services import cognition, understanding

    old = "旧任务是判断地砖是否为正方形。"
    reason = "它是四边相等的矩形" if basis == "correct" else "它是长方形"
    current = f"这次换成长和宽均为六厘米的矩形卡纸，因为{reason}，所以我认为卡纸是正方形。"
    response = dict(kind="transfer", evidence="s3", basis="s2", change="s1",
                    earlier="地砖是否为正方形", outcome="correct", warrant=basis,
                    origin="independent", check="consistent" if basis == "correct" else "conflict")
    model = SimpleNamespace(chat=lambda **kw: json.dumps(response))
    initial, result = understanding.assess(model, current, "feedback", {}, (), [old], "math", "")
    _, state = cognition.adapt(current, "feedback", initial, result, notes=[old], route="recall")
    assert observe(state=state).status == status
