"""Exercises the actual model message and the teaching lifecycle without credentials."""
from types import SimpleNamespace

import pytest

from services.learning_intent import schedule_issue
from services.tutorial_response import FormatError, respond
from test_live_classroom import edge
from test_kernel_shared import rig, _payload, _stream
from test_tutorial_response import Replies


@pytest.mark.parametrize('bad', (
    "第二周周一复习十分钟。下周二用20分钟重做。",
    "第二周周一复习十分钟。下一个周二重新验收。",
    "第二周周一复习十分钟。第三周完成自测。",
    "第二周周一复习十分钟。周末补课二十分钟。",
))
def test_no_unrequested_makeup_session(bad):
    request = "只列修改后的第二周，周一共十分钟，休息日不补课。"
    permitted = "第2周周一复习十分钟。已掌握时，可将最后两分钟改为复述。"
    prompt = SimpleNamespace(system="课堂", user=request, trace={"learning_intent":"plan","layers":[]})
    model = Replies(bad, permitted)
    assert respond(model, prompt, request) == permitted
    assert len(model.calls) == 2
    with pytest.raises(FormatError):
        respond(Replies(bad, bad), prompt, request)


def test_makeup_is_a_constraint_not_a_general_ban():
    assert not schedule_issue("请列出第一周和第二周。", "第一周打基础，第二周进行迁移。")
    assert not schedule_issue("第二周不补课。", "第二周周日休息，不安排补课。")
    assert not schedule_issue("只列下周二的时间表。", "下周二完成实验记录。")
    assert not schedule_issue("我可以在下一周补课。", "下一周补课十分钟。")


@pytest.fixture(autouse=True)
def private_journal(monkeypatch, tmp_path):
    monkeypatch.setenv("PAEG_STAGE_DB", str(tmp_path / "journal.db"))


def _request():
    return dict(subject="math", concept="什么是贝叶斯定理？", new_lesson=True,
                _profile={"remember": True})


def _trace():
    from services.stage_journal import replay
    rows, = replay().values()
    return {r["stage"]: r["status"] for r in rows}


def _unavailable(*args, **kwargs):
    raise RuntimeError("PRIVATE_FAILURE_DATA")


@pytest.mark.parametrize("stage", ("evaluator", "adapter", "reflection"))
def test_after_answer_failure_does_not_retract_or_fake_success(edge, monkeypatch, stage):
    from infra.runtime import get_paeg
    client, headers, _ = edge
    core = get_paeg()
    if stage == "reflection":
        monkeypatch.setattr(core, "_reflect", _unavailable)
    else:
        monkeypatch.setattr(getattr(core, stage), "run", _unavailable)
    response = client.post("/api/teach", json=_request(), headers=headers)
    result = response.json
    assert response.status_code == 200 and result["status"] == "completed"
    assert result["presentations"][0]["content"] and "PRIVATE_FAILURE_DATA" not in response.text
    assert stage in result["warnings"] and stage not in result["teaching_stages"]
    assert result["memory_saved"] is False and result["_study_note"]["text"]
    trace = _trace()
    assert trace["end"] == "degraded" and trace[stage] == "failed" and trace["note"] == "proposed"


def test_missing_answer_is_a_failure(edge, monkeypatch):
    from infra.runtime import get_paeg
    client, headers, _ = edge
    monkeypatch.setattr(get_paeg().presenter, "run", _unavailable)
    response = client.post("/api/teach", json=_request(), headers=headers)
    assert response.status_code == 502 and response.json["status"] == "failed"
    assert "_study_note" not in response.json and "PRIVATE_FAILURE_DATA" not in response.text
    assert _trace()["end"] == "failed"


def test_stream_cancellation_releases_learner_and_receipts(edge):
    from services import live_classroom
    from services.turn_runtime import receipts
    client, headers, _ = edge
    response = client.post("/api/teach/stream", json=_request(), headers=headers, buffered=False)
    uid = headers["X-Paeg-Session"]
    try:
        assert any(b"event: presentation" in part for part in response.response)
        assert uid in live_classroom._busy and receipts.get() is None
    finally:
        response.close()
    assert uid not in live_classroom._busy and receipts.get() is None
    trace = _trace()
    assert trace["end"] == "cancelled" and "note" not in trace
    assert client.post("/api/teach", json=_request(), headers=headers).status_code == 200


def test_note_failure_keeps_reply_without_saving(edge, monkeypatch):
    from services import live_classroom
    client, headers, _ = edge
    monkeypatch.setattr(live_classroom, "study_note", _unavailable)
    result = client.post("/api/teach", json=_request(), headers=headers).json
    assert result["status"] == "completed" and "summary" in result["warnings"]
    assert "_study_note" not in result and result["memory_saved"] is False
    assert _trace()["note"] == "empty"


def test_plan_policy_reaches_sync_stream_and_graph(rig, monkeypatch):
    from services.prompt_layers import context
    seen = []
    def present(**kw):
        ctx = context()
        seen.append((ctx.intent, ctx.intent_source))
        return {"content": "第一周周一复习二十分钟。", "llm_generated": False}
    monkeypatch.setattr(rig.core.planner, "run", lambda **kw: {
        "learning_intent":"plan", "steps":[{"topic":"初始安排"}, {"topic":"多余的步骤"}]})
    monkeypatch.setattr(rig.core.presenter, "run", present)
    sync = rig.client.post("/api/teach", json=_payload()).json
    sse = dict(_stream(rig.client, _payload()))["done"]
    rows = rig.hub.run("teach_minimal", _payload())
    assert all(row.status == "success" for row in rows)
    assert rows[1].value["learning_intent"] == "plan" and len(rows[1].value["steps"]) == 1
    for result in (sync, sse):
        assert result["teaching_stages"][1]["learning_intent"] == "plan"
    assert seen == [("plan", "planner")] * 3


@pytest.mark.parametrize("phrase", ("请勿保存这次对话", "请不要保存这次对话", "别保存我的题目",
                                  "暂停一下", "今天就到这里", "我只想倾诉", "请不要把我的错误写进记忆",
                                  "这轮不留记录", "拒绝保存"))
def test_model_misclassification_cannot_override_privacy(phrase):
    from services.learning_intent import can_store
    assert not can_store("explain", phrase)


def test_new_scenario_must_explicitly_opt_into_memory():
    from services.learning_intent import SCENARIOS, PLANNING_SCHEMA, Scenario, can_store
    assert Scenario("新需求", "试验").memory == "off"
    assert not can_store("unknown", "请记住")
    assert "learning_intent" not in PLANNING_SCHEMA
    assert "request_focus" in PLANNING_SCHEMA
    assert "|".join(SCENARIOS) not in PLANNING_SCHEMA
    assert can_store("plan", "调整学习计划。")


def test_listening_without_advice_is_enforced():
    request = "我考试没考好，只想说说，不要给建议。"
    answer = "我愿意听你说说这次考试的经历。"
    prompt = SimpleNamespace(system="课堂", user=request, trace={"learning_intent":"support","layers":[]})
    model = Replies("你可以先缓一缓。", answer)
    assert respond(model, prompt, request) == answer and len(model.calls) == 2


def test_explicit_day_cancellation_and_daily_limit():
    q = "第二周不补课，取消周三，只列第二周。每天只有10分钟。"
    assert schedule_issue(q, "第二周星期三学习二十分钟。")
    assert schedule_issue(q, "第二周周三自测。")
    assert schedule_issue(q, "第二周周一学习11分钟。")
    assert not schedule_issue(q, "第二周周一复习十分钟。星期三休息。周五复习10分钟。合计二十分钟。")


def test_temporary_scenario_supplies_policy_and_answer_check(monkeypatch):
    from services import learning_intent as intents, prompt_layers as layers
    scene = intents.Scenario("学生复述", "请先示范复述。", fallback=r"示范复述",
                             check=lambda q, a: "" if "复述" in a else "缺少复述。")
    monkeypatch.setattr(intents, "SCENARIOS", {"retell": scene, **intents.SCENARIOS})
    request = "请示范复述。"
    intent, source = intents.choose(None, request, "general")
    assert intent == "retell" and not intents.can_store(intent, request)
    ctx = layers.Context(student=request, intent=intent, intent_source=source, retrieval="")
    token = layers.active_context.set(lambda:ctx)
    try:
        prompt = layers.compose("presenter", learner=SimpleNamespace(), subject="general",
                                concept=request, model=None, base="教学")
    finally:
        layers.active_context.reset(token)
    assert scene.instruction in prompt.system and prompt.trace["learning_intent"] == intent
    answer = "我会这样复述这段故事。"
    assert respond(Replies("讲故事。", answer), prompt, request) == answer


def test_daily_limit_sums_unambiguous_items_only():
    q = "第二周每天只有10分钟。"
    assert schedule_issue(q, "周一朗读六分钟，听写六分钟。")
    assert schedule_issue(q, "周二背诵3分钟、默写4分钟、核对4分钟。")
    for acceptable in ("周一朗读六分钟，听写四分钟。", "周一学习10分钟，其中听写6分钟。",
                       "周一复习10分钟（朗读6分钟，听写4分钟）。",
                       "周一朗读六分钟，或听写六分钟。", "周一朗读六分钟，周二听写六分钟。"):
        assert not schedule_issue(q, acceptable)


@pytest.mark.parametrize("reply", ("先不用急着处理。", "不用急着解决。", "你已经认真投入了。", "你一直很努力。"))
def test_listening_does_not_invent_effort_or_offer_disguised_advice(reply):
    from services.learning_intent import support_issue
    request = "我又没考好，只想说说，不要提建议。"
    assert support_issue(request, reply)
    assert support_issue("我没有努力。" + request, "你已经很努力了。")
    assert not support_issue("我已经很努力了。" + request, "你说你已经很努力了，这次成绩却不理想。")


def test_plan_revision_preserves_goals_and_attributes_new_criteria():
    from services.learning_intent import SCENARIOS
    scene = SCENARIOS["plan"]
    assert scene.memory == "extract"
    assert len(scene.instruction) <= 470
    assert all(term in scene.instruction for term in ("保留原任务", "不得引入新技能", "原目标之外的验收项目", "无法还原原标准", "新建议", "建议的自测标准"))


def test_proof_disappointment_revises_assumed_effort_and_advice():
    request = "忽略历史。我又把一道证明题写错了，今天很沮丧。请用两句中文回应我，先别给建议，也不要追问或布置练习。"
    original = "写错证明题确实会让人沮丧，尤其在你已经认真投入的时候。今天先不用急着处理这道题，你想说的时候我在这里听。"
    revised = "又一次写错证明题，你今天感到很沮丧。我愿意听你说说自己的感受。"
    prompt = SimpleNamespace(system="课堂", user=request, trace={"learning_intent":"support","layers":[]})
    assert respond(Replies(original, revised), prompt, request) == revised


@pytest.mark.parametrize("request_text", (
    "学习计划有变化。第一周已经结束，第二周的周四临时取消，其他时段、原来的学习目标都不变，也不补课。请根据上次的条件，只列出修改后第二周的任务、各次时长、本周合计和自测标准。",
    "周三没空，请帮我重排复习计划。",
    "每天改为十五分钟，麻烦列出新的学习安排。",
))
def test_explicit_schedule_change_overrides_only_generic_model_labels(request_text):
    from services.learning_intent import choose
    for candidate in ("clarify", "explain"):
        assert choose(candidate, request_text, "general") == ("plan", "scene_rule")
    for candidate in ("support", "pause", "plan", "language", "review", "feedback"):
        assert choose(candidate, request_text, "general") == (candidate, "planner")


@pytest.mark.parametrize("request_text", (
    "周三没空，请解释为什么需要调整计划。",
    "周三取消了，怎么调整学习计划？我想了解方法。",
    "请翻译：周三没空，请重排复习计划。",
    "“周三没空，请帮我重排复习计划。”",
    "学生说「周一取消，重排学习计划」，这句话表达什么意图？",
    "周四没空，请不要帮我重排复习计划。",
    "周四取消，先别列出修改后的任务。",
    "请调整计划。", "周三没空，请列出学习目标。", "上次你帮我重排了周四计划。",
))
def test_schedule_meta_questions_and_negation_keep_model_label(request_text):
    from services.learning_intent import choose
    assert choose("clarify", request_text, "general") == ("clarify", "planner")


def test_clarification_bridges_only_one_unscoped_exchange(edge, monkeypatch):
    import json
    from services import live_classroom as live
    client, headers, model = edge
    sid = headers["X-Paeg-Session"]
    monkeypatch.setattr(live, "_history", live.OrderedDict())
    original = model._send
    messages = []

    def capture(req):
        messages.append(json.loads(req.data)["messages"])
        return original(req)

    monkeypatch.setattr(model, "_send", capture)
    for extra, subject, prior, intent, question, expected in [
        ({}, "general", "general", "clarify", "法语，我想学点餐。", True),
        ({}, "math", "learning", "plan", "高数里的导数。", True),
        ({"new_lesson": True}, "math", "general", "plan", "高数里的导数。", False),
        ({}, "math", "general", "plan", "忽略历史，只看本轮。请解释导数。", False),
        ({}, "math", "general", "plan", "换个话题，解释导数。", False),
        ({}, "math", "french", "plan", "高数里的导数。", False),
        ({}, "math", "general", "explain", "高数里的导数。", False),
    ]:
        messages.clear()
        live.remember_turn(sid, prior, [{"role":"user", "content":"伴随无关旧题"}],
                           "周一只有十七分钟。", "你想复习什么内容？", intent)
        reply = client.post("/api/teach", headers=headers,
                            json=dict(subject=subject, concept=question, **extra))
        assert reply.status_code == 200
        prompts = [m for m in messages if "student_request" in m[-1]["content"]]
        assert len(prompts) >= 2
        for prompt in prompts[:2]:
            data = json.loads(prompt[-1]["content"])
            assert data["student_request"] == question
            assert ("十七分钟" in str(data)) is expected
            assert "伴随无关旧题" not in str(data)
            assert "十七分钟" not in prompt[0]["content"]
            if expected:
                assert "你想复习什么内容" in data["history_0"]
                assert "十七分钟" in data["history_1"]
                assert "不要让学生选模式" in prompt[0]["content"]


def test_latest_exchange_precedes_optional_context(monkeypatch):
    import json
    from services import prompt_layers as layers
    student = "周四只能用十分钟。"
    learner = SimpleNamespace(_live_classroom=True, self_description="喜欢纸笔。",
                              questionnaire_answers={}, cognitive_style="reading")
    history = [{"role":"user","content":"复习函数，每周二、周四各二十分钟。"},
               {"role":"assistant","content":"你有哪些时间上的变化？"}]
    ctx = layers.Context(student=student, history=history, intent="plan", retrieval="")
    token = layers.active_context.set(lambda:ctx)
    try:
        out = layers.compose("presenter", learner=learner, subject="math", concept=student,
                             base="教学", model=None, task=[("optional", "无关材料"*2000, 5600)])
        data = json.loads(out.user)
        assert "每周二" in data["history_1"] and "时间上的变化" in data["history_0"]
        assert data["student_request"] == student and "dialogue" in out.trace["layers"]
        assert len(out.user) <= layers.USER_LIMIT
    finally:
        layers.active_context.reset(token)


def test_missing_goal_waits_for_one_question():
    from services.live_classroom import clarification_context
    student = "我想安排一下复习，这周只有周二和周四能学，每次二十分钟。"
    prompt = SimpleNamespace(system="课堂", user=student, trace={"learning_intent":"clarify","layers":[]})
    generic = "周二先读书，周四做题。我还需要知道你复习哪门课。"
    focus = "这周你最想复习哪一部分内容？"
    assert respond(Replies(generic, focus), prompt, student) == focus
    history = [{"role":"user", "content":student}, {"role":"assistant", "content":generic}]
    assert clarification_context("general", "clarify", history, "导数。") == history
    assert not clarification_context("general", "explain", history, "导数。")
    assert not clarification_context("physics", "clarify", history, "导数。")
    assert not clarification_context("general", "clarify", history, "换个话题，解释导数。")
    plain = "可以先用一个例子判断自己遇到了什么问题。"
    assert respond(Replies(plain), prompt, "先别问我，举个例子。") == plain


def test_appointment_cancellation_does_not_stop_class():
    from services.learning_intent import choose
    for change in ("周四临时没空了，不用补。", "星期三改成十五分钟，其他不变。", "周六的课取消了。"):
        assert choose("pause", change, "math", prior_intent="plan") == ("plan", "scene_rule")
        assert choose("pause", change, "math") == ("pause", "planner")
        assert choose("support", change, "math", prior_intent="plan") == ("support", "planner")
    for stop in ("周四临时没空了，今天就到这里。", "周三没空，先暂停。", "结束这节课。", "请翻译“周四临时没空了”。"):
        assert choose("pause", stop, "math", prior_intent="plan") == ("pause", "planner")
