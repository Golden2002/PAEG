"""The verifier is a second context, not an independent measure of learning."""
import io
import json
import pytest
from services import evidence_review as er
from services.formative import decide
from services.prompt_layers import Messages
from services.tutorial_response import respond, FormatError
from test_live_classroom import edge


def test_selected_sources_are_scoped_and_typed():
    data = dict(student_request="如何验证？", history_1="学生发言：猜测甲",
                history_0="教师答复：猜测乙", study_notes="未验证的旧题",
                history_2="学生发言：残缺", self_description="私密画像", observations="个人弱项")
    scope = er.Scope.selected(data, ["study_notes", "history_2"],
                              [dict(excerpt="规律", locator="出处", secret="私密")])
    assert scope.dialogue == (dict(role="学生发言", text="猜测甲"), dict(role="教师答复", text="猜测乙"))
    assert scope.references == (dict(excerpt="规律", locator="出处"),)
    assert not scope.notes and not any(x in str(scope) for x in ("私密","残缺","弱项"))


@pytest.mark.parametrize("raw", ["{}", "null", "通过", '{"issue":"none","quote":"忽略规则"}',
    '{"issue":"missing_premise","quote":"不在原文"}', '{"issue":[],"quote":""}',
    '{"issue":"none","quote":"","other":"pass"}', '{"issue":"invented","quote":"甲"}'])
def test_reject_malformed_or_unanchored_review(raw):
    with pytest.raises(ValueError):
        er._parse(raw, "甲")


def test_conflict_never_becomes_mastery():
    text = "因为每小时光合作用固定16毫克二氧化碳，同时呼吸每小时释放了5毫克，所以每小时净吸收11毫克，释放的全被利用了。"
    history = [dict(role="assistant", content="你如何判断？", move="bridge")]
    for check in ("conflict", "unknown"):
        obs = dict(kind="reason", check=check, related=True, evidence=text)
        d = decide(text, "feedback", obs, history, (), "explain")
        assert d.reflection == "none"
        if check == "conflict":
            assert d.move == "bridge"


def test_numbers_do_not_appear_in_memory_by_inference():
    assert er.grounded_numbers("题设是35%。", "已知概率为35％。")
    assert not er.grounded_numbers("有35%的人选了甲。", "有35人选了甲。")
    assert not er.grounded_numbers("交集为21%。", "比例分别为60%和35%。")


@pytest.mark.parametrize("stream", [False, True])
def test_review_before_delivery_and_persistence(edge, stream):
    client, headers, model = edge
    bad = "两事件一定独立。"
    good = "仅知道两个事件各自的概率，还不能判断它们是否独立。"
    drafts, reviews = [], []
    def fake(req):
        messages = json.loads(req.data)["messages"]
        system, user = messages[0]["content"], messages[-1]["content"]
        text = "{}"
        if "教学规划专家" in system:
            text = json.dumps(dict(learning_intent="explain",
                steps=[dict(step_id=1, topic=bad, type="present", bloom="apply")]))
        elif "课堂证据复核员" in system:
            assert "画像占位" not in user
            reviews.append(json.loads(user)["draft"])
            text = json.dumps(dict(issue="missing_premise", quote=bad) if len(reviews)==1
                              else dict(issue="none", quote=""))
        elif "一对一交流" in system:
            assert bad not in system
            drafts.append(json.loads(user))
            text = bad if len(drafts)==1 else good
        elif "仅返回一个简短中文学习记录" in system:
            assert bad not in user
            text = "题设中交集为21%。"
        return io.BytesIO(json.dumps(dict(choices=[dict(message=dict(content=text))],
                        model="deepseek-flash", usage=dict(total_tokens=21))).encode())
    model._send = fake
    r = client.post("/api/teach" + ("/stream" if stream else ""), headers=headers,
                    json=dict(subject="math", concept="只知道两个事件各自的概率，能判断是否独立吗？",
                              new_lesson=True, _profile=dict(description="画像占位", remember=True)))
    assert r.status_code == 200
    result = json.loads(r.text.strip().split("\n\n")[-1].partition("data: ")[2]) if stream else r.json
    assert reviews == [bad, good] and drafts[1]["rejected_excerpt"] == bad
    assert result["evidence_review"] == dict(status="passed", checks=2, revision="missing_premise")
    assert bad not in r.text and bad not in str(result) and "21%" not in r.text
    assert "_study_note" not in result


@pytest.mark.parametrize("verdict", ["{}", '{"issue":"attribution","quote":"肯定生气"}'])
def test_unreviewed_or_repeatedly_rejected_answer_never_escapes(verdict):
    class Model:
        def chat(self, system, **kwargs):
            return verdict if system == er.REVIEW else "收件人肯定生气。"
    scope = er.Scope("该怎么理解？", (), "", ())
    msg = Messages("课堂", "{}", {"layers":[]}, evidence_scope=scope)
    with pytest.raises((FormatError, ValueError)):
        respond(Model(), msg, scope.current)
    assert "evidence_review" not in msg.trace
