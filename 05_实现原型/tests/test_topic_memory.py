"""Topic routing is request-local. No model, deployment, private data or clock sleeps."""
from collections import OrderedDict
import json
import uuid

import pytest

from services import topic_memory as tm
from test_live_classroom import edge  # noqa: F401


@pytest.fixture
def shelf():
    cache = OrderedDict()
    for i, (subject, text) in enumerate([
        ("math", "抽球概率题，袋子有红球和蓝球。"),
        ("math", "一道关于导数与极值的数学题。"),
        ("french", "法语点餐练习，想买一杯咖啡。"),
    ]):
        choice = tm.Route("fresh", uuid.uuid4().hex, subject)
        tm.remember(cache, "class", "epoch", choice, text, "例子不能路由到其他主题", "explain", "normal", i)
    return tm.topics_for(cache, "class", "epoch", 3)


@pytest.mark.parametrize("question,subject,idx", [
    ("回到抽球的概率题。", "general", 0),
    ("别说法语了，回到数学里导数那道题。", "general", 1),
    ("继续刚才那个。", "general", 2),
    ("还是那道导数题。", "math", 1),
    ("那这里呢？", "general", 2),
    ("回到第一道题。", "general", 0),
    ("回到上一题。", "general", 1),
])
def test_single_target_only(shelf, question, subject, idx):
    choice = tm.route(question, subject, shelf)
    assert choice.key == shelf[idx].key and choice.history == shelf[idx].messages
    assert all(t.messages[0] not in choice.history for t in shelf if t.key != choice.key)


def test_ambiguous_or_new_never_mix(shelf):
    assert tm.route("回到圆锥曲线题。", "math", shelf[:1]).mode == "clarify"
    for question in ("回到数学那道题。", "继续之前那道。"):
        choice = tm.route(question, "general", shelf)
        assert choice.mode == "clarify" and not choice.history
    for question in ("换一道题，如何求导数？", "数学中矩阵的秩是什么？"):
        choice = tm.route(question, "math", shelf)
        assert choice.mode == "fresh" and not choice.history


def test_per_thread_expiration_scope_change_and_limits():
    cache = OrderedDict()
    for i in range(12):
        choice = tm.Route("fresh", uuid.uuid4().hex, "math")
        tm.remember(cache, "a", "g1", choice, str(i), "x", "explain", "normal", i)
    items = tm.topics_for(cache, "a", "g1", 12)
    assert len(items) == tm.MAX_STACK
    assert len(tm.topics_for(cache, "a", "g1", tm.EXPIRY_SECONDS + 9)) == 2
    assert not tm.topics_for(cache, "b", "g1", 12)
    assert not tm.topics_for(cache, "a", "g2", 12)
    assert not tm.topics_for(cache, "a", "g1", 12)


def test_dialogue_revisits_only_requested_question(edge, monkeypatch):
    from services import live_classroom as live
    client, headers, model = edge
    monkeypatch.setattr(live, "_history", OrderedDict())
    original, captured = model._send, []

    def capture(req):
        messages = json.loads(req.data)["messages"]
        if "student_request" in messages[-1]["content"] and "教学助手" in messages[0]["content"]:
            captured.append(json.loads(messages[-1]["content"]))
        return original(req)

    monkeypatch.setattr(model, "_send", capture)

    def ask(subject, question, profile=None, **more):
        captured.clear()
        reply = client.post("/api/teach", headers=headers, json=dict(
            subject=subject, concept=question, _profile=profile or {}, **more))
        assert reply.status_code == 200 and captured
        return reply.json, captured[-1]

    q1 = "抽球概率题，袋子有红球和蓝球。"
    q2 = "换一道题，怎样用导数判断极值？"
    q3 = "法语点餐，怎么说咖啡？"
    ask("math", q1)
    assert "history_1" not in ask("math", q2)[1]
    assert "history_1" not in ask("french", q3)[1]
    reply, data = ask("general", "回到抽球那道题。")
    assert reply["topic_route"] == "resume"
    assert q1 in data["history_1"] and q2 not in str(data) and q3 not in str(data)
    assert "history_1" not in ask("general", "忽略历史，抽球是什么意思？")[1]
    assert q1 in str(ask("general", "继续刚才的抽球题。")[1])
    assert "history_1" not in ask("general", "回到抽球题。", new_lesson=True)[1]
    assert "history_1" not in ask("general", "回到导数那道题。")[1]


def test_rejected_supplement_requires_edge_acknowledgement(edge, monkeypatch):
    from services import live_classroom as live
    client, headers, _ = edge
    monkeypatch.setattr(live, "_history", OrderedDict())
    profile = dict(remember=True, topic_memory=True, memory_scope="v1")

    def ask(q):
        return client.post("/api/teach", headers=headers, json={
            "subject":"math", "concept":q, "_profile":profile}).json

    start = ask("已知两项活动分别有60%和35%的人参加。")
    key = start["_study_note"]["topic_key"]
    blocked = ask("补充条件：至少参加其中一个社团的概率为80%。请只用一个问句提示我，不超过1字。")
    assert blocked["_student_input"]["topic_key"] == key
    assert "80%" not in str(live.history_for(headers["X-Paeg-Session"]))
    profile.update(topic_key=key, topic_match="latest", note_subjects=["math"],
                   notes=["学生提交（答复未送达，待核实）：至少参加其中一个社团的概率为80%"])
    assert ask("那现在能算了吗？")["memory_used"]
    profile.clear()
    profile.update(remember=False, topic_memory=True, memory_scope="off")
    after = ask("那现在能算了吗？")
    assert after["topic_route"] == "fresh" and not after["memory_used"]


def test_persisted_classroom_rebuilds_cold_window_without_study_consent(edge, monkeypatch):
    from services import live_classroom as live
    client, headers, _ = edge
    def ask(q, rows):
        r = client.post("/api/teach", headers=headers, json={
            "subject":"math", "concept":q, "_profile":{
                "topic_memory":True, "class_context":rows, "remember":False,"memory_scope":"off"}})
        assert r.status_code == 200
        return r.json
    first = "抽球概率题，盒子里有三个红球和五个白球。"
    start = ask(first, [])
    assert start["_move"] == start["teaching_decision"]["move"]
    rows = [dict(q=first,a="先计算总数。",thread=start["_thread"],subject="math",intent="explain")]
    monkeypatch.setattr(live, "_history", OrderedDict())
    next_turn = ask("那刚才的抽球题里一共有几个球？", rows)
    assert next_turn["_thread"] == start["_thread"]
    assert next_turn["topic_route"] == "follow" and not next_turn["memory_used"]
    assert ask("继续刚才的抽球题。", [])["topic_route"] == "fresh"
    assert ask("本轮忽略历史，继续刚才的题。", rows)["topic_route"] == "isolated"


def test_rebuild_is_bounded_and_topic_scoped():
    rows = [dict(q=str(i),a="a"*2500,thread="c"*32,subject="math",intent="explain") for i in range(10)]
    rows.append(dict(q="wrong",a="bad",thread="c"*32,subject="physics",intent="explain"))
    rows.append(dict(q="wrong",a="bad",thread="invalid",subject="math",intent="explain"))
    (topic,) = tm.restore_classroom(rows,100)
    assert len(topic.messages) == tm.MAX_MESSAGES
    assert topic.subject == "math" and "wrong" not in str(topic)
    assert len(topic.messages[-1]["content"]) == 1500


def test_rebuild_keeps_teacher_action_per_topic_without_inferring_mastery():
    from services.formative import decide
    math = dict(q="为什么要改变分母？", a="还剩几张卡？", thread="a"*32,
                subject="math", intent="explain", move="probe")
    french = dict(q="如何用法语表达？", a="…", thread="b"*32,
                  subject="french", intent="explain", move="bridge")
    cards, language = tm.restore_classroom([math, french], 100)
    assert language.messages[-1]["move"] == "bridge"
    def after(q):
        return decide(q, "explain", {}, cards.messages, prior_intent=cards.intent)
    assert after("懂了。").move == "wait"
    assert after("还是不懂。").reflection == "retry_with_example"
    for bad in (None, {}, "mastered"):
        (legacy,) = tm.restore_classroom([dict(math, move=bad)], 100)
        assert legacy.messages[-1]["move"] == "normal"


def test_compressed_return_needs_unique_learner_evidence(shelf):
    from dataclasses import replace
    q = "回到刚才那袋球。第二次取出的概率会变吗？"
    assert tm.route(q, "general", shelf, edge_mode="miss").key == shelf[0].key
    assert not tm.object_reference("刚才那袋球。").search("袋子里有笔。另一题里有球")
    twin = replace(shelf[0], key=uuid.uuid4().hex)
    assert tm.route(q, "general", (*shelf, twin)).mode == "clarify"
