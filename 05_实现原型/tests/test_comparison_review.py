"""Arithmetic witnesses and sentence counts have a limited scope."""
import pytest
from services.evidence_review import Scope
from services.prompt_layers import Messages
from services.relative_change import checks
from services.tutorial_response import respond
from test_chinese_expression import Drafts


def test_bidirectional_check_uses_student_input_only():
    current = "如果互换，百分数怎么变？"
    history = (dict(role="学生发言",text="先有96件，后来有72件。"),
               dict(role="教师答复",text="80件和90件相差10件。"))
    scope = Scope(current, history, "99件，101件", ())
    hint = checks(scope)
    assert "-25%" in hint and "100/3%" in hint and "90" not in hint and "101" not in hint
    assert not checks(Scope(current,history[1:],"",()))
    model = Drafts("减少四分之一。",'{"issue":"none","quote":""}')
    msg = Messages("课堂","{}",{"layers":[]},evidence_scope=scope)
    respond(model,msg,current)
    assert len(model.calls)==2 and all(hint in call["system"] for call in model.calls)


@pytest.mark.parametrize("question", [
    "速度从0变为3，变化率是多少？","把这句话译成英语，56和45。","原数6、7、8，增幅呢？",
    "销售额从-30变为50，增幅？","17/40和2/3化为百分数。","变化率从30%到60%。"])
def test_ambiguous_numbers_do_not_become_premises(question):
    assert not checks(Scope(question,(),"",()))


def test_line_of_dialogue_does_not_constrain_whole_response():
    model = Drafts("Bonjour !\nJe viens de Lyon.\nde 表示来源。")
    prompt = Messages("课堂","{}",{"layers":[],"learning_intent":"language"})
    q = "先写一句问候。再让她说一句她来自里昂。这里为什么用 de？"
    assert "表示来源" in respond(model,prompt,q)
    assert len(model.calls)==1


def test_decimal_comparison():
    hint = checks(Scope("从1.5千克增加到2.1千克，增长率是40%吗？",(),"",()))
    assert "40%" in hint and "-200/7%" in hint
