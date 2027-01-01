from types import SimpleNamespace
import pytest
from services.tutorial_response import respond, limit
from services.grounded_context import retrieve
from services.learner_memory import turn_preferences


class Replies:
    def __init__(self,*texts):
        self.texts = iter(texts)
        self.calls = []

    def chat(self,**args):
        self.calls.append(args)
        return next(self.texts)


def answer(q,*texts):
    prompt = SimpleNamespace(system="课堂",user='{"student_request":"student"}',trace={"layers":[]})
    return respond(Replies(*texts),prompt,q)


def test_tutoring_constraints():
    ask = "P(甲|红) 是4/5吗？请只问一个问题，不给答案，也别用表格。"
    assert turn_preferences(ask)["interaction"] == "ask"
    question = "看见红球后，所有可能的来源有哪些？"
    assert answer(ask, "答案是4/7。你明白了吗？", question) == question
    with pytest.raises(ValueError):
        answer(ask, "问题一？问题二？", "答案是4/7吗？")
    assert answer("请用三句话纠正。","结果。","甲。乙。丙。") == "甲。乙。丙。"
    assert answer("无需解释，控制在100字以内","一"*101,"短回答") == "短回答"
    assert answer("请讲解",r"末项是 \[3x","补全。") == "补全。"
    assert answer("直接解释，不要提问","你明白吗？","事实。") == "事实。"


@pytest.mark.parametrize("text,cap",[
    ("用100字以内解释",100),("不超过 50 个字",50),("控制在200字。",200),
    ("1/4和3/4相加是多少",None), ("从100米高处抛出",None)])
def test_limits(text,cap):
    assert limit(text)==cap


@pytest.mark.parametrize("text,topic",[
    ("串联电路的灯泡会把电流用掉吗？","series_current"),
    ("平均速度和平均速率的区别是什么？","average_speed"),
    ("做功多就意味着功率大吗？","power"),("欧姆定律是什么？","ohms_law")])
def test_physics_evidence(text,topic):
    ref,=retrieve(None,'physics',text)
    assert topic in ref['locator'] and ref['id'].startswith('K')
    assert retrieve(None,'math',text)==[]
