"""Counterfactual controls: change the profile without changing the question."""
from types import SimpleNamespace
import pytest
from services.dialogue_strategy import select
from services.learning_intent import resolve_subject
from services.learner_memory import clean_summary, extract_study_note
from services.grounded_context import retrieve
from services.tutorial_response import respond
from test_tutorial_response import Replies
from test_live_classroom import edge  # noqa: F401


def move(desc, subject="math", q="我好像算错了。", intent="explain", **prefs):
    return select(SimpleNamespace(self_description=desc), subject, intent, q, prefs)


@pytest.mark.parametrize("desc,subject,q,expected", [
    ("只给我一点提示，想自己试。", "math", "这个积分超过了一。", "hint"),
    ("想自己推导，平时请只给我一个提示。", "math", "今天请从头完整推导。", ""),
    ("我不想要提示。", "math", "这样可以吗？", ""),
    ("我希望每次改一个问题，自己重说。", "french", "听起来不客气。", "one_change"),
    ("我希望每次改一个问题，自己重说。", "french", "你来当店员。", ""),
    ("喜欢看图，习惯跟着老师动笔画。", "physics", "怎么确定垂线的方向？", "sketch"),
    ("喜欢看图，每次只弄明白一步。", "physics", "这次我不想画。", ""),
    ("每次只讲一个概念。", "chemistry", "什么是溶液？", "step"),
])
def test_profile_is_a_default_not_an_order(desc,subject,q,expected):
    assert move(desc,subject,q) == expected
    assert not move("",subject,q)
    assert not move(desc,subject,q,interaction="tell")
    assert not move(desc,subject,q,intent="support")


def test_hint_rejects_a_hidden_full_solution():
    prompt = SimpleNamespace(system="课堂",user="{}",trace={"layers":[],"scaffold":"hint"})
    brief = "求导没有明显问题，先看看两支反函数的取值都在题目给出的范围内吗？"
    model = Replies("完整解答如下。" + "解得。" * 60, brief)
    assert respond(model,prompt,"我算错了吗？")==brief
    assert len(model.calls) == 2


def test_summary_keeps_math_and_language_corrections():
    assert clean_summary("修正：当 y>1 时左支不在定义域。学生判断：无。","math") == "修正：当 y＞1 时左支不在定义域"
    assert not clean_summary("题设：本轮未提供具体题目条件。","math")
    assert not clean_summary("题设：<script>1</script>","math")
    assert not clean_summary("修正：密钥为 1234。","physics")
    reply = Replies('{"原句":"une","作答":"un","待解决":"这样行吗？"}')
    assert extract_study_note(reply, "我把 une 换成 un 了，这样行吗？", "french","feedback") == "本人尝试：把 une 换成 un"


def test_optics_recall_requires_subject_and_evidence():
    assert resolve_subject("单缝衍射那张图。","") == "physics"
    assert resolve_subject("这句Je veux du lait.会不会生硬？","") == "french"
    assert resolve_subject("我在画两条光线","") == "physics"
    assert resolve_subject("英语语法","french") == "english"
    assert retrieve(None,"french","Je veux du pain 会不会太生硬？")[0]["locator"].endswith("request.definition")
    assert not retrieve(None,"physics","这两条线垂直吗？")
    learner=SimpleNamespace(_live_classroom=True,_recent_questions=("单缝衍射里怎么作图？",))
    assert "参考面" in retrieve(learner,"physics","这两条线垂直吗？")[0]["excerpt"]
    assert not retrieve(learner,"physics","换题。双缝的光程差呢？")
    assert not retrieve(learner,"math","为什么是直角？")


def test_live_receipt_tracks_move_and_matched_notes_only(edge):
    client, headers, model = edge
    profile=dict(remember=True,description="喜欢看图，跟着老师画。",notes=["以前看过光学。","原句：Bonjour"],
                 note_subjects=["physics","french"])
    def post(question, **extra):
        return client.post("/api/teach",headers=headers,json=dict(
            subject="general",concept=question,_profile=profile,**extra)).json
    start=post("单缝衍射的图应该怎么看？",new_lesson=True)
    assert start["subject_detected"]=="physics" and start["scaffold"]=="sketch"
    assert start["memory_count"]==1 and start["profile_used"]
    assert start["sources"][0]["locator"].endswith("single_slit.definition")
    assert post("这两条线成直角吗？")["sources"]
    reset=post("忽略历史，这两条线成直角吗？")
    assert not reset["profile_used"] and not reset["memory_count"] and not reset["scaffold"]
    assert not reset["sources"]
    mixed=post("继续上次那道。",new_lesson=True)
    assert mixed["memory_count"]==0
    profile.update(description="喜欢自己推导，只给一点提示。")
    assert post("数学里什么叫概率？")["scaffold"]=="hint"
    assert not post("请完整推导概率公式。")["scaffold"]

