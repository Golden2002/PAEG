"""Test educator commitments through observable choices, not a personality score."""
import json
import pytest
from services import educator as ed, understanding as u
from services.educator_tools import dispatch
from services.prompt_layers import Messages
from services.teaching_language import prose_issue
from services.tutorial_response import respond, FormatError


class Assessor:
    def __init__(self, result):
        self.result, self.history = result, []
    def chat(self, system, messages, **kwargs):
        assert system == u.ASSESS
        self.history.append(json.loads(messages[0]["content"]))
        return json.dumps(self.result)


def inspect(text, raw=None, history=(), notes=(), intent="feedback"):
    model = Assessor(raw)
    d, f = u.assess(model,text,intent,raw,history,notes,"math","explain")
    trace = dict(learning_intent=intent,teaching_decision=d.public())
    guide = ed.compile_turn(trace, f, text, {}, bool(notes))
    assert text not in json.dumps(trace,ensure_ascii=False)
    return d, f, trace["educator"], guide, model.history


def test_student_choice_and_thin_evidence():
    d,f,r,_,calls = inspect("先让我自己想。")
    assert d.move == r["skill"] == "wait" and not calls
    d,f,r,_,calls = inspect("我明白了。",history=[dict(role="assistant",content="先观察图形。")])
    assert f.judgment == "self_report" and r["skill"] == "invite" and not calls
    assert inspect("我需要休息一会。",intent="support")[2]["skill"] == "listen"
    assert inspect("我还想学两个月。",intent="plan")[2]["skill"] == "plan"


def test_own_work_and_information_boundaries():
    text = "因为两个相邻项的差相同，所以我认为这是等差数列。"
    result = dict(kind="transfer",evidence="这是等差数列",basis="两个相邻项的差相同",
                  check="consistent",related=False,earlier="旧题等差数列")
    assert inspect(text,result)[1].judgment == "reasoned"
    assert inspect(text,result,notes=["旧题是乘法分配律"])[1].judgment == "reasoned"
    _,f,r,g,calls = inspect(text,result,notes=["旧题等差数列"]*4)
    assert f.judgment == "transfer_candidate" and r["skill"] == "check_reason"
    assert len(calls[0]["notes"]) == 3 and "旧题" not in str(r) and "旧题" not in g
    assert inspect(text,dict(result,basis="依据并不存在"))[1].judgment == "attempt"
    assert inspect("老师说：“"+text+"”",result)[1].judgment == "unobserved"
    assert inspect(text,result,history=[dict(role="assistant",content=text)])[1].judgment == "reproduction"
    assert inspect(text,dict(result,check="conflict"))[2]["skill"] == "challenge"


def test_uncertainty_and_no_adaptation_when_checker_breaks():
    text = "因为两边同时加了三，所以两边的差不变。"
    raw = dict(kind="reason",evidence=text,check="consistent",related=True)
    d,f = u.assess(Assessor(None),text,"feedback",raw,
        [dict(role="assistant",content="请说说依据。",move="probe")],(),"math","explain")
    assert d.reflection == "none" and f.judgment == "uncertain"
    assert inspect(text,dict(raw,basis="两边同时加了三",check="unknown"))[1].judgment == "uncertain"


def test_tools_are_bounded_and_cannot_certify_reasoning():
    assert dispatch("arithmetic","19−13=7。60%+35%−80%=15%。2.1-2.3=-0.2").checks == (False,True,True)
    for value in ("x+1=3", "“3+2=4”", "1,000+1=1001", "2+2=4米", "1/3+1/3≈0.67",
                  "9"*50000 + "+8=2", "错例：2+2=9。"):
        assert not dispatch("arithmetic",value).checks
    with pytest.raises(ValueError):
        dispatch("shell","command")
    text = "我算得如下。19−13=7。"
    raw = dict(kind="attempt",evidence="19−13=7",check="consistent",related=False)
    _,f,r,_,_ = inspect(text, raw)
    assert f.judgment == "conflict" and {"arithmetic","counterexample"} <= set(r["tools"])
    assert inspect(text.replace("7","6"),dict(raw, evidence="19−13=6"))[1].judgment == "attempt"


def test_corpus_routing_covers_every_card_and_does_not_force_philosophy():
    seen = set()
    for skill in ed.SKILLS.values():
        for text in ("数学", "上次", "不要保存", "你刚才的依据是什么", "我不同意"):
            cards = ed._materials(skill,text,u.Finding(),"feedback",True)
            assert len({ed.CARDS[key]["thinker"] for key in cards}) == 2
            seen.update(cards)
    assert seen == set(ed.CARDS)
    r = inspect("我不同意你刚才的说法。")[2]
    assert r["skill"] == "challenge" and "weil_force" in r["cards"]


@pytest.mark.parametrize("question,broken,good",[
    ("你是谁？","我是薇依。","我是人工智能教师 Émile Novis。"),
    ("请计算。","19−13=7","19−13=6"),
    ("角度怎样比较？","先看。再算。","请你先比较两个角的大小。")])
def test_invalid_chinese_role_or_sum_must_be_redrafted(question,broken,good):
    class Draft:
        def __init__(self,values):
            self.values = iter(values)
        def chat(self, **kwargs):
            return next(self.values)
    msg = Messages("课堂","{}",{"layers":[]})
    assert respond(Draft([broken,good]),msg,question) == good
    assert msg.trace["language_control"]["revised"]
    with pytest.raises(FormatError):
        respond(Draft([broken]*3),msg,question)


def test_preserve_learner_language_and_formulae():
    for value in ("原句：先看。再算。", "“先看。再算。”是两句指令。", "$先看。再算。$", "Oui."):
        assert not prose_issue(value,"请分析。")
    assert not prose_issue("先看。再算。", "逐字复述。")
