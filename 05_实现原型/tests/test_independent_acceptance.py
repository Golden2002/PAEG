"""Independent acceptance scenarios. Isolated synthetic data, no live approvals or network."""
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from flask import Flask
import pytest

from services import course_api, course_policy, learning_evidence, material_api


DAY = learning_evidence.DAY
COURSE = course_policy.CATALOG["bio.resp"]
START = 1_800_000_000
AREA = "/api/strategy/biology"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PAEG_POLICY_DB", str(tmp_path / "policy.db"))
    monkeypatch.setenv("PAEG_REVIEWERS", json.dumps({
        "fixture-a": {"subjects": ["biology"], "key": "a" * 32},
        "fixture-b": {"subjects": ["math"], "key": "b" * 32}}))
    app = Flask(__name__)
    app.register_blueprint(course_api.bp)
    app.register_blueprint(material_api.bp)
    return app.test_client()


def _change(client, path=AREA, person="a", **data):
    return client.post(path, headers={"X-Course-Key": person * 32}, json=data)


def _observe():
    policy = course_policy.Policy()
    pid = policy.propose("biology", "先解释净变化与总变化的区别。", actor="writer")
    for n in range(3):
        policy.decide(pid, "support", f"fixture-{n}", source=f"test-note-{n}", confidence=.91)
    policy.decide(pid, "start", "chair")
    return policy, pid


def test_scoped_review_cannot_change_another_subject(client):
    policy, pid = _observe()
    request = {"action": "rollback", "id": pid}
    assert _change(client, person="b", **request).status_code == 403
    assert _change(client, "/api/strategy/math", "b", **request).status_code in {403, 404}
    assert _change(client, "/api/strategy/math", "b", action="list").json["records"] == []
    decision = _change(client, "/api/courses/decision", "b", id=COURSE["id"],
                       revision=COURSE["revision"], source_checked=True, questions_checked=True,
                       scope_checked=True, approved=True, note="仅作隔离测试", actor="fixture-a")
    assert decision.status_code == 403
    assert not policy.approved(COURSE)
    assert policy.active("biology")["id"] == pid


@pytest.fixture
def crowded(client):
    policy, pid = _observe()
    for n in range(101):
        policy.propose("biology", f"课堂中的第{n}个不同建议")
    return policy, pid


def test_active_strategy_visible_after_101_new_proposals(client, crowded):
    policy, pid = crowded
    assert policy.active("biology")["id"] == pid
    assert pid in {r["id"] for r in _change(client, action="list").json["records"]}


def test_active_strategy_reversible_after_101_new_proposals(client, crowded):
    policy, pid = crowded
    response = _change(client, action="rollback", id=pid)
    assert response.status_code == 200
    assert policy.active("biology") is None


@pytest.fixture
def scores(tmp_path):
    db = learning_evidence.Evidence(tmp_path / "observations.db", b"synthetic" * 4)
    def record(index, day, grade):
        item = COURSE["items"][index]
        q = dict(quiz_id=str(day), kind="objective", subject=COURSE["subject"],
                 concept=COURSE["title"], evidence_topic=COURSE["revision"],
                 source="teacher_reviewed", stem=item["stem"], stage=item["stage"])
        assert db.record("synthetic", q, grade, now=START + day * DAY)
    record(0, 0, True)
    record(1, 2, False)
    return db, record


def test_repeated_application_does_not_consume_delayed_slot(scores):
    db, record = scores
    record(1, 30, True)
    assert db.stage("synthetic", COURSE, now=START + 31 * DAY) == 2


def test_repeated_application_is_not_independent_retest(scores):
    db, record = scores
    record(1, 30, True)
    result = db.summary(40, START + 38 * DAY, reviewed_only=True)
    assert result["eligible_pairs"] == result["missing_pairs"] == 1
    assert result["retested_pairs"] == 0 and result["delayed_accuracy"] is None
    record(2, 31, False)
    revised = db.summary(40, START + 38 * DAY, reviewed_only=True)
    assert revised["retested_pairs"] == 1 and revised["delayed_accuracy"] == 0


def test_closed_30_to_37_day_window_has_no_gap(scores):
    db, record = scores
    record(2, 30, True)
    def summary(second):
        return db.summary(40, START + 37 * DAY + second, reviewed_only=True)
    assert summary(-1)["eligible_pairs"] == 0
    assert summary(0)["eligible_pairs"] == summary(1)["retested_pairs"] == 1
    assert summary(0)["delayed_accuracy"] == 1


def test_material_editor_roundtrip_separates_teacher_notes(client, monkeypatch):
    import tool_registry
    monkeypatch.setattr(tool_registry, "_active_preset", "standard")
    source = {"title": "测试材料", "locator": "第九页", "excerpt": "合成教师摘记甲"}
    draft = client.post("/api/lesson_prep/draft", json={
        "topic": "细胞呼吸", "duration_min": 41, "sources": [source]}).json["classroom"]
    draft["activities"][1].update(criterion="合成教师判据乙", task="用两个数值比较净变化")
    result = client.post("/api/lesson_prep/export", json={"classroom": draft, "format": "bundle"})
    assert result.status_code == 200 and "no-store" in result.headers["Cache-Control"]
    with ZipFile(BytesIO(result.data)) as bundle:
        teacher = bundle.read("teacher/teacher.html").decode()
        worksheet = bundle.read("student/worksheet.html").decode()
        with ZipFile(BytesIO(bundle.read("student/classroom.pptx"))) as deck:
            pptx = "".join(deck.read(p).decode() for p in deck.namelist() if p.endswith(".xml"))
        for token in ("合成教师摘记甲", "合成教师判据乙"):
            assert token in teacher and token not in pptx and token not in worksheet
        assert all("用两个数值比较净变化" in text for text in (worksheet, pptx))


@pytest.mark.parametrize("person,subject", [("", None), ("a", "biology"), ("b", "math")])
def test_review_items_match_authorized_subject_only(client, person, subject):
    data = client.get("/api/courses", headers={"X-Course-Key": person * 32}).json
    assert data["preview"] is False
    assert len(data["courses"]) == 6
    for course in data["courses"]:
        assert course["approved"] is False
        if course["subject"] == subject:
            assert len(course["items"]) == 3
        else:
            assert "items" not in course


# Share only the mock provider and Flask setup with other offline tests.
from test_kernel_shared import rig  # noqa: E402,F401


@pytest.fixture
def classroom(rig, monkeypatch, tmp_path):
    from services import teaching_kernel, teaching_stream
    from blueprints import teaching
    monkeypatch.setattr(teaching_kernel.TeachingKernel, "load_corpus", lambda self: None)
    monkeypatch.setattr(teaching_stream, "_try_file_operation", lambda *a, **kw: None)
    monkeypatch.setattr(teaching, "_evolver", lambda: None)
    monkeypatch.setenv("PAEG_EVIDENCE_DB", str(tmp_path / "evidence.db"))
    monkeypatch.setenv("PAEG_EVIDENCE_KEY", "synthetic" * 4)
    return rig


def _request(**extra):
    return {"concept": "如何从速度变化理解加速度", "subject": "physics",
            "grade_level": "high_school", "learner_id": "kernel_eval_" + uuid4().hex,
            "mode": "teach", **extra}


def _events(resp):
    assert resp.status_code == 200
    rows = []
    for message in resp.get_data(as_text=True).strip().split("\n\n"):
        label, data = message.split("\ndata: ", 1)
        rows.append((label.removeprefix("event: "), json.loads(data)))
    assert rows[-1][0] == "done"
    return dict(rows)


def test_bad_evaluation_stops_all_three_adapters_without_scored_evidence(classroom):
    classroom.score = float("nan")
    sync = classroom.client.post("/api/teach", json=_request())
    assert sync.status_code >= 400 and "summary" not in sync.json
    stream = _events(classroom.client.post("/api/teach/stream", json=_request()))
    assert stream["done"]["status"] == "failed"
    assert not {"summary", "evaluation", "reflection"}.intersection(stream)
    graph = classroom.hub.run("teach_minimal", _request())
    assert [r.status for r in graph] == ["success"] * 3 + ["failed", "blocked", "blocked"]
    assert len(classroom.calls) == 3
    assert learning_evidence.report(1)["objective_n"] == 0


def test_checkpoint_rejects_subtopic_change_before_streaming(classroom):
    body = _request(interactive=True, subtopic="力学")
    url = "/api/teach/stream"
    first = _events(classroom.client.post(url, json=body))
    body.update(checkpoint_id=first["done"]["checkpoint_id"], concept="合力改变速度")
    conflict = classroom.client.post(url, json={**body, "subtopic": "光学"})
    try:
        assert conflict.status_code == 409
    finally:
        conflict.close()
    result = _events(classroom.client.post(url, json=body))
    assert result["done"]["status"] == "completed" and classroom.replies == [body["concept"]]


def test_bound_answer_is_not_a_new_lesson_request(classroom):
    body = _request(interactive=True)
    url = "/api/teach/stream"
    first = _events(classroom.client.post(url, json=body))
    body.update(checkpoint_id=first["done"]["checkpoint_id"], concept="我要备课")
    result = _events(classroom.client.post(url, json=body))
    assert "evaluation" in result and "lesson_plan" not in result
    assert classroom.replies == [body["concept"]]
    assert learning_evidence.report(1)["objective_n"] == 0


def test_learner_identity_consistent_with_session_key():
    from services._learner_session import ensure_learner_session
    sessions = {}
    learner = ensure_learner_session("fixture-a", {"id": "fixture-b"}, sessions)
    assert learner.id == "fixture-a" and sessions["learner_fixture-a"] is learner


def test_trial_local_fetch_boundary_and_scoring():
    """Evaluate the shipped adapter with a local fake transport. Do not start a server."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("需要 Node.js 20 或更高版本")
    major = int(subprocess.check_output([node, "-v"], text=True).strip().lstrip("v").split(".")[0])
    if major < 20:
        pytest.skip("需要 Node.js 20 或更高版本")
    trial = Path(__file__).resolve().parents[2] / "deploy/public_trial/trial.js"
    script = r"""
const assert = require('node:assert/strict');
const catalogue = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const reads = [];
globalThis.location = new URL("https://offline.invalid/");
globalThis.window = {fetch: async (url, init) => {
  reads.push([url, init]);
  assert.equal(url, '/courses.json');
  assert.equal(init, undefined);
  return Response.json(catalogue);
}};
require(process.argv[1]);
(async () => {
  const post = (url, data) => window.fetch(url, {method: 'POST', body: JSON.stringify(data)});
  assert.equal((await (await window.fetch('/api/health')).json()).preview, true);
  for (const c of catalogue) {
    const input = {concept:c.title+'·课堂问题', learner_id:'synthetic_private_id'};
    const stream = await (await post('/api/teach/stream', input)).text();
    assert.ok(stream.includes(c.title) && stream.includes('event: done'));
    assert.equal(stream.includes(input.learner_id), false);
    const q = await (await post('/api/teach/quiz/next',input)).json();
    assert.equal(q.stem, c.items[0].stem);
    const answer = {quiz_id:q.quiz_id, selected_idx:c.items[0].answer};
    const result = await (await post('/api/teach/quiz/answer',answer)).json();
    assert.equal(result.correct, true);
    assert.match(result.feedback_zh, /待教师审校/);
    assert.equal((await post('/api/teach/quiz/answer',answer)).status, 410);
  }
  for (const url of ['/api/courses/decision','/api/strategy/biology','/api/lesson_prep/export']) {
    assert.equal((await post(url,{note:'合成意见'})).status,403);
  }
  await assert.rejects(post('https://other.invalid/api/teach',{}));
  assert.deepEqual(reads,[['/courses.json',undefined]]);
})().catch(err => {console.error(err); process.exitCode=1;});
"""
    subprocess.run([node, "-e", script, str(trial)], text=True,
                   input=json.dumps([dict(c, approved=False) for c in course_policy.CATALOG.values()]),
                   check=True, timeout=15)


def test_three_learner_delayed_report_recomputed_from_raw_events(tmp_path):
    db = learning_evidence.Evidence(tmp_path / "cohort.db", b"example" * 5)
    def add(uid, day, idx, correct, *, revision=COURSE["revision"], confidence=None):
        q = dict(quiz_id=f"{uid}-{day}-{idx}", kind="objective", subject=COURSE["subject"],
                 concept=COURSE["title"], evidence_topic=revision, source="teacher_reviewed",
                 stem=COURSE["items"][idx]["stem"])
        assert db.record(uid, q, correct, confidence=confidence, now=START + day * DAY)
    for person in ("demo-a", "demo-b", "demo-c"):
        add(person, 0, 0, True)
    add("demo-a", 29, 1, False)
    add("demo-a", 30, 2, False, confidence=.8)
    add("demo-a", 31, 2, True)
    add("demo-b", 36, 2, True)
    add("demo-c", 35, 2, True, revision="different-revision")
    add("demo-c", 37, 2, True)
    report = db.summary(30, START + 38 * DAY, reviewed_only=True)
    assert (report["eligible_pairs"], report["retested_pairs"], report["missing_pairs"]) == (3, 2, 1)
    assert report["delayed_accuracy"] == .5
    assert report["confidence_n"] == 1
    assert report["brier"] == pytest.approx(.64)


def test_safety_event_restores_guidance_before_next_turn(client, monkeypatch):
    import time
    monkeypatch.delenv("PAEG_POLICIES_OFF", raising=False)
    now = [time.time() - 8 * DAY]
    policy = course_policy.Policy(clock=lambda: now[0])
    def begin(instruction):
        pid = policy.propose("biology", instruction, actor="author")
        for i in range(3):
            policy.decide(pid, "support", f"reviewer-{i}", source=f"{instruction}-{i}", confidence=.9)
        policy.decide(pid, "start", "moderator")
        return pid
    original = "让学生用两个例子说明净变化。"
    candidate = "用柱状图解释净变化。"
    parent = begin(original)
    for i in range(5):
        if i == 3:
            now[0] += 4 * DAY
        policy.decide(parent, "observe", f"auditor-{i%2}", source=f"example-{i}", before=.5, after=.7)
    now[0] += 3 * DAY
    assert policy.active("biology")["state"] == "stable"
    child = begin(candidate)
    def guidance():
        return course_policy.guidance("biology", COURSE["title"], "high_school")
    assert candidate in guidance() and original not in guidance()
    assert not course_policy.guidance("physics", "加速度", "high_school")
    policy.decide(child, "observe", "auditor", source="independent-case",
                  before=.5, after=.7, unsafe=True)
    assert original in guidance() and candidate not in guidance()
    assert course_policy.Policy().active("biology")["id"] == parent
    monkeypatch.setenv("PAEG_POLICIES_OFF", "1")
    assert not guidance()
