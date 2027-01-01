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


def test_multi_part_limits_and_no_phantom_citations():
    assert answer("先说已知条件，另请用一句话核对速度。", "没有原题。速度为零。") == "没有原题。速度为零。"
    assert answer("请用三句说明", "前言。甲。乙。丙。", "甲。乙。丙。") == "甲。乙。丙。"
    assert answer("电流呢", "串联电流相等[3]。", "串联电流相等。") == "串联电流相等。"


def test_summary_cannot_copy_the_teachers_answer_as_student_testimony():
    from services.live_classroom import study_note
    model = Replies("学生问平均速度，没有独立作答。")
    result = study_note(model, "平均速度怎么算？", "教师的私有示范答案", "physics")
    assert result and "教师的私有示范答案" not in str(model.calls)


def test_first_clause_limit_does_not_silence_the_second_task():
    q="先用一句话说明假设，然后推导结论。"
    assert 'length' not in turn_preferences(q)
    assert answer(q, '只有第一句话。', '假设。推导。') == '假设。推导。'


def test_truncated_response_does_not_block_other_learners(monkeypatch):
    import io
    from llm_api import OpenAICompatModelAPI, ModelOutputError
    from llm_adapter import AdapterLLM
    from services.turn_runtime import receipts
    api=OpenAICompatModelAPI('fixture','https://api.deepseek.com/v1','deepseek-flash')
    adapter=AdapterLLM(api)
    parts=iter([b'{"choices":[{"finish_reason":"length","message":{"content":"partial"}}]}',
                b'{"choices":[{"finish_reason":"stop","message":{"content":"ok"}}]}'])
    monkeypatch.setattr(api,'_send',lambda req:io.BytesIO(next(parts)))
    token=receipts.set([])
    try:
        with pytest.raises(ModelOutputError):
            adapter.chat('classroom', [{'role':'user','content':'one'}])
        assert adapter.chat('classroom',[{'role':'user','content':'two'}])=='ok'
    finally:
        receipts.reset(token)


def test_probe_does_not_presuppose_the_mistake_is_true():
    ask = "先验能省略吗？请只问一个问题，不给答案。"
    neutral = "为了比较两条路径的机会，需要考虑哪些信息？"
    assert answer(ask, "为什么先验不需要参与比较？", neutral) == neutral
    assert answer("解释为什么要加权。", "为何要加权，取决于抽取方式。") == "为何要加权，取决于抽取方式。"


def test_sampling_order_does_not_request_a_new_sampling_protocol():
    q = "固定同一只盒子，放回再取。调换顺序呢？"
    result = "两种顺序的概率相同。"
    assert answer(q, result+"如果不放回，交换顺序会影响结果。", result) == result
    both = "均匀抽取时，放回和不放回的两种方案各自都可交换。"
    assert answer(q+"也与不放回的方案比较。", both) == both
    assert answer("不放回再取，概率如何变化？", "不放回时，第二次的分母减一。") == "不放回时，第二次的分母减一。"


def test_single_example_follows_the_students_scope():
    request = "为什么导数为零不一定有极值？用一个简单的例子说明。"
    good = "立方函数在零处的导数为零，左侧函数值小于零，右侧函数值大于零，所以原点不是极值点。"
    extra = "第二个例子是平方函数。"
    assert answer(request, good + extra, good) == good
    assert answer(request, good + "你能再举一个例子吗？", good) == good
    assert answer(request, good + "极值需要导数在这一点附近改变符号。", good) == good
    assert answer("分别举一个例子。", good + extra) == good + extra
    assert answer("用一个例子说明，再问我一个问题。", good + "还有其他情况吗？") == good + "还有其他情况吗？"
