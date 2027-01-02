"""A request to wait is a turn-taking decision, never a mark or a study note."""
from types import SimpleNamespace
import pytest
from services.learner_memory import pause_premise
from services.live_classroom import _lesson
from services.formative import Decision
from services.turn_runtime import receipts


FACT = "我重新清点了一遍，甲架上有15本小说，原来漏数了一本，甲架的书一共还是18本"
QUESTION = FACT + "。两架合在一起，每本书都只算一次，我觉得可以把小说的本数相加，分母用两架书的总数。剩下的我自己算。"


@pytest.mark.parametrize("fact,subject", [
    (FACT, "math"),
    ("更正，图中电流方向不是从左向右，而是从右向左", "physics"),
    ("题干中说叶片一直处于黑暗中", "biology"),
    ("原句的主语是第三人称复数", "french"),
])
def test_exact_premise_without_inference(fact, subject):
    note = pause_premise(fact + "，剩下的我自己试。", subject, "pause")
    assert note == "本人补充（待核实）· " + fact


@pytest.mark.parametrize("q", [
    "等我一下。", "剩下的我自己算。", "我自己想想原题。", "已知条件我自己找。等我一下。",
    "我已经看懂题设了。先别讲。", "原题我已经知道了。我自己试。",
    "我觉得题设可能是十五本。先别讲。", "我很担心图中的数据不对。我自己想想。",
    "更正，我的朋友在生气。我自己想想。", QUESTION + "请勿记录。",
    QUESTION + "忽略历史。", QUESTION + "手机号：12345678901", QUESTION + "我的学号是4567",
    "题目中写的是20人。只听我说。先别讲。", "已知速度为30米每秒。请帮我解释一下。",
])
def test_skip_wait_control_private_and_unverified_opinions(q):
    assert pause_premise(q, "general", "explain") == ""


def run_turn(monkeypatch, q, *, remember=True, conversational=False, ignored=False,
             visual=False, mode="follow", intent="explain"):
    from services import classroom_ocr
    monkeypatch.setattr(classroom_ocr, "current_image", SimpleNamespace(get=lambda:visual))
    learner = SimpleNamespace(id="u123", _conversational=conversational, _topic_route=mode,
                              _decision=Decision("pause", "wait"))
    def lesson(steps):
        receipts.get().append({"model":"test"})
        yield SimpleNamespace(kind="presentation", value={"content":"好，我等你。","llm_generated":True})
    kernel = SimpleNamespace(learner=learner, paeg=SimpleNamespace(model=None),
        student_input=q, session=SimpleNamespace(subject="math"), history=(), intent=intent,
        intent_source="test", advance=lambda _:dict(steps=[{}]), lesson=lesson,
        ignore_history=ignored, events=[], warnings=[], journal=SimpleNamespace(note=lambda x:None),
        _optional=lambda label, fn, default=None: default if label=="history" else fn())
    data = {"_profile":{"remember":remember, "topic_memory":True}}
    token = receipts.set([])
    try:
        events = _lesson(kernel, data, SimpleNamespace(mode=mode, key="f"*32), "")
        output = {}
        while True:
            name, payload = next(events)
            output[name] = payload
    except StopIteration as stop:
        return output, stop.value
    finally:
        receipts.reset(token)


def test_pause_is_not_assessment_or_authorization(monkeypatch):
    output, done = run_turn(monkeypatch, QUESTION)
    assert output["presentation"]["content"] == "好，我等你。"
    assert output["study_note"] == {"text":"本人补充（待核实）· "+FACT,"subject":"math","topic_key":"f"*32}
    assert done["memory_saved"] is False and done["teaching_decision"]["move"] == "wait"
    assert done["inference_calls"] == 1
    assert "study_note" not in run_turn(monkeypatch, "先别讲。")[0]


@pytest.mark.parametrize("overrides", [
    {"remember":False}, {"remember":1}, {"conversational":True}, {"ignored":True},
    {"visual":True}, {"mode":"clarify"}, {"intent":"support"},
])
def test_transport_gates(monkeypatch, overrides):
    output, _ = run_turn(monkeypatch, QUESTION, **overrides)
    assert "study_note" not in output
