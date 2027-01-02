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


def test_learner_subject_only_for_the_actual_greeting():
    draft = "你好！今天想从什么问题开始学习？"
    answer, control = reply(Drafts(draft), "conversation", "你好", [])
    assert answer == "你好！今天你想从什么问题开始学习？" and control["revised"]
    assert proofread(draft, "分析语法")[0] == draft
    assert proofread("“"+draft+"”", "你好", opening=True)[0] == "“"+draft+"”"
    assert proofread(answer, "你好", opening=True)[0] == answer
    assert proofread("接下来想复习哪一章？", "你好", opening=True)[0] == "接下来你想复习哪一章？"


def test_only_editorial_retries_recover_from_an_outage():
    class Flaky:
        def __init__(self, first=None):
            self.first = first
        def chat(self, **kwargs):
            if self.first:
                text, self.first = self.first, None
                return text
            raise TimeoutError()
    draft = "你好。今天想从哪里开始？"
    assert reply(Flaky(draft), "conversation", "你好", [])[0] == draft
    with pytest.raises(TimeoutError):
        reply(Flaky("我是真人。"), "conversation", "你好", [])
    original = "我每次看书时都在想着昨天同学和我说的那句话。"
    model = Flaky(original.replace("我","你"))
    assert generate(lambda *a,**k: model.chat(), None, original, [])["content"] == original.replace("我","你")


def test_denial_and_positive_promise_in_separate_clauses():
    good = "目前不支持语音消息，你可以发图片或用文字提问。"
    for wrong in ("你可以上传音频文件，我能帮你练习发音。",
                  "我不能接听电话，但支持上传音频文件来练习发音。"):
        assert reply(Drafts(wrong, good),"capability","你有哪些功能",[])[0] == good


def test_multi_sentence_review():
    text = "请把镜头从砝码上移开。把注意力从自己身上移开。"
    assert expression_review(text, "物理课").category == "meaning"
    student = "我坐下来读书，读了两三页才发现一直在想昨天和朋友说过的话。先听我说，别急着教我方法。"
    assert expression_review("好。你坐下来读书，读了两三页，才发现自己一直在想昨天和朋友说过的话。", student, listening=True)
    assert expression_review("这件事确实会让你坐不住。", student, listening=True).category == "cause"


def test_request_to_write_a_question_is_not_a_request_to_answer_it():
    from services.chinese_expression import communication_goal
    question = "我想问同学哪条线是法线。帮我写一句话。"
    assert "问句" in communication_goal(question)
    assert not communication_goal("请问哪条线是法线？")
    assert "教师" in communication_goal("你所说的倾听是什么意思？")
    model = Drafts('{"issue":"none","quote":""}')
    review(model,Scope(question,(),"",()),"哪条线是法线？")
    assert "说话者" in model.calls[0]["system"]


@pytest.mark.parametrize("unsupported", [
    "你可以在个人画像中开启学习摘要，并设定有效期限和条数上限。",
    "我能帮你学习，网站可以保存90天的学习摘要。",
    "你可以使用学习摘要，最多保存20条。",
])
def test_memory_policy_is_not_a_user_setting(unsupported):
    truth = "你可以自行开启学习摘要。系统最多保留最近30天内的12条摘要。你不能自行设定保存期限。"
    model = Drafts(unsupported, truth)
    assert reply(model, "capability", "你能做什么", [])[0] == truth
    assert "30天" in model.calls[1]["system"]


def test_unrelated_quantities_are_not_retention_limits():
    valid = "我能和你一起制定7天的复习计划。你也可以在个人画像中开启学习摘要。"
    assert reply(Drafts(valid), "capability", "你能做什么", [])[0] == valid


@pytest.mark.parametrize("question", [
    "你说的注意力机制是怎样实现的？", "你说的注意事项是什么？",
    "你说我做这道题时该注意什么？", "怎么防止自己读书时注意力涣散？",
])
def test_no_teacher_lecture_when_asking_about_another_kind_of_attention(question):
    from services.educator_corpus import teaching_reference
    assert teaching_reference(question) is None


def test_teacher_question_uses_the_same_principle_in_writing_and_review():
    from services.chinese_expression import communication_goal
    from services.educator_corpus import CARDS
    question = "你强调的倾听是什么意思？"
    principle = CARDS["weil_attention"]["principle"]
    assert principle in communication_goal(question)
    model = Drafts('{"issue":"none","quote":""}')
    review(model,Scope(question,(),"",()),"我会听你怎样解释自己的判断。")
    assert principle in model.calls[0]["system"]


def test_advice_on_redundancy_and_premature_closure_is_not_a_rewrite():
    assert expression_review("我核对你的理由依据。", "你是谁").category == "redundancy"
    assert expression_review("你说完了。", "我还没想好。", listening=True).category == "register"
    assert not expression_review("等你说完了，我们再一起讨论。", "让我自己讲", listening=True)
