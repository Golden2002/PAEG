"""The same text can be a student quotation, a real choice or an invented dilemma."""
from services.teaching_language import prose_issue
from services.evidence_review import invented_procedure
from services.tutorial_response import respond
from types import SimpleNamespace

DILEMMA = "你现在卡住的地方，是“不知道它长什么样”，还是“不知道它凭什么能一轮轮转下去”？"


def test_regenerates_instead_of_rewriting_a_student_quote():
    q = "三羧酸循环为什么能反复进行？"
    good = "循环开始时，草酰乙酸与乙酰辅酶A缩合。经过一系列反应，草酰乙酸重新生成，可以参与下一轮反应。"
    drafts = iter([DILEMMA, good])
    model = SimpleNamespace(chat=lambda **kwargs:next(drafts))
    prompt = SimpleNamespace(system="课堂",user="{}",trace={"layers":[]})
    assert respond(model,prompt,q) == good
    assert prose_issue("你是卡在不知道怎么画，还是不懂怎么做？", "如何画辅助线？")
    assert not prose_issue(DILEMMA, "分析语病，引用原句")
    assert not prose_issue("> "+DILEMMA, "请点评这段话")
    assert not prose_issue("这个角是力与位移的夹角，还是力与竖直方向的夹角？", "题目里的角不清楚。")
    assert not prose_issue("可以用水流作类比。", "能否用水流作类比？")


def test_computation_cannot_be_ascribed_to_student_who_only_replied_with_number():
    q = "我只写了最后的结果。我填了168焦耳。"
    assert invented_procedure(q, "你写的24×7=168只适用于同向情形。")
    assert not invented_procedure(q, "若方向相同，则24×7=168。")
    assert not invented_procedure("我写了24×7=168。", "你写的24×7=168需要检查夹角。")
