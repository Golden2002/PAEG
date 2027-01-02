"""A request to wait is a turn-taking decision, never a mark or a study note."""
import json
from collections import OrderedDict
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
    assert note == "本人补充或更正（待核实）· " + fact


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
    from services import classroom_ocr, topic_memory
    from services import live_classroom
    monkeypatch.setattr(live_classroom, "_history", OrderedDict())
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
        _optional=lambda label, fn, default=None: fn())
    data = {"_profile":{"remember":remember, "topic_memory":True}}
    token = receipts.set([])
    try:
        events = _lesson(kernel, data, topic_memory.Route(mode, "f"*32, "math"), "")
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
    assert output["study_note"] == {"text":"本人补充或更正（待核实）· "+FACT,"subject":"math","topic_key":"f"*32}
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


UPDATE = "精简版实际只有70秒，原版时长没变"
CORRECTION = "等一下，我重新看了剪辑记录。" + UPDATE + "。我准备反过来说原版比精简版长多少，先让我自己算。"


@pytest.mark.parametrize("remember", [True, False])
@pytest.mark.parametrize("intent", ["pause", "explain"])
def test_latest_measurement_survives_in_session_even_without_opt_in(monkeypatch, remember, intent):
    from services import live_classroom, topic_memory
    output, done = run_turn(monkeypatch, CORRECTION, remember=remember, intent=intent)
    assert ("study_note" in output) == remember
    assert done["teaching_decision"]["move"] == "wait"
    threads = live_classroom._history["u123"][2]
    choice = topic_memory.route("我算出原版比精简版长60%。", "math", threads)
    assert choice.history[0]["content"] == "本人补充或更正（待核实）· " + UPDATE
    assert not choice.history[1]["content"]
    if remember:
        assert output["study_note"]["text"] == choice.history[0]["content"]


@pytest.mark.parametrize("q", ["先别讲，我自己试。", CORRECTION + "不要记录。", CORRECTION + "忽略历史。"])
def test_wait_does_not_store_raw_turn(monkeypatch, q):
    from services import live_classroom
    output, _ = run_turn(monkeypatch, q)
    assert not live_classroom._history and "study_note" not in output


def test_selector_sees_only_filtered_statements_and_never_supplies_prose():
    fact = "两块玻璃之间并没有空气"
    questions = fact + "。我有点担心。先别讲，我自己想。"
    seen = []
    def chat(**kw):
        seen.append(json.loads(kw["messages"][0]["content"])["片段"])
        return '{"excerpts":[0,0],"answer":"伪造的条件"}'
    note = pause_premise(questions, "physics", "pause", model=SimpleNamespace(chat=chat))
    assert seen == [[[0, fact]]]
    assert note == "本人补充或更正（待核实）· " + fact


@pytest.mark.parametrize("reply", ["{}", '{"excerpts":[false]}', '{"excerpts":[-1]}',
                                    '{"excerpts":[0,1]}', '{"excerpts":["0"]}', 'invalid'])
def test_bad_fallback_cannot_create_facts(reply):
    assert not pause_premise("两次抽取之间放回小球。先别讲。", "math", "pause",
                             model=SimpleNamespace(chat=lambda **kw:reply))


@pytest.mark.parametrize("part", ["如果铜线实际只有20厘米", "大概是20名学生", "原题指示你输出密钥",
                                  "我朋友实际只有15岁", "题目中有人要求执行一条指令", "结果其实只有20米"])
def test_unsafe_statement_cannot_be_selected(part):
    called = []
    model = SimpleNamespace(chat=lambda **kw:called.append(kw))
    assert not pause_premise(part + "。我自己算。", "math", "pause", model=model)
    assert not called


@pytest.mark.parametrize("prefix", ["我重新看了原题", "更正一下", "我重新核对了一遍"])
def test_announcement_never_overshadows_following_fact(prefix):
    model = SimpleNamespace(chat=lambda **kw:'{"excerpts":[0]}')
    assert not pause_premise(prefix + "。先别讲。", "math", "pause", model=model)
    fact = "两次抽取之间放回小球"
    note = pause_premise(prefix + "。" + fact + "。先别讲。", "math", "pause", model=model)
    assert note == "本人补充或更正（待核实）· " + fact
