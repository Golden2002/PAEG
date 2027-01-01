"""Offline integration contracts. Never write to a learner's profile."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from threading import Barrier
import json
import uuid

import pytest

from services import idempotency as attempts, learning_evidence as le, rollout
from services.turn_runtime import Turn, current, reasoning_setting
from workflows_hub import Workflow, WorkflowsHub


@pytest.mark.parametrize("steps", [
    [{"id": "a"}, {"id": "a"}],
    [{"id": "a", "depends_on": ["missing"]}],
    [{"id": "a", "depends_on": ["b"]}, {"id": "b", "depends_on": ["a"]}],
    [{"id": "a", "type": "typo"}],
])
def test_graph_invalid(steps):
    with pytest.raises(ValueError):
        Workflow("graph", steps=steps).topo_order()


def test_reload_and_failure(tmp_path, monkeypatch):
    path = tmp_path/"test.json"
    path.write_text(json.dumps({"id": "wf", "steps": [{"id": "a"}, {"id": "b", "depends_on": ["a"]},
                                                      {"id": "c"}]}))
    hub = WorkflowsHub(str(tmp_path))
    path.write_text("{")
    hub.reload()
    assert hub.load_errors
    calls = []
    def run(step, args, values):
        calls.append(step.id)
        if step.id == "a":
            raise TypeError("DO_NOT_DISCLOSE")
        return "ok"
    monkeypatch.setattr(hub, "_run_step", run)
    msg = hub.invoke("wf")
    assert "未完成" in msg and "跳过 b" in msg and "DO_NOT_DISCLOSE" not in msg
    assert calls == ["a", "c"]


def test_actual_loop(monkeypatch, tmp_path):
    from paeg import PAEG
    from knowledge_base import KnowledgeBase
    from infra import runtime
    from llm_api import MockModelAPI
    import observability
    monkeypatch.setattr(observability, "emit_event_typed", lambda *a, **k: None)
    core = PAEG(MockModelAPI("示例"), KnowledgeBase(), enable_self_update=False, enable_refiner=False)
    monkeypatch.setattr(runtime, "get_paeg", lambda: core)
    hub = WorkflowsHub()
    rows = hub.run("teach_minimal", {"concept": "导数", "subject": "math"})
    assert len(rows) == 6 and all(r.status == "success" for r in rows), rows
    assert rows[1].value["steps"] and rows[2].value["content"]
    assert rows[3].value["score"] == rows[-1].value["avg_score"]
    assert rows[4].value["decision"] and rows[-1].value["concept"] == "导数"
    assert current.get() is None


def test_active_and_ttl(monkeypatch):
    clock = [1]
    monkeypatch.setattr(attempts, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(attempts, "_ATTEMPTS", {})
    monkeypatch.setattr(attempts, "_EXPIRY", [])
    assert attempts.begin_attempt("a::b", "c", active=True)
    assert attempts.begin_attempt("a", "b::c", ttl=2)
    clock[0] += 3
    assert attempts.attempt_status("a", "b::c") is None
    clock[0] += 100
    assert not attempts.begin_attempt("a::b", "c")
    attempts.finish_attempt("a::b", "c")
    assert attempts.attempt_status("a::b", "c") == "completed"
    clock[0] += 91
    assert attempts.begin_attempt("a::b", "c")


def test_concurrent_policy(monkeypatch):
    from subagents import Presenter
    from tool_registry import is_tool_allowed_by_preset
    from infra.watchdog import run_with_timeout
    import tool_registry
    monkeypatch.setattr(tool_registry, "_active_preset", "standard")
    monkeypatch.setenv("PAEG_REASONING", "off")
    presenter = Presenter(None, None)
    barrier = Barrier(2)
    def student(i):
        token = current.set(Turn(bool(i), "exam" if i else "standard"))
        try:
            presenter.set_pending_overrides(style_override={"id": i})
            barrier.wait(3)
            assert run_with_timeout(reasoning_setting, timeout_ms=3000) == reasoning_setting()
            return (presenter._pending_style_override["id"], reasoning_setting(),
                    is_tool_allowed_by_preset("save_document"))
        finally:
            current.reset(token)
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(student, [0, 1])) == [(0, "off", True), (1, "on", False)]


@pytest.mark.parametrize("state", ["completed", "cancelled", "failed"])
def test_real_stream_lifecycle(state, tmp_path, monkeypatch):
    import server
    from services import slo_metrics
    monkeypatch.setattr(rollout, "_DB_PATH", str(tmp_path/"r.db"))
    monkeypatch.setenv("PAEG_REASONING", "off")
    seen, measures = [], []
    monkeypatch.setattr(slo_metrics, "record_request", lambda mode, ms, ok: measures.append((mode, ok)))
    def source(data, rid):
        seen.append((rid, reasoning_setting()))
        yield 'event: evaluation\ndata: {}\n\n'
        if state == "failed":
            raise ValueError("bad provider")
        yield 'event: done\ndata: {"status":"completed"}\n\n'
    monkeypatch.setattr(server, "_teach_stream_gen", source)
    c = server.app.test_client()
    key = uuid.uuid4().hex
    req = {"learner_id": "stub", "attempt_token": key, "deep_think": True, "concept": "private"}
    r = c.post("/api/teach/stream", json=req, buffered=False)
    assert not measures and reasoning_setting() == "off"
    if state == "failed":
        with pytest.raises(ValueError):
            r.get_data()
    elif state == "completed":
        assert b"event: done" in r.get_data()
    r.close()
    assert measures == [("teach", state == "completed")]
    assert attempts.attempt_status("stub", key) == state
    rid = seen[0][0]
    assert rollout.get_state(rid)["status"] == state
    assert [e["stage"] for e in rollout.list_events(rid)] == ["", "evaluation", "done"]
    assert seen == [(rid, "on")] and current.get() is None
    dup = c.post("/api/teach/stream", json=req).get_data(as_text=True)
    assert "duplicate_attempt" in dup and state in dup and len(seen) == 1


@pytest.fixture
def quiz(monkeypatch, tmp_path):
    import subagents
    from services import quiz_service as q, srs_service
    monkeypatch.setattr(q, "QUIZ_STORE", {})
    monkeypatch.setenv("PAEG_EVIDENCE_KEY", "x"*32)
    monkeypatch.setenv("PAEG_EVIDENCE_DB", str(tmp_path/"q.db"))
    monkeypatch.setattr(srs_service, "_srs_path", lambda uid: str(tmp_path/"card.json"))
    monkeypatch.setattr(subagents, "_safe_chat", lambda *a, **kw: json.dumps({
        "stem": "一加一等于几？", "options": ["0","1","2","3"], "correct_idx": 2, "explanation": "两份各一。"}))
    return q


def test_answer_boundary(quiz):
    from server import app
    c = app.test_client()
    data = {"concept": "加法", "subject": "math", "learner_id": "web_" + uuid.uuid4().hex}
    q = c.post("/api/teach/quiz/next", json=data).get_json()
    assert "correct_idx" not in q and "explanation" not in q
    def answer(**kw):
        return c.post("/api/teach/quiz/answer", json={**data, "quiz_id": q["quiz_id"], "selected_idx": 2, **kw})
    assert answer(learner_id="other").status_code == 410
    assert answer(selected_idx=8).status_code == 400
    assert answer(confidence=2).status_code == 400
    result = answer(confidence=0.75).get_json()
    assert result["correct"] and not result["review_due"] and result["evidence_status"] == "recorded"
    assert not result["reviewed"] and result["mastery_delta"] == 0
    assert answer().status_code == 409
    assert le.report(30)["brier"] == 0.0625


def test_self_report_is_not_a_grade(quiz, monkeypatch):
    import subagents
    monkeypatch.setattr(subagents, "_safe_chat", lambda *a, **k: '{"correct_idx": 5, "stem":"x", "options":["a","b","c","d"]}')
    profile = SimpleNamespace(id="user", subjects_mastery={})
    item = quiz.generate_choice(profile, "arts", "未收录的概念")
    assert item["kind"] == "self_report"
    assert quiz.grade_answer(profile, item["quiz_id"], 0)["correct"] is None
    assert not profile.subjects_mastery and le.report(30)["objective_n"] == 0


def test_one_answer(quiz):
    profile = SimpleNamespace(id="user", subjects_mastery={})
    q = quiz.generate_choice(profile, "math", "加法")
    with ThreadPoolExecutor(8) as pool:
        out = list(pool.map(lambda i: quiz.grade_answer(profile, q["quiz_id"], 2), range(16)))
    assert sum(bool(x.get("correct")) for x in out) == 1
    assert not profile.subjects_mastery
    assert le.report(30)["objective_n"] == 1
    assert le.report(30, reviewed_only=True)["objective_n"] == 0


def test_delayed_observations(tmp_path):
    db = le.Evidence(tmp_path/"e.db", b"x"*32)
    def record(day, user, stem, result):
        q = {"kind": "objective", "subject": "math", "concept": "sensitive_topic", "stem": stem,
             "quiz_id": f"{day}{user}{stem}", "source": "builtin"}
        return db.record(user, q, result, now=day*le.DAY)
    for user in ("private_a", "private_b", "private_c"):
        assert record(1,user,"A",True)
        assert not record(1,user,"A",True)
    record(30,"private_a","early",True)
    record(31,"private_a","A",True)
    record(31,"private_a","B",False)
    record(32,"private_a","C",True)
    record(37,"private_b","B",True)
    record(38,"private_c","B",True)
    m = db.summary(now=40*le.DAY)
    assert m["eligible_pairs"] == 3 and m["missing_pairs"] == 1
    assert m["delayed_accuracy"] == .5 and m["brier"] is None
    assert b"private_a" not in db.path.read_bytes() and b"sensitive_topic" not in db.path.read_bytes()
    db.erase("private_a")
    assert db.summary(now=40*le.DAY)["delayed_accuracy"] == 1


def test_public_index(tmp_path):
    from library_loader import KnowledgeLibrary
    from pptx import Presentation
    p = Presentation()
    p.slides.add_slide(p.slide_layouts[0]).shapes.title.text = "迁移测试：表面积"
    p.save(tmp_path/"sample.pptx")
    private = tmp_path/"usr_knowledge"
    private.mkdir()
    (private/"private.txt").write_text("不可公开")
    kl = KnowledgeLibrary(tmp_path)
    assert kl.search_facts("表面积") and not kl.search_facts("不可公开")
    (tmp_path/"sample.pptx").unlink()
    (tmp_path/"later.txt").write_text("新教材")
    kl = KnowledgeLibrary(tmp_path)
    assert kl.search_facts("新教材") and not kl.search_facts("表面积")


def test_process_estimate_not_mastery(tmp_path, monkeypatch):
    from paeg import LearnerProfile, SessionContext
    from self_update import SelfUpdater
    store = SelfUpdater(None, data_dir=str(tmp_path))
    monkeypatch.setattr(store, "_save_profile", lambda l: None)
    s = SessionContext(LearnerProfile("stub","学员","high_school",16), "导数", "math")
    s.evaluations = [{"score": .99, "evidence_kind": "process_estimate"}]
    s.reflections = [{"success": True}]
    store.incremental_update(s)
    assert s.learner.subjects_mastery["math"] == {"mastery": .5, "count": 0, "process_estimate": .99}
    assert not store.strategies_discovered


def test_lesson_budget_is_job_local():
    import subagents as sa
    @sa._lesson_job
    def work():
        assert sa._consume_lesson_plan_budget(25000)
        assert not sa._consume_lesson_plan_budget(1)
        return sa._lesson_budget.get()
    before = sa._lesson_budget.get()
    assert work() == work() == 25000
    assert sa._lesson_budget.get() == before


def test_defaults_and_bad_reload(tmp_path):
    from prompt_registry import PromptRegistry
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"blocks": [{"id": "a", "scenarios": ["chat"], "source": "text:ok"}],
                                "scenarios": {"chat": {}}}))
    r = PromptRegistry(str(path))
    path.write_text("{")
    assert r.load() is False and r.assemble("chat")[1][0]["id"] == "a"


def test_same_id_different_browser(quiz):
    from server import app
    c, other = app.test_client(), app.test_client()
    data = {"learner_id": "web_" + uuid.uuid4().hex, "concept": "加法"}
    item = c.post("/api/teach/quiz/next", json=data).get_json()
    attempt = {**data, "quiz_id": item["quiz_id"], "selected_idx": 2}
    path = "/api/teach/quiz/answer"
    assert other.post(path, json=attempt).status_code == 410
    assert c.post(path, json=attempt).status_code == 200


def test_timeout_and_no_tracking(quiz, monkeypatch):
    monkeypatch.delenv("PAEG_EVIDENCE_KEY")
    assert le.report(30) == {"status": "disabled"}
    profile = SimpleNamespace(id="expire", subjects_mastery={})
    item = quiz.generate_choice(profile, "math", "加法")
    quiz.QUIZ_STORE[item["quiz_id"]]["_expires"] = 0
    assert quiz.grade_answer(profile, item["quiz_id"], 2)["error"] == "quiz_expired"
    assert not profile.subjects_mastery


def test_declarations_are_reachable():
    from capability_inventory import inventory
    data = inventory()
    hub = WorkflowsHub()
    assert not hub.load_errors
    assert set(hub.workflows) == set(data["workflows"])
    assert len(data["workflows"]["teach_minimal"]) == 6
    assert "biology" in data["grades"] and "high_school" in data["grades"]["biology"]
    assert any(d["path"] == "/api/teach/stream" for d in data["route_declarations"])


def test_mcp_no_replay_and_reload(monkeypatch):
    from mcp_client import MCPClientManager
    import tool_registry
    mgr = MCPClientManager({})
    assert not mgr.config
    mgr._connected = True
    mgr._tools["write"] = {"server": "test", "name": "write"}
    mgr._transports["test"] = object()
    invoked = []
    async def uncertain(*args):
        invoked.append(1)
        raise OSError("do-not-echo")
    monkeypatch.setattr(mgr, "_call_tool_async", uncertain)
    monkeypatch.setattr(tool_registry, "is_tool_allowed_by_preset", lambda name: False)
    assert "拒绝" in mgr.call_tool("write", {}) and not invoked
    monkeypatch.setattr(tool_registry, "is_tool_allowed_by_preset", lambda name: True)
    assert "未确认" in mgr.call_tool("write", {}) and invoked == [1]
    assert mgr.stats()["last_error"] == "OSError"
    monkeypatch.setattr(mgr, "connect_all", lambda: 0)
    mgr.reload_all()
    assert not mgr._transports and not mgr.stats()["tool_count"]


def test_mcp_explicit_root(monkeypatch, tmp_path):
    from mcp_client import _load_config
    from pathlib import Path
    cfg = {"filesystem": {"command": ["local", "${PAEG_MCP_ROOT}"], "enabled": True}}
    monkeypatch.setattr(Path, "read_text", lambda *a, **kw: json.dumps(cfg))
    monkeypatch.delenv("PAEG_MCP_ROOT", raising=False)
    assert not _load_config()["filesystem"]["enabled"]
    monkeypatch.setenv("PAEG_MCP_ROOT", str(Path.home()))
    assert not _load_config()["filesystem"]["enabled"]
    monkeypatch.setenv("PAEG_MCP_ROOT", str(tmp_path))
    assert _load_config()["filesystem"]["command"][-1] == str(tmp_path.resolve())


@pytest.mark.parametrize("text", [
    "细胞呼吸和呼吸有什么联系", "导数有哪些几何意义？",
    "请先解释细胞呼吸与光合作用的关系，然后问我一个问题。",
    "请分三个步骤给我详细讲解什么是速度和加速度。",
])
def test_concept_not_inventory_or_upload(text):
    from meta_router import is_knowledge_query, is_intent_with_material, rule_fallback_intent
    assert not is_knowledge_query(text) and not is_intent_with_material(text)
    assert rule_fallback_intent(text)["intent"] not in ("knowledge", "material")


def test_inventory_and_attached_input_preserved():
    from meta_router import is_knowledge_query, is_intent_with_material
    assert is_knowledge_query("你的知识库里有哪些生物学课件？")
    assert is_knowledge_query("我之前学过哪些内容？")
    prefix = "请解释速度和加速度的区别。" * 6
    assert not is_intent_with_material(prefix)
    assert is_intent_with_material(prefix + "以下是我的答案：\n速度越大，加速度一定越大。")

def test_seen_before_report_period_is_not_new(tmp_path):
    db = le.Evidence(tmp_path/"retained.db", b"y"*32)
    for day, stem, y in [(1, "early", False), (50, "diagnosis", True), (80, "early", True)]:
        q = {"quiz_id": str(day), "kind": "objective", "concept": "topic", "subject": "math",
             "stem": stem, "source": "teacher_reviewed"}
        db.record("fixture", q, y, now=day*le.DAY)
    report = db.summary(30, 90*le.DAY, reviewed_only=True)
    assert report["eligible_pairs"] == report["missing_pairs"] == 1
    assert report["objective_n"] == 1 and report["delayed_accuracy"] is None
