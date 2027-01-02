"""Decision boundaries. No public hold-out items are used here."""
import json

import pytest
from services.discourse import Frame, NO_INFERENCE, NO_PRESSURE
from services.evidence_review import Scope
from services.formative import wants_space
from services.listening import generate
from services.prompt_layers import Messages
from services.teacher_conversation import reply
from services.teaching_language import proofread
from services.tutorial_response import respond
from test_chinese_expression import Drafts


@pytest.mark.parametrize("text",["我们来想一想。","你可以试着去图书馆借一本。"])
def test_no_coercive_or_ill_formed_edit(text):
    assert proofread(text, "")[0] == text


def test_facts_are_selected_by_need():
    short = "我能和你练习法语。"
    model = Drafts(short)
    assert reply(model,"capability","你能做什么",[])[0] == short
    model = Drafts("你提出一个猜想时，我会先听听你有哪些依据。")
    reply(model, "introduction", "你是怎样的老师", [])
    assert "署名" not in model.calls[0]["system"]
    model = Drafts("我会帮你检查计算过程。")
    reply(model,"capability","你有什么功能",[{"role":"user","content":"你能做什么"},
                                             {"role":"assistant","content":short}])
    assert "30天" not in model.calls[0]["system"]


@pytest.mark.parametrize("student", ["我抄了两页笔记。","我一点也不紧张。","同桌说他很紧张。",
                                     "老师说我很紧张。","我写的是“我很紧张”。","我以前很紧张。","我紧张吗？"])
def test_reported_denied_past_or_uncertain_does_not_support_assertion(student):
    frame = Frame.from_history(student,[dict(role="assistant",content="你很紧张。")])
    assert frame.boundary("你其实很紧张。") == NO_INFERENCE
    assert frame.boundary("你是因为紧张才没做完吗？") == NO_INFERENCE


def test_grounded_acknowledgement_and_open_question():
    frame = Frame("我的确有点紧张。")
    assert not frame.boundary("你说你有点紧张。")
    assert not frame.boundary("这次发生了什么？")
    frame = Frame.from_history("接着说刚才的事。",[dict(role="user",content="我很紧张。")])
    assert not frame.boundary("你刚才说你很紧张。")
    assert frame.boundary("你此刻依然很紧张。")


def test_quiet_is_not_an_immutable_trait():
    assert Frame("不用再问我。").boundary("请接着说。") == NO_PRESSURE
    assert not Frame("我刚才只想说说，现在请你给我建议。").quiet
    assert not Frame("她说“我不想再聊了”。这句话怎么翻译？").quiet
    assert not Frame.from_history("你可以问我了。",[dict(role="user",content="先别问。")]).quiet


@pytest.mark.parametrize("utterance,expected",[
    ("等一下，我先自己想想怎么解。",True),("让我自己先试一试。",True),
    ("我想自己找答案。",True),("他希望我自己试一下。",False),
    ("我想自己找答案，请给我一点提示。",False),("我自己试过了，怎么做？",False)])
def test_turn_ownership(utterance,expected):
    assert wants_space(utterance) is expected


def test_second_draft_cannot_add_a_feeling():
    drafts = iter(["你说完了。","原来你害怕读不懂。"])
    result = generate(lambda *a,**k:next(drafts), None, "昨天我把书合上了。", [])
    assert result is None or "害怕" not in result["content"]


def test_listening_semantic_audit_is_separate_and_source_limited():
    drafts = iter(["你其实想得到所有人的认可。","谢谢你愿意告诉我这件事。"])
    model = Drafts('{"issue":"attribution","quote":"想得到所有人的认可"}')
    result = generate(lambda *a,**k:next(drafts), model, "我交了作业。",
                      [dict(role="assistant",content="PRIVATE_OLD_DRAFT"),dict(role="user",content="周一上课。")])
    assert result["content"].startswith("谢谢你")
    evidence = json.loads(model.calls[0]["messages"][0]["content"])
    assert evidence["student_turns"] == ["周一上课。","我交了作业。"]
    assert "PRIVATE_OLD_DRAFT" not in str(evidence)


def test_context_preserves_explicit_restatement():
    line = "这一次只需要说明记录中的质量有没有发生变化。"
    assert Frame("接下来呢？",line).editorial(line)
    assert not Frame("再说一遍。",line).editorial(line)
    assert not Frame("请引用原话。",line).editorial("“"+line+"”")
    assert not Frame("还要继续吗？",line).editorial("$a+b=c$")


def run_lesson(q,*tail):
    first = "正方形有四条边。换句话说，它共有四条边。"
    model = Drafts(first,'{"issue":"surplus","quote":"换句话说，它共有四条边。"}',*tail)
    msg = Messages("课堂","{}",{"layers":[]},evidence_scope=Scope(q,(),"",()))
    return respond(model,msg,q),len(model.calls),msg.trace


def test_optional_shortening_must_pass_the_same_factual_checks():
    actual,calls,trace = run_lesson("正方形有几条边？","正方形有三条边。",
                                  '{"issue":"incorrect","quote":"三条边"}')
    assert calls==4 and "三条边" not in actual and "四条边" in actual
    assert trace["evidence_review"]["status"] == "passed"
    good = "正方形有四条边。"
    assert run_lesson("正方形有几条边？",good,'{"issue":"none","quote":""}')[0] == good
    assert run_lesson("请换个说法再说一遍。")[1]==2
