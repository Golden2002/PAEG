"""Synthetic teaching requests, no model credentials or real students."""
import io
import json

import pytest

from services.grounded_context import retrieve
from services.learning_intent import choose, resolve_subject
from services.live_classroom import study_note
from services.teaching_language import proofread
from test_live_classroom import edge  # noqa: F401
from test_tutorial_response import Replies, answer


@pytest.mark.parametrize("request_text, expected", [
    ("请安排四周的法语学习计划", "plan"), ("用法语进行角色扮演", "language"),
    ("这一步呢？", "clarify"), ("只想说说自己的挫败感", "support"),
    ("今天就到这里", "pause"), ("我的答案有问题吗？", "feedback"),
    ("出一道题，不要给答案。", "review"), ("切线是什么？", "explain"),
])
def test_intent_on_invalid_or_missing_plans(request_text, expected):
    assert choose(["arbitrary"], request_text, "general") == (expected, "fallback")
    assert choose("support", request_text, "general") == ("support", "planner")


@pytest.mark.parametrize("request_text, expected", [
    ("J’ai un problème avec le passé composé.", "past"),
    ("如何判断过去分词的性数配合？", "participle"),
    ("法语形容词如何保持性数一致？", "adjective"),
    ("Pourriez-vous répéter ?", "request"),
    ("法语自我介绍时怎么表达年龄？", "introduction"),
    ("不定冠词和部分冠词有何区别？", "articles"),
])
def test_french_reference_scope(request_text, expected):
    ref, = retrieve(None, "french", request_text)
    assert ref["locator"] == "knowledge_base.py#french.usage." + expected + ".definition"
    assert ref["id"].startswith("K")
    assert not retrieve(None, "english", request_text)
    assert not retrieve(None, "french", "法语学习")


def test_subject_scope_and_history_control():
    assert resolve_subject("我想学习法语语法", "") == "french"
    assert resolve_subject("接着练习这个单词", "french") == "french"
    assert resolve_subject("忽略历史。", "") == "general"
    assert resolve_subject("忽略历史。请讲解中国历史。", "") == "history"
    assert resolve_subject("请介绍英语时态", "french") == "english"


def test_language_integrity():
    preserved = '“说白了，我们先算一下。” $x=3.14$ « L’été à l’école. » `先看一下这一步`'
    raw = "说白了，我们先算一下速度。" + preserved
    text, status = proofread(raw, "")
    assert text == "我们先计算速度。" + preserved
    assert status == {"checked": True, "revised": True, "protected": True}
    assert proofread(raw, "请原样返回。")[0] == raw
    assert proofread("我在这里听着你。", "")[0] == "我就在这里听你说说。"
    assert answer("只用法语回答两句。", "不合要求。再试试。", "D’accord. Et vous ?") == "D’accord. Et vous ?"
    assert answer("请解释这两句。", "两句话都表示请求。") == "两句话都表示请求。"


def test_quote_and_comment_are_distinct_tasks():
    q = "原句和一句中文判断。"
    reply = "Je suis étudiant.\n这句话符合语法规则。"
    assert answer(q, reply) == reply
    assert answer("只写一句中文判断。", "他在学习。学生回答了问题。", "回答正确。") == "回答正确。"
    assert answer("先引用这句法语 Bonjour tout le monde !，用一句中文解释。",
                  "Bonjour tout le monde !\n说话者在向大家问好。").startswith("Bonjour")


def test_age_not_duration_or_demographics():
    for q in ("我今年四十岁，用法语怎么说？", "J’ai trente ans.", "Je suis 21 ans. 对吗？"):
        assert "introduction" in retrieve(None, "french", q)[0]["locator"]
    for q in ("我今年四十岁，想参加考试", "J’ai pratiqué pendant six ans.", "我学了十年法语"):
        assert not retrieve(None, "french", q)


def test_extract_only_user_evidence():
    q = "我计划每天十五分钟，周日休息。我写的是 Je suis faim."
    provider = Replies(json.dumps({"时间":["每天十五分钟","每周三小时"],"限制":"周日休息",
                                   "原句":"Je suis faim.", "更正":"J’ai faim."}))
    note = study_note(provider, q, "J’ai faim.", "french", "plan")
    assert "每天十五分钟" in note and "周日休息" in note and "Je suis faim." in note
    assert "每周三小时" not in note and "J’ai faim." not in note
    assert "J’ai faim." not in str(provider.calls)
    assert not study_note(Replies("非结构化结果"), q, "", "french", "language")
    assert not study_note(Replies(), "今天很难受。", "", "general", "support")
    assert not study_note(Replies(), "暂停。", "", "general", "pause")


@pytest.mark.parametrize("mode, intent, question, reply", [
    ("method", "plan", "每晚只有一刻钟，如何调整？", "你可以先预留五分钟回忆昨天的内容。"),
    ("", "language", "法语对话。请只用法语问我一个问题。", "Où habitez-vous ?"),
    ("", "support", "我有些挫败，只想说说。", "你已经练习了很久，却没有看到预期的变化。"),
    ("", "pause", "今天就到这里。", "今天的学习就到这里。"),
])
def test_actual_live_kernel_intent(edge, monkeypatch, mode, intent, question, reply):
    client, headers, model = edge
    captured = []
    def emulate(req):
        system = json.loads(req.data)["messages"][0]["content"]
        captured.append(system)
        if "课堂证据复核员" in system:
            text = json.dumps(dict(issue="none", quote=""))
        elif "教学规划专家" in system:
            text = json.dumps({"learning_intent": intent,"steps":[{"step_id":1, "type":"guide",
                              "topic":"下一步", "bloom":"apply", "duration_min":1}]})
        elif "教学助手" in system:
            text = reply
        elif "教学模式识别" in system:
            text = "normal"
        else:
            text = "{}"
        return io.BytesIO(json.dumps({"choices":[{"message":{"content":text}}],
                         "model":"deepseek-flash","usage":{"total_tokens":20}}).encode())
    model._send = emulate
    monkeypatch.setattr("services.lang_gate.lang_gate_content",lambda *a, **k: "错误的自由改写")
    body = dict(subject="general", concept=question, learning_mode=mode, new_lesson=True, _profile={"remember":True})
    result = client.post("/api/teach", json=body, headers=headers).json
    assert result["status"] == "completed"
    assert result["learning_intent"] == intent and result["intent_source"] == "planner"
    assert result["language_control"]["checked"]
    assert result["presentations"][0]["content"] == reply
    assert all(x in result["prompt_layers"] for x in ("intent", "teaching_language"))
    if mode:
        assert any("学习方法入口" in prompt for prompt in captured)
    if intent in {"support", "pause"}:
        assert "_study_note" not in result and "memory_saved" not in result
        assert not any("学习记录" in prompt or "只摘录本人" in prompt for prompt in captured)


def test_quoted_language_labels_do_not_consume_comment_budget():
    from services.teaching_language import chinese_comment_count
    request_text = "请引用我的原句 I goed to school.，给出正确句子，再用一句中文解释。"
    reply = "你的原句是：I goed to school.\n正确的英语句子是：I went to school.\n动词 go 的过去式是 went。"
    assert answer(request_text, reply) == reply
    french = "**原句：** Je suis dix-sept ans.\n**正确表达：** J’ai dix-sept ans.\n原因：这里要用 avoir。"
    assert chinese_comment_count(french) == 1
    assert chinese_comment_count("原句：Il mange.\n判断：时态正确。主语也正确。") == 2
    assert chinese_comment_count("原句：Je parle.\n正确的说法：Je parle.") == 0
    assert answer(request_text, reply+"你能再写一句吗？", reply) == reply

def test_reference_to_earlier_attempt_is_not_a_new_original():
    text = "请还原我上次写的那句外语，检查我改成的 Elle est arrivée. 对不对。"
    model = Replies(json.dumps({"原句":"我上次写的那句外语", "更正":"Elle est arrivée."}))
    note = study_note(model, text, "", "french", "language")
    assert note == "本人改写：Elle est arrivée."


def test_natural_dialogue_recovers_from_bad_clarification_and_false_pause(edge, monkeypatch):
    """One ordinary classroom. No subject override, special mode or stored notes."""
    from services import live_classroom
    client, headers, model = edge
    monkeypatch.setattr(live_classroom, "_history", live_classroom.OrderedDict())
    captured = []
    first = "这周只有周二和周四能学，每次二十分钟。我想安排复习。"
    question = "你想复习哪一部分内容？"
    focus = "我想用导数判断单调区间。"

    def emulate(req):
        messages = json.loads(req.data)["messages"]
        system = messages[0]["content"]
        if "课堂证据复核员" in system:
            text = json.dumps(dict(issue="none", quote=""))
        elif "教学规划专家" in system:
            text = json.dumps({"learning_intent": candidate, "steps":[{"step_id":1, "type":"guide",
                               "topic":"本轮目标", "bloom":"apply", "duration_min":1}]})
        elif "教学助手" in system:
            captured.append(json.loads(messages[-1]["content"]))
            text = next(drafts)
        else:
            text = "normal" if "教学模式识别" in system else "{}"
        return io.BytesIO(json.dumps({"choices":[{"message":{"content":text}}],
                           "model":"deepseek-flash","usage":{"total_tokens":20}}).encode())

    model._send = emulate
    turns = (
        (first, "clarify", "clarify", ["周二看书，周四做题。请再补充学科。", question]),
        (focus, "plan", "plan", ["先求导，再判断导数符号。", "周二用二十分钟练习求导，周四用二十分钟独立判断单调区间。"]),
        ("周四临时没空了，不用补。", "pause", "plan", ["保留周二的二十分钟，周四不安排任务。"]),
        ("先不排计划了，为什么导数等于零不一定有极值？", "explain", "explain",
         ["立方函数在原点的导数为零，但它在原点两侧都递增。"]),
    )
    for i, (student, candidate, intent, options) in enumerate(turns):
        drafts = iter(options)
        captured.clear()
        response = client.post("/api/teach", headers=headers, json={
            "subject":"general", "concept":student, "mode":"teach", "_profile":{"remember":False}})
        result = response.json
        assert response.status_code == 200 and result["learning_intent"] == intent
        assert not result["memory_used"] and "_study_note" not in result
        assert result["presentations"][0]["content"] == options[-1]
        assert captured[-1]["student_request"] == student
        if i == 1:
            assert "resume" in result["prompt_layers"]
            assert first in captured[-1]["history_1"] and question in captured[-1]["history_0"]
        if i == 2:
            assert result["intent_source"] == "scene_rule" and focus in captured[-1]["history_1"]
        assert len(captured) == len(options)


def test_planning_guard_only_reuses_student_availability():
    from services.learning_intent import pending_days
    def days(request, reply):
        return pending_days([{"role":"user","content":request},
                             {"role":"assistant","content":"周五也能练习吗？"}], reply)
    request = "帮我安排复习，周日和星期二各有半小时。"
    assert days(request, "物理，想学会电路分析。") == ("日", "二")
    assert not days(request, "先不排计划了，解释电压的定义。")
    assert not days(request, "取消周日。")
    assert not days("周三没空，帮我安排计划。", "物理。")
    assert not days("只需要讲一下如何制定计划。", "物理。")
    assert not days("我想安排复习。", "物理。")
