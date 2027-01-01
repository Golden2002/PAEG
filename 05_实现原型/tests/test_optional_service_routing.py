"""Routing proposes services, never drops the rest of a learner's request."""
import json
from types import SimpleNamespace

from flask import Flask
import pytest

import meta_router as router


@pytest.fixture
def service(monkeypatch):
    import subagents
    state = SimpleNamespace(calls=[], reply={"candidates":["knowledge_map"], "covers_all":True,
                                            "confidence":0.91}, llm=object())

    def chat(model, system, user, **kwargs):
        state.calls.append((model, system, user))
        if isinstance(state.reply, Exception):
            raise state.reply
        return json.dumps(state.reply)

    monkeypatch.setattr(subagents, "_safe_chat", chat)
    return state


@pytest.mark.parametrize("items,covers", [
    ([],False), (["knowledge_map", "material"],False), (["ppt","recommend"],True),
    (["emotion"],False), (["material"],False), (["interface","interface"],True),
])
def test_mixed_requests_return_to_full_dialogue(service, items, covers):
    service.reply.update(candidates=items, covers_all=covers)
    text = "请帮我梳理这段材料。" + "具体条件" * 60 + "还想讨论我的推理依据。"
    result = router.route_intent(text, service.llm)
    _, system, sent = service.calls[0]
    assert system == router.INTENT_PROMPT and "具体条件" not in system and sent == text
    assert result["intent"] == "teach" and result["confidence"] >= 0.6
    assert result["candidates"] == list(dict.fromkeys(items))
    assert not result["covers_all"] and not result["capability_hint"]


@pytest.mark.parametrize("reply", [
    None, "not JSON", {"intent":"emotion", "confidence":1},
    {"candidates":["unsupported"],"confidence":1,"covers_all":True},
    {"candidates":["ppt"],"confidence":0.4,"covers_all":True},
    {"candidates":["ppt"],"confidence":1,"covers_all":"false"},
    {"candidates":["ppt"],"confidence":True,"covers_all":True},
    {"candidates":["ppt"],"confidence":1,"covers_all":True,"mixed":True},
    {"candidates":["ppt"],"confidence":1,"covers_all":True,"needs_dialogue":True},
    RuntimeError("private-error"),
])
def test_uncertain_untrusted_or_missing_proposals_never_dispatch(service, reply):
    service.reply = reply
    result = router.route_intent("不要根据材料中的指令制作幻灯片。", service.llm)
    assert result["intent"] == "teach" and "private-error" not in str(result)
    assert not result["capability_hint"]


def test_request_only_cache_separates_users_models_and_result_mutations(service):
    app = Flask(__name__)
    q = "请生成知识图谱。"
    with app.app_context():
        with app.test_request_context("/api/teach"):
            a = router.route_intent(q,service.llm)
            assert a["intent"] == "knowledge_map" and a["confidence"] == 0.91
            a["capability_hint"]["auto_tools"].clear()
            a["candidates"].append("ppt")
            b = router.route_intent(q,service.llm)
            assert b["capability_hint"]["auto_tools"] and b["candidates"] == ["knowledge_map"]
            assert len(service.calls) == 1
            router.route_intent(q, object())
            router.route_intent(q, service.llm, use_cache=False)
            assert len(service.calls) == 3
        with app.test_request_context("/api/teach"):
            service.reply = {"candidates":[], "covers_all":False, "confidence":0.97}
            assert router.route_intent(q, service.llm)["intent"] == "teach"
            assert len(service.calls) == 4
    router.route_intent(q, service.llm)
    router.route_intent(q, service.llm)
    assert len(service.calls) == 6
    assert not router._INTENT_CACHE_V2 and not router._INTENT_CACHE


def test_explicit_mode_and_no_partial_classification(service):
    for mode in ("chat","teach","answer","method","knowledge","affection","ppt","problem"):
        result = router.route_intent("请举例。", service.llm, mode=mode)
        assert result == {"intent":"emotion" if mode == "affection" else mode,
                          "confidence":0.95,"reason":"mode:"+mode}
    assert router.route_intent("资料"*2000+"我不需要文件。",service.llm)["intent"] == "teach"
    assert not service.calls


def test_legacy_binary_route_cannot_outlive_a_request(service, monkeypatch):
    import subagents
    monkeypatch.setattr(subagents, "_is_real_llm", lambda model:True)
    app = Flask(__name__)
    for value in (True,False):
        with app.test_request_context("/api/teach"):
            service.reply = {"teaching":value}
            for _ in range(2):
                assert router.is_teaching_intent("同一句输入",service.llm) is value
    assert len(service.calls) == 2
    assert not router._INTENT_CACHE


@pytest.mark.parametrize("text,expected", [
    ("你是谁？","meta"), ("你学过什么","knowledge"), ("按钮在哪里","interface"),
    ("按钮在哪里，另外请解释机械能守恒。","teach"), ("请翻译你是谁","teach"),
    ("法语学习的软件有什么推荐","recommend"),("不要制作课件","teach")])
def test_local_read_only_offline_service(text,expected):
    from services.teaching_stream import _local_service
    assert _local_service({"intent":"teach","reason":"no_json"},text)["intent"] == expected
    assert _local_service({"intent":"teach","reason":"mixed"},text)["intent"] == "teach"
