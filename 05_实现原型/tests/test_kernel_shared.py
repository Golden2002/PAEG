"""Exercise live adapters against a deterministic, network-free teaching provider."""
from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from infra.sessions import SESSIONS
from knowledge_base import KnowledgeBase
from llm_api import MockModelAPI
from paeg import LearnerProfile, PAEG, SessionContext
from services.teaching_kernel import (STAGES, StageError, TeachingKernel, active_guidance,
                                      active_student_input)
from services import teaching_stream
from workflows_hub import WorkflowsHub


def _payload(**extra):
    return {"concept": "什么是熵", "subject": "physics", "grade_level": "high_school",
            "learner_id": "kernel_" + uuid4().hex, "mode": "teach", **extra}


def _stream(client, body):
    resp = client.post("/api/teach/stream", json=body)
    assert resp.status_code == 200
    entries = []
    for block in resp.get_data(as_text=True).strip().split("\n\n"):
        name, payload = block.split("\ndata: ", 1)
        entries.append((name.removeprefix("event: "), json.loads(payload)))
    assert entries[-1][0] == "done", entries
    return entries


@pytest.fixture
def rig(monkeypatch):
    import server
    import subagents
    import observability
    from blueprints import teaching
    from infra import runtime
    from services import course_policy, library

    monkeypatch.setenv("PAEG_PREGEN", "0")
    monkeypatch.setattr(observability, "emit_event_typed", lambda *a, **k: None)
    monkeypatch.setattr(observability, "transcript_append", lambda *a, **k: None)
    monkeypatch.setattr("services.srs_service.build_reminder", lambda *a, **k: "")
    monkeypatch.setattr(library, "collect_all_resources", lambda *a, **kw: {})
    monkeypatch.setattr(subagents, "_is_real_llm", lambda model: False)
    monkeypatch.setattr(course_policy, "guidance", lambda *a: "")
    monkeypatch.setattr("web_search_tool.should_search", lambda *a: False)
    monkeypatch.setattr(teaching_stream, "_handle_keyword_doc", lambda *a: None)
    monkeypatch.setattr(teaching_stream, "_steer_subject", lambda *a, **kw: {})
    monkeypatch.setattr(teaching, "_steer_subject", lambda *a, **kw: {})
    monkeypatch.setattr("meta_router.route_intent", lambda *a, **kw: {"intent": "teach", "confidence": 1.0})
    monkeypatch.setattr("meta_router.classify_topic_relation", lambda *a, **kw: {
        "relation": "followup", "action": "continue_step", "confidence": 1.0})
    core = PAEG(MockModelAPI("示例"), KnowledgeBase(), enable_self_update=False,
                enable_refiner=False, use_agents_config=False)
    core.evolver = None
    monkeypatch.setattr(server, "paeg", core)
    monkeypatch.setattr(server, "llm", core.model)
    monkeypatch.setattr(server, "kb", core.kb)
    monkeypatch.setattr(server, "EVOLVER", None)
    monkeypatch.setattr(teaching, "_paeg", lambda: core)
    monkeypatch.setattr(teaching, "_llm", lambda: core.model)
    monkeypatch.setattr(runtime, "get_paeg", lambda: core)
    monkeypatch.setattr(core.kb, "resolve_node", lambda *a, **kw: {"id": "example"})
    monkeypatch.setattr(core, "_affection_gate_check", lambda *a: (False, False))
    rig = SimpleNamespace(core=core, client=server.app.test_client(), hub=WorkflowsHub(),
                          calls=[], steps=["熵的定义"], score=.82, controls=[], replies=[])
    monkeypatch.setattr(core.planner, "run", lambda **kw: {"steps": [{"topic": x} for x in rig.steps]})
    def present(step, **kw):
        rig.calls.append((step["topic"], active_guidance.get(), active_student_input.get()))
        return {"content": "讲解" + step["topic"], "llm_generated": False}
    def evaluate(step, **kw):
        rig.replies.append(step.get("student_reply"))
        return {"score": rig.score, "ready_to_advance": rig.score >= .7}
    monkeypatch.setattr(core.presenter, "run", present)
    monkeypatch.setattr(core.evaluator, "run", evaluate)
    monkeypatch.setattr(core.presenter, "set_pending_overrides", lambda **kw: rig.controls.append(kw))
    yield rig
    for key in list(SESSIONS):
        if "kernel_" in key:
            SESSIONS.pop(key, None)


def _kernel(core):
    return TeachingKernel(core, SessionContext(LearnerProfile("kernel_local", "学习者", "high_school", 17),
                                               "什么是熵", "physics"))


def test_http_sse_and_graph_really_call_same_states(rig, monkeypatch):
    from services import course_policy
    seen, guides = [], []
    original = TeachingKernel.advance
    def spy(self, stage, **options):
        seen.append((self, stage))
        return original(self, stage, **options)
    def guidance(*args):
        guides.append(args)
        return "先联系微观状态，不预告结论。"
    monkeypatch.setattr(TeachingKernel, "advance", spy)
    monkeypatch.setattr(course_policy, "guidance", guidance)

    synced = rig.client.post("/api/teach", json=_payload())
    assert synced.status_code == 200
    sync = synced.get_json()
    events = _stream(rig.client, _payload())
    sse = dict(events)
    rows = rig.hub.run("teach_minimal", _payload())
    assert all(r.status == "success" for r in rows), rows
    assert [s for _, s in seen] == list(STAGES) * 3
    assert len({kernel for kernel, _ in seen}) == 3
    for kernel, _ in seen[::6]:
        assert kernel.phase == "reflection"
        assert kernel.events == sync["teaching_stages"] == sse["done"]["teaching_stages"]
        assert len(kernel.session.evaluations) == len(kernel.session.history) == 1
    assert sync["presentations"][0]["content"] == sse["presentation"]["content"] == rows[2].value["content"]
    assert sync["summary"]["avg_score"] == sse["summary"]["avg_score"] == rows[5].value["avg_score"] == .82
    assert all(v["evidence_kind"] == "process_estimate" for v in
               (sync["evaluations"][0], sse["evaluation"], rows[3].value, rows[5].value))
    assert guides == [("physics", "什么是熵", "high_school")] * 3
    assert rig.calls == [("熵的定义", "先联系微观状态，不预告结论。", "什么是熵")] * 3
    assert active_guidance.get() == active_student_input.get() == ""


def test_strict_three_steps_resume_at_evaluation_then_close(rig):
    rig.steps = ["定义", "实例", "迁移"]
    body = _payload(interactive=True)
    uid = body["learner_id"]
    token = None
    for index in range(3):
        if token:
            body.update(checkpoint_id=token, concept=f"我会在第{index}步使用刚才的方法。")
        events = _stream(rig.client, body)
        current = dict(events)
        assert current["step"]["topic"] == rig.steps[index]
        assert ("evaluation" in current) == (index > 0)
        assert "reflection" not in current
        assert current["done"]["checkpoint_pending"] is True
        next_token = current["done"]["checkpoint_id"]
        assert current["checkpoint"]["checkpoint_id"] == next_token != token
        state = SESSIONS[f"teach_state_{uid}"]
        assert state["completed_step_ids"] == list(range(1, index+1))
        assert len(SESSIONS.get(f"teach_plan_{uid}", [])) == 2-index
        if token:
            assert rig.client.post("/api/teach/stream", json=body).status_code == 409
        token = next_token
    last = dict(_stream(rig.client, {**body, "checkpoint_id": token, "concept": "继续"}))
    assert last["summary"]["steps_completed"] == 3 and "step" not in last
    assert [e["stage"] for e in last["done"]["teaching_stages"]] == (
        list(STAGES[:2]) + list(STAGES[2:5]) * 3 + ["reflection"])
    assert rig.replies == ["我会在第1步使用刚才的方法。", "我会在第2步使用刚才的方法。", ""]
    assert len(rig.calls) == 3
    assert not teaching_stream.valid_checkpoint({**body, "checkpoint_id": token})
    assert SESSIONS[f"chat_hist_{uid}"][-2]["content"] == "继续"


def test_wrong_user_grade_or_subject_cannot_resume(rig):
    body = _payload(interactive=True)
    response = dict(_stream(rig.client, body))
    data = {**body, "checkpoint_id": response["done"]["checkpoint_id"], "concept": "继续"}
    for changed in ({"subject": "math"}, {"grade_level": "elementary"}, {"learner_id": "kernel_other"}):
        assert rig.client.post("/api/teach/stream", json={**data, **changed}).status_code == 409
    assert len(rig.calls) == 1
    assert teaching_stream.valid_checkpoint(data)


def test_confusion_remediated_without_dropping_later_steps(rig):
    rig.steps = ["定义", "实例"]
    body = _payload(interactive=True)
    first = dict(_stream(rig.client, body))
    second = dict(_stream(rig.client, {**body, "concept": "我不懂",
                                      "checkpoint_id": first["done"]["checkpoint_id"]}))
    assert "重讲" in second["step"]["topic"]
    third = dict(_stream(rig.client, {**body, "concept": "继续",
                                    "checkpoint_id": second["done"]["checkpoint_id"]}))
    assert third["step"]["topic"] == "实例"
    assert rig.replies == ["我不懂", ""]


def test_noninteractive_continuation_and_topic_change(rig, monkeypatch):
    rig.steps = ["定义", "实例", "迁移"]
    body = _payload()
    _stream(rig.client, body)
    events = _stream(rig.client, {**body, "concept": "继续"})
    assert [v["topic"] for k, v in events if k == "step"] == ["实例", "迁移"]
    assert [v["step_id"] for k, v in events if k == "step"] == [2, 3]
    body = _payload()
    _stream(rig.client, body)
    monkeypatch.setattr("meta_router.classify_topic_relation", lambda *a, **kw: {"relation": "detour"})
    rig.steps = ["机械能"]
    new = dict(_stream(rig.client, {**body, "concept": "再讲一下机械能"}))
    assert new["step"]["topic"] == "机械能"


def test_invalid_provider_output_blocks_downstream(rig, monkeypatch):
    monkeypatch.setattr(rig.core.planner, "run", lambda **kw: {"steps": [{"topic": " "}]})
    rows = rig.hub.run("teach_minimal", _payload())
    assert [r.status for r in rows] == ["success", "failed"] + ["blocked"] * 4
    assert not rig.calls
    stream = dict(_stream(rig.client, _payload()))
    assert stream["done"]["status"] == "failed" and "summary" not in stream


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -0.01, True, 1.01])
def test_invalid_scores_fail_before_commit(rig, score):
    rig.score = score
    kernel = _kernel(rig.core)
    kernel.advance("diagnostor")
    kernel.advance("planner")
    with pytest.raises(StageError):
        list(kernel.lesson(kernel.session.plan["steps"]))
    assert kernel.phase == "failed"
    assert not kernel.session.evaluations and not kernel.session.reflections


def test_no_second_call_after_provider_type_error(rig, monkeypatch):
    calls, events = [], []
    def broken(**kwargs):
        calls.append(active_guidance.get())
        raise TypeError("model detail")
    monkeypatch.setattr(rig.core.presenter, "run", broken)
    monkeypatch.setattr(rig.core, "_emit", lambda name, **kw: events.append((name, kw)))
    monkeypatch.setattr("services.course_policy.guidance", lambda *a: "核对先修概念。")
    kernel = _kernel(rig.core)
    kernel.advance("diagnostor")
    kernel.advance("planner")
    with pytest.raises(TypeError):
        kernel.advance("presenter")
    assert kernel.phase == "failed"
    assert calls == ["核对先修概念。"]
    assert active_guidance.get() == active_student_input.get() == ""
    assert events[-1][1]["stop_reason"] == events[-2][1]["stop_reason"] == "failed"
    with pytest.raises(StageError):
        kernel.advance("presenter")


def test_cache_hits_rechecked_and_new_guidance_bypasses_cache(rig, monkeypatch):
    cache = [{"content": "缓存中的讲解", "llm_generated": True}]
    monkeypatch.setenv("PAEG_GRADE_GATE", "1")
    monkeypatch.setattr("services.grade_quality_gate.refine_for_grade", lambda *a, **kw: "学段补充")
    monkeypatch.setattr("services.grade_quality_gate.refine_content_depth", lambda *a, **kw: "深度补充")
    for guide in ("", "已审核的提示"):
        monkeypatch.setattr("services.course_policy.guidance", lambda *a: guide)
        kernel = _kernel(rig.core)
        kernel.advance("diagnostor")
        plan = kernel.advance("planner")
        events = list(kernel.lesson(plan["steps"], cached=cache))
        if guide:
            assert events[1].value["content"] == "讲解熵的定义"
        else:
            assert "学段补充深度补充" in events[1].value["content"]
            assert not rig.calls
    assert cache[0]["content"] == "缓存中的讲解"
    assert len(rig.calls) == 1


def test_preview_before_generation_and_single_adjustment(rig):
    rig.score = .2
    kernel = _kernel(rig.core)
    kernel.advance("diagnostor")
    plan = kernel.advance("planner")
    sequence = kernel.lesson(plan["steps"], retry_once=True)
    assert next(sequence).kind == "step" and not rig.calls
    assert next(sequence).kind == "presentation" and len(rig.calls) == 1
    rig.score = .5
    assert next(sequence).kind == "evaluation"
    assert next(sequence).kind == "adjustment"
    rig.score = .9
    list(sequence)
    assert len(rig.calls) == 2
    assert not rig.controls[0]["style_override"] and rig.controls[1]["style_override"]["new_style"] == "analogy"
    assert kernel.style is None and kernel.note is None


def test_out_of_order_workflow_refused(rig):
    wf = rig.hub.workflows["teach_minimal"]
    wf.steps[1].depends_on = []
    with pytest.raises(ValueError):
        rig.hub.run("teach_minimal", _payload())
    assert rig.calls == []


@pytest.mark.parametrize("bad", [None, [], {}, {"subject": "physics", "concept": " "},
                                 _payload(subject=5), _payload(subtopic=["x"]), _payload(learner_id={}),
                                 _payload(interactive="false")])
def test_both_http_adapters_validate_before_generation(rig, bad):
    for endpoint in ("/api/teach", "/api/teach/stream"):
        response = rig.client.post(endpoint, data=json.dumps(bad), content_type="application/json")
        assert response.status_code == 400 and response.get_json()["error"]
    assert not rig.calls


def test_cancelled_resume_retains_previous_checkpoint(rig):
    rig.steps = ["熵", "例题"]
    body = _payload(interactive=True)
    token = dict(_stream(rig.client, body))["done"]["checkpoint_id"]
    resumed = {**body, "checkpoint_id": token, "concept": "继续"}
    services = teaching_stream.TeachingServices(rig.core, rig.core.model, rig.core.kb, None, None, None, None)
    source = teaching_stream.generate_events(resumed, "", services)
    try:
        for event in source:
            if event.startswith("event: step"):
                break
        assert event.startswith("event: step")
        duplicate = list(teaching_stream.generate_events(resumed, "", services))
        assert len(duplicate) == 1 and "failed" in duplicate[0]
    finally:
        source.close()
    assert teaching_stream.valid_checkpoint(resumed)
    assert dict(_stream(rig.client, resumed))["step"]["topic"] == "例题"
    assert not teaching_stream.valid_checkpoint(resumed)


def test_stream_provider_error_is_redacted_and_not_replayed(rig, monkeypatch):
    called = []
    def fail(**options):
        called.append(1)
        raise RuntimeError("private-provider-data")
    monkeypatch.setattr(rig.core.presenter, "run", fail)
    body = _payload()
    events = _stream(rig.client, body)
    assert len(called) == 1 and "private-provider-data" not in str(events)
    assert events[-1][1]["status"] == "failed"
    assert f"teach_busy_{body['learner_id']}" not in SESSIONS
    assert f"teach_state_{body['learner_id']}" not in SESSIONS


def test_teacher_prompt_and_student_answer_separate_in_actual_presenter(rig, monkeypatch):
    import subagents
    captured = []
    def record(model, system, user, **kwargs):
        captured.append((system, user))
        return "例子：可以从两种不同的微观排列入手。"
    kernel = _kernel(rig.core)
    kernel.advance("diagnostor")
    kernel.advance("planner")
    kernel.student_input = "我的理解是可能的排列越多，对吗？"
    monkeypatch.setattr("services.course_policy.guidance", lambda *args: "教学顺序ABC")
    kernel.prepare()
    monkeypatch.setenv("PAEG_GRADE_GATE", "0")
    monkeypatch.setattr(subagents, "_is_real_llm", lambda *a: True)
    monkeypatch.setattr(subagents, "_safe_reason_chat", record)
    monkeypatch.setattr(rig.core, "presenter", subagents.Presenter(rig.core.model, rig.core.kb))
    kernel.advance("presenter")
    system, user = captured[-1]
    assert "教学顺序ABC" in system and "教学顺序ABC" not in user
    assert kernel.student_input in user
    assert "教学顺序ABC" not in str(kernel.session.plan)
    assert active_guidance.get() == active_student_input.get() == ""


def test_stale_pregeneration_cannot_override_new_lesson(rig, monkeypatch):
    import time
    import subagents
    learner = _kernel(rig.core).learner
    current_key = f"teach_generation_{learner.id}"
    SESSIONS[current_key] = "first"
    class InlineThread:
        def __init__(self, *, target, daemon):
            self.target = target
            assert daemon
        def start(self):
            self.target()
    class FakePresenter:
        def __init__(self, *args):
            pass
        def set_pending_overrides(self, **kw):
            pass
        def run(self, **kw):
            SESSIONS[current_key] = "other"
            return {"content": "旧的讲解"}
    monkeypatch.setattr(subagents, "Presenter", FakePresenter)
    monkeypatch.setattr(time, "sleep", lambda *a: None)
    monkeypatch.setattr(teaching_stream._lt_mod, "Thread", InlineThread)
    teaching_stream._warm_cache(learner, "first", [{"topic": "热力学"}], [], {}, "熵", "physics",
                                rig.core.model, rig.core.kb, {})
    assert SESSIONS[current_key] == "other"
    assert f"teach_pregen_{learner.id}" not in SESSIONS


@pytest.mark.parametrize("answer,move", [
    ("我懂了，所以植物白天不呼吸", "clarify"),
    ("我懂了，所以植物白天也呼吸", "transfer"),
    ("白天也呼吸", "transfer"),
])
def test_plant_claims_trigger_distinct_scaffolds_without_grading(rig, monkeypatch, answer, move):
    from agents.evaluator import Evaluator
    monkeypatch.setattr(rig.core, "evaluator", Evaluator(rig.core.model, rig.core.kb))
    rig.steps = ["细胞呼吸", "暗处的气体交换"]
    body = _payload(subject="biology", concept="植物白天也呼吸吗", interactive=True)
    initial = dict(_stream(rig.client, body))
    answer_events = _stream(rig.client, {**body, "concept": answer,
                                        "checkpoint_id": initial["done"]["checkpoint_id"]})
    result = dict(answer_events)
    ev = result["evaluation"]
    feedback = ev["reply_feedback"]
    assert ev["evidence_kind"] == "process_estimate" and "grade" not in ev
    assert feedback["move"] == move and feedback["source"] == "heuristic"
    assert any(data.get("content") == feedback["question"] for name, data in answer_events
               if name == "presentation")
    if move == "clarify":
        assert not ev["ready_to_advance"] and result["adjustment"]["decision"] != "continue"
        assert "重讲" in result["step"]["topic"]
        result = dict(_stream(rig.client, {**body, "concept": "继续",
                                          "checkpoint_id": result["done"]["checkpoint_id"]}))
    assert result["step"]["topic"] == "暗处的气体交换"


def test_current_subject_only_and_adapter_respects_student_reply(rig):
    from agents.evaluator import Evaluator
    learner = _kernel(rig.core).learner
    learner.subjects_mastery = {"math": {"level": .1}, "physics": {"level": .85}}
    assert Evaluator._learner_state_summary(learner, "physics")["mastery"] == ("physics", .85)
    assert Evaluator._learner_state_summary(learner, "biology")["mastery"] is None
    value = {"ready_to_advance": False, "score": .94, "learner_state": {"student_text_len": 12}}
    assert rig.core.adapter.run(value, learner, {})["decision"] == "reinforce"


def test_model_move_requires_verbatim_support_and_falls_back(rig, monkeypatch):
    import subagents
    from agents.evaluator import Evaluator
    monkeypatch.setattr(subagents, "_is_real_llm", lambda *a: True)
    evaluator = Evaluator(rig.core.model, rig.core.kb)
    reply = "我懂了，所以植物白天不呼吸"
    for evidence, source in [("白天不呼吸", "model"), ("凭空引用", "heuristic")]:
        monkeypatch.setattr(subagents, "_safe_chat", lambda *a, **kw: json.dumps(
            {"move": "clarify", "evidence": evidence, "question": "可以区分净放氧和总放氧吗？"}))
        result = evaluator.run({"topic": "细胞呼吸", "student_reply": reply}, _kernel(rig.core).learner,
                               {"content": "定义，例子，比如，证据。" * 50})
        assert result["reply_feedback"]["source"] == source and result["ready_to_advance"] is False


def test_bound_file_answer_skips_tools_and_crisis_still_has_priority(rig, monkeypatch):
    body = _payload(interactive=True)
    initial = dict(_stream(rig.client, body))
    calls = []
    monkeypatch.setattr(teaching_stream, "_try_file_operation", lambda *a: calls.append("file"))
    monkeypatch.setattr(teaching_stream, "_handle_keyword_doc", lambda *a: calls.append("doc"))
    answer = {**body, "checkpoint_id": initial["done"]["checkpoint_id"], "concept": "帮我生成讲义"}
    monkeypatch.setattr(rig.core, "_affection_gate_check", lambda *a: (True, False))
    monkeypatch.setattr(rig.core.affection_supportor, "run", lambda *a, **kw: {"content": "先确认安全。"})
    assert dict(_stream(rig.client, answer))["done"]["mode"] == "affection"
    monkeypatch.setattr(rig.core, "_affection_gate_check", lambda *a: (False, False))
    assert "evaluation" in dict(_stream(rig.client, answer))
    assert rig.replies == ["帮我生成讲义"] and not calls


def test_legacy_missing_subject_gets_general_but_blank_is_invalid():
    from services.teaching_kernel import request_error
    body = {"concept": "解释加速度"}
    assert request_error(body) == "" and body["subject"] == "general"
    for subject in ("", "  ", None, 42):
        assert request_error({**body, "subject": subject})


def test_three_real_adapters_replay_without_model_or_learner_content(rig, monkeypatch, tmp_path):
    from services.stage_journal import replay, summary
    db = tmp_path / "audit.db"
    monkeypatch.setenv("PAEG_STAGE_DB", str(db))
    request = _payload()
    assert rig.client.post("/api/teach", json=request).status_code == 200
    _stream(rig.client, _payload())
    assert all(r.status == "success" for r in rig.hub.run("teach_minimal", _payload()))
    called = list(rig.calls)
    traces = replay()
    assert len(traces) == 3
    assert {events[0]["channel"] for events in traces.values()} == {"sync", "stream", "workflow"}
    for run, events in traces.items():
        assert len(run) == 32
        assert [e["seq"] for e in events] == list(range(1, 8))
        assert [e["stage"] for e in events] == [*STAGES, "end"]
        assert events[-1]["status"] == "completed"
    assert all(s["outcomes"] == {"completed": 1} for s in summary()["channels"].values())
    assert rig.calls == called
    for private in (request["concept"], request["learner_id"], "熵的定义", "prompt_trace"):
        assert private.encode() not in db.read_bytes()


def test_wait_cancel_error_and_retry_are_distinct_attempts(rig, monkeypatch, tmp_path):
    from services.stage_journal import summary
    monkeypatch.setenv("PAEG_STAGE_DB", str(tmp_path / "audit.db"))
    _stream(rig.client, _payload(interactive=True, strict_checkpoint=True))
    stream = rig.client.post("/api/teach/stream", json=_payload(), buffered=False)
    for chunk in stream.response:
        if b"event: presentation" in chunk:
            break
    stream.close()
    with monkeypatch.context() as fault:
        fault.setattr(rig.core.presenter, "run", lambda **kw: {})
        assert dict(_stream(rig.client, _payload()))["done"]["status"] == "failed"
        rows = rig.hub.run("teach_minimal", _payload())
        assert rows[2].status == "failed" and rows[3].status == "blocked"
    _stream(rig.client, _payload())
    result = summary()["channels"]
    assert result["stream"]["outcomes"] == {"completed": 1, "cancelled": 1, "waiting": 1, "failed": 1}
    assert result["stream"]["failure_rate"] == .25
    assert result["workflow"]["failed_stages"] == {"presenter": 1}
    assert result["workflow"]["outcomes"] == {"failed": 1}
