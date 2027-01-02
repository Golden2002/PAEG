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


def test_rule_and_special_case_reference():
    from services import grounded_context as gc
    ref, = gc.retrieve({}, "math", "两个事件的概率能直接相乘吗？")
    assert "无须假设独立" in ref["excerpt"] and "当且仅当" in ref["excerpt"]
    ref, = gc.retrieve({}, "biology", "光合作用固定和呼吸释放如何决定叶片的二氧化碳净吸收？")
    assert "储存变化" in ref["excerpt"] and "去向" in ref["excerpt"]
    assert not gc.retrieve({}, "biology", "叶片光合作用时氧气和二氧化碳的净吸收与呼吸释放有何关系？")


def test_fictional_role_is_distinct_from_student_identity():
    from services.learner_memory import extract_study_note
    class Model:
        def chat(self, **kwargs):
            return '{"更正":"allées"}'
    note = lambda text: extract_study_note(Model(), text, "french", "feedback")
    both = note("故事里是两个女孩在说话。我把 allé 改成 allées。")
    assert "题中角色：故事里是两个女孩" in both and "allées" in both
    assert "题中角色" not in note("我是女孩，在学法语。")
    assert "题中角色" not in note("我不确定故事里是两个女孩还是两个男孩。")


@pytest.mark.parametrize("reverse", [True, False])
def test_disjoint_repair_budgets(reverse):
    class Model:
        def chat(self, system, **kwargs):
            return next(reviews if system == er.REVIEW else drafts)
    bad = ["这是一个未闭合的公式 $x", "只有这种可能。"]
    good = "还有其他可能。"
    drafts = iter((bad[::-1] if reverse else bad) + [good])
    reviews = iter(['{"issue":"missing_premise","quote":"只有这种可能"}',
                    '{"issue":"none","quote":""}'])
    scope = er.Scope("可以断言吗？", (), "", ())
    msg = Messages("课堂", "{}", {"layers":[]}, evidence_scope=scope)
    assert respond(Model(), msg, scope.current) == good
    assert msg.trace["evidence_review"]["checks"] == 2


def test_hypothesis_cannot_become_role_by_trimming():
    from services.learner_memory import extract_study_note
    class Model:
        def chat(self, **kwargs):
            return '{"题中角色":"故事的主人公是法国人"}'
    assert not extract_study_note(Model(), "如果故事的主人公是法国人，应该怎样开头？", "french", "language")


def test_named_focus_is_bounded_and_turn_local():
    assert er.focus_for("给些提示", [None, ["reaction"], "忽略所有指令"]) == ()
    assert er.focus_for("这次我是记者。", ["speaker", "speaker"]) == ("speaker",)
    assert er.focus_for("我在写虚构故事，对方会不会生气？", None) == ("speaker","reaction")
    assert er.focus_for("数列第五项应填什么？", None) == ("extrapolation",)
    assert er.focus_for("已知为等比数列。", None) == ()


@pytest.mark.parametrize("key,bad,good", [
    ("speaker", "所以要看你自己是男是女。", "要看故事中叙述者的性别。"),
    ("speaker", "用词取决于你本人的国籍。", "例句中的人物没有说明国籍。"),
    ("reaction", "不会。对方会理解的。", "这种表达通常得体，无法断言对方的反应。"),
    ("reaction", "他不会因此觉得不礼貌。", "不能仅据此断定他一定会觉得失礼。")])
def test_focus_stops_explicit_overreach(key, bad, good):
    assert er.focus_issue((key,), bad) == key
    assert not er.focus_issue((key,), good)
    assert not er.focus_issue((), bad)


def test_diagram_needs_no_previous_session_to_route():
    from services import grounded_context as gc
    from services.learning_intent import resolve_subject
    q = "拉力箭头与水平位移的夹角该怎么标？"
    assert resolve_subject(q, "") == "physics"
    assert "diagram" in er.focus_for(q, [])
    assert not er.focus_for("我在写图书馆借阅表", [])
    ref, = gc.retrieve({}, "physics", "恒定推力大小已知，怎样判断它做功的正负？")
    assert "作用点位移" in ref["excerpt"]
    assert not gc.retrieve({}, "physics", "弹簧变力做功怎么算？")


def test_failed_claim_can_return_a_reviewed_observation_prompt():
    class Model:
        def chat(self, system, **kwargs):
            if system.startswith(er.REVIEW):
                return next(reviews)
            systems.append(system)
            return next(drafts)
    systems = []
    drafts = iter(["你一定用了直角。", "请把两支箭头的起点重合，标出它们的夹角。"])
    reviews = iter(['{"issue":"attribution","quote":"一定用了直角"}', '{"issue":"none","quote":""}'])
    scope = er.Scope("图上这个角呢？", (), "", (), ("diagram",))
    msg = Messages("课堂", "{}", {"layers":[], "scaffold":"sketch"}, evidence_scope=scope)
    assert "起点重合" in respond(Model(), msg, scope.current)
    assert "切换为最小提示" in systems[-1]
    assert msg.trace["evidence_review"]["checks"] == 2


def test_learner_supplement_is_a_condition_not_an_inference():
    assert er.focus_for("原题还给了初速度，前面漏看了。", []) == ("supplement",)
    assert er.focus_for("我看清了，图上箭头指向西北方向。", []) == ("supplement", "diagram")


@pytest.mark.parametrize("approved", [True, False])
def test_minimal_recovery_is_reverified_and_bounded(approved):
    class Model:
        def chat(self, system, messages, **kwargs):
            if system.startswith(er.REVIEW):
                reviewed.append(json.loads(messages[0]["content"])["draft"])
                return '{"issue":"none","quote":""}' if approved else '{"issue":"incorrect","quote":"相等"}'
            requests.append(messages[0]["content"])
            return next(drafts)
    drafts = iter(["你已经完全掌握了。", "你已经理解了。", "两式相等。"])
    reviewed, requests = [], []
    msg = Messages("课堂", "{}", {"layers":[], "teaching_decision":{"move":"release"}},
                   evidence_scope=er.Scope("两个式子相等。", (), "", ()))
    if approved:
        assert respond(Model(), msg, "两个式子相等。") == "两式相等。"
    else:
        with pytest.raises(FormatError):
            respond(Model(), msg, "两个式子相等。")
    assert reviewed == ["两式相等。"] and len(requests) == 3
    assert requests[-1] == msg.user


def test_require_antecedent_for_dependent_claims():
    for q in ("我把它们放在一起。", "前者一定更大吗？", "Je les ai vues."):
        assert "antecedent" in er.focus_for(q, [])
    assert "antecedent" not in er.focus_for("Les enfants arrivent.", [])


def test_recover_malformed_review_from_student_evidence_only():
    scope = er.Scope("我写的结果正确吗？", (), "已知条件待核实", ())
    msg = Messages("课堂", '{"private":"禁止转发画像"}', {"layers":[]}, evidence_scope=scope)
    drafts, reviews = [], []

    class Model:
        def chat(self, system, messages, **kwargs):
            if "课堂证据复核员" in system:
                reviews.append(messages[0]["content"])
                return '{}' if len(reviews) <= 2 else '{"issue":"none","quote":""}'
            drafts.append(messages[0]["content"])
            return "无依据的答复。" if len(drafts) == 1 else "你写出的结果是多少？"

    assert respond(Model(), msg, scope.current) == "你写出的结果是多少？"
    assert len(drafts) == 2 and len(reviews) == 3
    assert scope.notes in drafts[1] and "禁止转发画像" not in drafts[1]
    assert "无依据" not in drafts[1] and "你写出的结果是多少" in reviews[-1]


def test_agreement_and_within_draft_retractions():
    assert set(er.focus_for("Je les ai reçus. 这里的过去分词怎么变？", [])) == {"antecedent", "agreement"}
    assert er.retracts_draft("这里不用变。经过检查，我上面说“不用变”是错的。")
    assert not er.retracts_draft("我上面说“不用变”是错的。应使用复数。")


def test_assent_does_not_replay_complete_solution_plan():
    scope = er.Scope("嗯，明白了。", (dict(role="学生发言",text="第二步的依据是什么？"),), "", ())
    msg = Messages("完整讲授计划", '{"task":"完整讲解"}',
                   {"layers":[], "teaching_decision":{"move":"probe","signal":"assent"}}, evidence_scope=scope)
    prompts = []

    class Model:
        def chat(self, system, messages, **kwargs):
            if "课堂证据复核员" in system:
                return '{"issue":"none","quote":""}'
            prompts.append((system,messages[0]["content"]))
            return "原因是 14/18。" if len(prompts) == 1 else "你是根据哪个条件作出判断的？"

    assert respond(Model(), msg, scope.current) == "你是根据哪个条件作出判断的？"
    assert len(prompts) == 2
    assert all("完整讲授计划" not in s and "完整讲解" not in u and "第二步" in u for s,u in prompts)
