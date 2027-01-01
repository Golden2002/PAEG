"""The knowledge graph describes topics, not a learner's achievement."""
import pytest
import subagents
from knowledge_base import KnowledgeBase
from pedagogy import choose_strategy


def diagnose(monkeypatch, question, reply=None, subject="math"):
    monkeypatch.setattr(subagents, "_is_real_llm", lambda model: reply is not None)
    monkeypatch.setattr(subagents, "_safe_reason_chat", lambda *args, **kwargs: reply)
    return subagents.Diagnostor(object(), KnowledgeBase()).run(None, question, subject)


@pytest.mark.parametrize("question", ["导数是什么意思？", "math.calculus.derivative", "derivative"])
def test_unknown_does_not_imply_weak_or_strong(monkeypatch, question):
    result = diagnose(monkeypatch, question)
    assert result["prerequisites_status"] == {
        "math.algebra.quadratic_function": {"mastery": None, "status": "unknown"}
    }
    assert result["identified_gaps"] == []
    assert choose_strategy(None, result, "math")["key"] == "mastery"


@pytest.mark.parametrize("question", ["请继续", "牛顿三定律", "二次函数和导数有什么关系？"])
def test_no_guess_for_unresolved_subject_or_multiple_topics(monkeypatch, question):
    assert diagnose(monkeypatch, question)["prerequisites_status"] == {}


def test_graph_does_not_suppress_targeted_support(monkeypatch):
    result = diagnose(monkeypatch, "导数的变化率我还是分不清。",
                      '{"recommended_depth":"moderate","identified_gaps":["变化率与变化量"]}')
    assert result["diagnosed_by"] == "llm"
    assert result["gaps_status"] == "unverified"
    plan = choose_strategy(None, result, "math")
    assert plan["key"] == "scaffolded"
    assert "停止补讲" in plan["presenter_hint"]


@pytest.mark.parametrize("reply", ["", "{", "[]", '{"recommended_depth":"invalid"}',
                                   '{"recommended_depth":"basic","identified_gaps":[42]}'])
def test_invalid_model_output_is_not_a_diagnosis(monkeypatch, reply):
    result = diagnose(monkeypatch, "导数", reply)
    assert result["diagnosed_by"] == "rule"
    assert result["recommended_depth"] == "moderate"
    assert not result["identified_gaps"]
