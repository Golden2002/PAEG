"""One request may have several goals or no known category."""
import io
import json
from types import SimpleNamespace

import pytest
from services import prompt_layers
from services.intent_attention import GUIDE, attend, project
from services.learning_intent import PLANNING_SCHEMA, can_store
from services.understanding import _located, assess
from test_live_classroom import edge  # noqa: F401


def test_pointer_is_bounded_optional_and_can_only_select_verbatim_student_data():
    q = "请核对我的答案，再安排十分钟的法语复习。"
    a = attend(q, raw=["法语复习", "核对我的答案", "杜撰的要求"])
    assert a.fragments == ("核对我的答案", "法语复习")
    assert {"feedback","plan","language"}.issubset(a.resources)
    assert not attend(q, raw={"tool":"delete"}).fragments
    assert not attend(q, raw=[None, True, " "]).fragments
    assert "learning_intent" not in PLANNING_SCHEMA
    assert GUIDE in PLANNING_SCHEMA and "request_focus" in PLANNING_SCHEMA
    assert "法语" not in str(a.receipt())


@pytest.mark.parametrize("q", ["先别排计划了。这个等式为什么成立？", "翻译“今天就到这里”。", "不知道该怎么开口。"])
def test_mention_and_uncertainty_are_not_a_command(q):
    a = attend(q)
    assert project(a, q, "", None)[0] not in {"pause","plan","support"}


def test_protected_boundaries_are_orthogonal():
    q = "我今天只想说说挫败感，不要保存。"
    a = attend(q)
    assert a.explicit_stop and project(a, q, "", "plan")[0] == "support"
    assert not can_store("explain", q)
    assert not can_store("feedback", "核对我的答案，但请不要记住。")


def test_no_new_authority_on_missing_plan_or_when_planning_is_skipped():
    for q in ("今天先不讲解。", "我想问一种还没有名字的现象。"):
        ctx = prompt_layers.Context(student=q,retrieval="")
        token = prompt_layers.active_context.set(lambda:ctx)
        try:
            p = prompt_layers.compose("presenter", learner=SimpleNamespace(),
                                      subject="general", concept=q, model=None, base="授课")
        finally:
            prompt_layers.active_context.reset(token)
        assert GUIDE in p.system
        assert p.trace["intent_attention"]["applied"] and q not in p.system


def test_new_live_planner_can_omit_every_label(edge):
    client, headers, model = edge
    prompts = []
    q = "请核对我的答案，再用法语解释。"
    def emulate(req):
        msgs = json.loads(req.data)["messages"]
        prompt = msgs[0]["content"]
        prompts.append(msgs)
        if "课堂证据复核员" in prompt:
            text = json.dumps(dict(issue="none",quote=""))
        elif "教学规划专家" in prompt:
            text = json.dumps({"request_focus":["核对我的答案","伪造权限","用法语解释"],
                               "steps":[dict(step_id=1, topic="核对", type="guide",bloom="apply", duration_min=1)]})
        elif "教学助手" in prompt:
            text = "请把你的答案发给我，我会用法语解释。"
        else:
            text = "normal" if "教学模式识别" in prompt else "{}"
        return io.BytesIO(json.dumps({"choices":[{"message":{"content":text}}],
                  "model":"deepseek-flash","usage":{"total_tokens":20}}).encode())
    model._send = emulate
    r = client.post("/api/teach", json={"subject":"general","concept":q,"_profile":{"remember":False}},headers=headers)
    assert r.status_code == 200 and r.json["status"] == "completed"
    assert r.json["intent_attention"]["fragments"] == 2
    assert r.json["intent_attention"]["resources"] >= 2
    assert "伪造权限" not in json.dumps(prompts,ensure_ascii=False)
    teacher = [m for m in prompts if GUIDE in m[0]["content"] and "request_focus" in m[-1]["content"]]
    assert teacher and q in teacher[-1][-1]["content"]
    assert q not in teacher[-1][0]["content"]
    assert "request_focus" not in r.json


def test_span_numbers_do_not_turn_a_plain_number_into_a_hallucinated_reason():
    assert _located({"evidence":"2","basis":"1"},["甲乙","丙丁"])["evidence"] == "2"
    assert _located({"evidence":2,"basis":3},["甲乙","丙丁"]) == {"evidence":"丙丁","basis":""}


def test_planner_cannot_assert_assent_when_the_student_gives_a_substantive_answer():
    q = "我选第二项，因为这里的分母应当是全班人数。"
    decision, finding = assess(None,q,"explain",{"kind":"assent","evidence":"第二项"},[],[],"math","")
    assert decision.signal != "assent" and finding.judgment != "self_report"
