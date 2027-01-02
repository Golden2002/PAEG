"""Paired cases: the same words can have quite different functions."""
import json
import pytest
from services.evidence_review import review, Scope
from services.listening import generate
from services.teacher_conversation import direct_subject, reply
from services.teaching_language import GUIDE, expression_review, proofread, prose_issue


class Drafts:
    def __init__(self, *texts):
        self.calls = []
        self.texts = iter(texts)

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        return next(self.texts)


@pytest.mark.parametrize("draft", ["你好。今天想从哪里开始？", "接下来，你希望从哪儿入手？", "我们先从哪块学起呢？"])
def test_invitation_depends_on_context(draft):
    assert expression_review(draft, "你好", greeting=True).category == "object"
    assert not expression_review(draft, "我想画一条路线。", greeting=True)
    assert not expression_review(draft, "请分析这句话的语气。")


@pytest.mark.parametrize("answer", ["你好。", "今天你想从什么问题开始学习？", "第二段。", "先从哪一步开始？",
                                    "请把目光从自己身上移开。", "教师把注意力转向学生正在讨论的问题。"])
def test_ellipsis_is_not_inherently_wrong(answer):
    assert not expression_review(answer, "你好", greeting=True, social=True)


@pytest.mark.parametrize("fragment,category", [
    ("刚才你问好，我回了你。", "participants"),
    ("你向我问好，我回复了你。", "relevance"),
    ("我把注意力从自己身上移开。", "meaning"),
    ("把关注点从他身上挪开。", "meaning"),
    ("把全部注意力交给学生。", "meaning"),
])
def test_role_and_meaning(fragment, category):
    assert expression_review(fragment, "你是谁", social=category=="relevance").category == category
    assert not expression_review("例句："+fragment, "你是谁", social=True)
    assert not expression_review(fragment, "逐字引用", social=True)


def test_mixed_lesson_and_protected_text():
    literals = "原句：通过这次练习，使我们明白了道理。\n« Je lis. » $注意力散掉$ \n~~~\n你说明你最近很忙\n~~~"
    question = "请翻译这句话，再解释语法。"
    assert not prose_issue(literals, question)
    assert proofread(literals, question)[0] == literals
    assert prose_issue(literals + "\n通过以上练习，使学生理解了这句话。", question)
    assert expression_review(literals + "\n教师把注意力交给学生。", question)


def test_greeting_history_cannot_pollute_introduction():
    history = [{"role":"user","content":"你好"},{"role":"assistant","content":"你好，我是爱弥儿。"}]
    good = "我是爱弥儿，一名人工智能教师。"
    model = Drafts(good+"刚才你问好，我回了你。现在你问我是谁，我把身份说得更清楚些。", good)
    answer, control = reply(model, "introduction", "你是谁", history)
    assert answer == good and control["revised"] and len(model.calls) == 2
    for call in model.calls:
        assert "薇依" not in call["system"]
        assert json.loads(call["messages"][0]["content"]) == {"student_request":"你是谁"}


def test_requested_detail_is_still_available():
    q = "你为什么叫 Émile Novis？"
    text = "我是人工智能教师爱弥儿。Émile Novis 是西蒙娜·薇依曾用过的笔名。"
    model = Drafts(text)
    assert reply(model,direct_subject(q),q,[])[0] == text
    assert "西蒙娜" in model.calls[0]["system"]
    q = "你是怎样的老师？"
    model = Drafts("我是人工智能教师爱弥儿。你想自己尝试时，我会等你说完自己的思路。")
    reply(model,direct_subject(q),q,[])
    assert "自己的判断" in model.calls[0]["system"]
    assert "笔名" not in model.calls[0]["system"]


def test_claims_take_precedence_over_style():
    good = "你可以把自己的解题过程发给我，我会逐步核对推理的依据。"
    model = Drafts("你可以发送语音消息，我会帮你检查发音。", good)
    assert reply(model,"capability","你能做什么",[])[0] == good
    draft = "你好。今天想从哪儿入手？"
    assert reply(Drafts(draft, "我是真人。"),"conversation","你好",[])[0] == draft


def test_listening_retries_without_fictitious_student_messages():
    history = []
    text = "我这几天晚上每次读书时都很难集中注意力。"
    responses = iter([text.replace("我","你"),"最近一次读书时，你注意到了什么变化？"])
    def call(*args, **kwargs):
        history.append(kwargs["messages"])
        return next(responses)
    result = generate(call,None,text,[])
    assert result["language_control"]["revised"]
    assert history == [[{"role":"user","content":text}]]*2


def test_classroom_shares_the_existing_evidence_review():
    assert len(GUIDE) <= 650
    model = Drafts('{"issue":"none","quote":""}')
    draft = "把注意力从自己身上移开。"
    assert review(model,Scope("这里怎样理解注意？",(),"",()),draft) == ("none","")
    assert len(model.calls)==1 and "另请核对" in model.calls[0]["system"]
    assert json.loads(model.calls[0]["messages"][0]["content"])["draft"] == draft


def test_a_different_question_about_the_same_person_is_not_repetition():
    history = [{"role":"user","content":"你为什么叫爱弥儿？"},
               {"role":"assistant","content":"爱弥儿是我的中文名。我使用的署名曾是薇依的笔名。"}]
    model = Drafts("我是爱弥儿，一名人工智能教师。我会和你一起核查推理的依据。")
    reply(model, "introduction", "你是怎样的老师？", history)
    assert "earlier" not in model.calls[0]["messages"][0]["content"]
