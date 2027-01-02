import json
from types import SimpleNamespace
import pytest

from services import learner_memory as memory
from services.chinese_usage import listening_issue
from services.dialogue_strategy import select
from services.response_scope import boundaries
from services.teacher_conversation import reply
from services.tutorial_response import respond
from services.understanding import _located, assess


class Stub:
    def __init__(self, result):
        self.result = result
    def chat(self, **kwargs):
        self.payload = json.loads(kwargs["messages"][0]["content"])
        return self.result


@pytest.mark.parametrize("request_text",[
    "上次那道数学概率题，我最后补充了什么条件？请只复述那项条件和具体数值，不要计算答案。",
    "先不要告诉我结论。只列出题设中的已知量。",
    "还原我刚刚补充的数值，先别求解。"])
def test_reserve_result_does_not_require_question(request_text):
    assert memory.turn_preferences(request_text)["interaction"]=="reserve"
    assert boundaries(request_text).recall_facts
    p = SimpleNamespace(system="课堂", user="{}", trace={"layers":[]})
    assert respond(Stub("你补充的条件是合格率为80%。"),p,request_text).endswith("80%。")


def test_latest_instruction_and_quotes():
    assert not boundaries("翻译‘不要计算答案’。").defer_solution
    assert not boundaries("别直接告诉我答案。现在改为直接给出结果。").defer_solution
    assert memory.turn_preferences("只问我一个问题，不要说出答案。")["interaction"]=="ask"
    assert boundaries("我能用画图的方法自己检查吗？").self_check


def test_dont_evaluate_changed_conditions():
    q="我写错了。边长改成6厘米。先别计算，请记住这个更正。"
    assert assess(None,q,"feedback",None,[],[],"math","explain")[1].judgment=="unobserved"
    assert not boundaries("只更正题设，先别算，因为我发现原式中有两个负号，所以结果为正。").premise_only
    assert _located({"basis":"s2","evidence":"s1"},["第一段","第二段"])=={"evidence":"第一段","basis":"第二段"}


def test_comparing_is_not_asking_for_corrections():
    p=SimpleNamespace(self_description="每次纠正一个问题", questionnaire_answers={})
    assert select(p,"french","language","两种说法有什么区别？别替我写整段。",{})==""
    assert select(p,"french","language","我刚才说得对吗？",{})=="one_change"


def test_scene_cannot_be_invented_or_contain_contacts():
    m=Stub('{"原句":"Je voudrais du pain.","场景":["餐厅","面包店","学校地址","我家"]}')
    q="去面包店，我说 Je voudrais du pain. 这样礼貌吗？"
    assert memory.extract_study_note(m,q,"french","language")=="原句：Je voudrais du pain.；场景：面包店"
    assert "场景" not in memory.extract_study_note(m,"我家和学校地址。","french","language")


def test_foreign_sentence_survives_following_advice():
    q="我写成 Je vois le. 因为名词放在后面，我觉得代词也不用换位置。能提醒我看哪里吗？"
    e=memory.submission_evidence(Stub('{"excerpts":[0]}'),q,"french","language")
    assert e and e["excerpts"]==["我写成 Je vois le."]


def test_do_not_turn_self_reproach_into_a_verdict():
    assert listening_issue("那句话你说得太重。","我有点后悔，担心昨天说得太重了。")


def test_near_duplicate_introduction_is_rewritten_before_delivery():
    from unittest.mock import Mock
    a="我是爱弥儿，一位人工智能教师。我会和你一起检查解题过程，看看哪些条件能够支持你的判断。"
    shorter="我是爱弥儿，一名人工智能教师。"
    model=Mock()
    model.chat.side_effect=[a.replace("一起","共同"), shorter]
    history=[dict(role="user", content="你是谁？"), dict(role="assistant", content=a)]
    text, audit = reply(model, "introduction", "你是谁啊？", history)
    assert text == shorter
    assert audit["revised"] and model.chat.call_count == 2
